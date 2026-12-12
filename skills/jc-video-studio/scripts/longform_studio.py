#!/usr/bin/env python3
"""Build a faceless lecture or architecture video from a JSON project.

A project has title, style (lecture_ppt or arch_diagram), and scenes [{id, title,
text, duration?}]. Lecture scenes accept bullets. Diagram scenes use nodes
[{id, label}], edges [{from, to}], optional steps [node ID, ...], and callout.
The project or scene can set an avatarPath; the project can set theme
(warm-light or dark-slate), badge, audience, cta and tts. Auto uses the existing
TTS settings, with Edge as the default. Scene durations are estimates or silent
holds in seconds; voiced renders replace them with measured audio durations.
Assets resolve relative to the JSON. Use --export-article for Markdown.
"""

from __future__ import annotations

import argparse
import base64
from contextlib import ExitStack
import hashlib
import html
import json
import math
from pathlib import Path
import re
import shutil
from string import Template
import sys
import tempfile
import wave

from build_short_video import NO_LINE_START, characters, publish, split_subtitles, write_json
import tts_providers as tts

SKILL = Path(__file__).resolve().parents[1]
GROWTH = SKILL.parent / "ai-video-growth-pipeline"
if GROWTH.is_dir():
    sys.path.insert(0, str(GROWTH))

from pipeline.publish_pack import write_article_draft
from pipeline.text_cleaner import clean_script_text


ASPECTS = {"9:16": (1080, 1920), "16:9": (1920, 1080)}
STYLES = {"lecture_ppt", "arch_diagram"}
THEMES = {"warm-light", "dark-slate"}
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
AVATAR_TYPES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp", ".gif": "gif"}
FPS = 30
TEMPLATE = SKILL / "templates" / "longform_slide.html"


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _text(value):
    if not isinstance(value, str):
        raise ValueError("Project text fields must be strings.")
    return clean_script_text(value)["cleaned"]


def _settings(project, scene, mode, base):
    if mode == "silent":
        return {"provider": "silent"}
    settings = {**project.get("tts", {}), **scene.get("tts", {})}
    if mode == "edge":
        settings.update(provider="edge")
        settings.pop("audioPath", None)
    elif scene.get("audioPath"):
        settings.update(provider="custom_audio", audioPath=scene["audioPath"])
    if "audioPath" in settings:
        settings["audioPath"] = str((base / settings["audioPath"]).resolve())
    return tts.validate_settings(settings)


def _avatar(path, base):
    if not path:
        return ""
    path = base / path
    media = AVATAR_TYPES.get(path.suffix.lower())
    if not media:
        raise ValueError("Avatar must be a PNG, JPEG, WebP or GIF image.")
    return f"data:image/{media};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _diagram(scene):
    nodes = [{"id": node["id"], "label": _text(node.get("label", node["id"]))} for node in scene.get("nodes", [])]
    ids = [node["id"] for node in nodes]
    if (not ids or len(ids) > 12 or len(set(ids)) != len(ids)
            or any(not ID.fullmatch(node["id"]) or not node["label"] for node in nodes)):
        raise ValueError("A diagram requires 1–12 uniquely identified labeled nodes.")
    edges = [{"from": edge["from"], "to": edge["to"]} for edge in scene.get("edges", [])]
    if any(edge["from"] not in ids or edge["to"] not in ids or edge["from"] == edge["to"] for edge in edges):
        raise ValueError("Every diagram edge must connect two distinct existing nodes.")
    steps = scene.get("steps", ids)
    if not isinstance(steps, list) or not steps or any(step not in ids for step in steps):
        raise ValueError("Diagram steps must be a nonempty list of existing node IDs.")
    return {"nodes": nodes, "edges": edges, "steps": steps, "callout": _text(scene.get("callout", ""))}


def _cues(text, duration):
    chunks = split_subtitles(" ".join(text.split()))
    weights = [sum(len(characters(line)) for line in chunk) for chunk in chunks]
    elapsed, total = 0, sum(weights)
    cues = []
    for lines, weight in zip(chunks, weights):
        start = duration * elapsed / total
        elapsed += weight
        cues.append({"start": start, "end": duration * elapsed / total, "lines": lines})
    return cues


def _display_lines(lines):
    lines = list(lines)
    while lines:
        lines[-1] = re.sub(r"[\s，、；。.,;]+$", "", lines[-1])
        if lines[-1]:
            break
        lines.pop()
    if len(lines) == 2 and len(characters(lines[-1].strip())) <= 2:
        units = characters("".join(lines).strip())
        if len(units) <= 14:
            return ["".join(units)]
        cuts = (i for i in range(len(units) - 14, 15)
                if units[i] not in NO_LINE_START
                and not re.fullmatch(r"[A-Za-z0-9]+", units[i - 1] + units[i]))
        cut = min(cuts, key=lambda i: abs(len(units) - 2 * i), default=None)
        if cut is not None:
            return ["".join(units[:cut]).rstrip(), "".join(units[cut:]).lstrip()]
    return lines


def _states(cues, steps, duration):
    changes = {0: {"lines": [], "active": ""}}
    for cue in cues:
        frame = math.ceil(cue["start"] * FPS - 1e-9)
        changes.setdefault(frame, {})["lines"] = _display_lines(cue["lines"])
    for index, node in enumerate(steps):
        frame = math.ceil(duration * FPS * index / len(steps) - 1e-9)
        changes.setdefault(frame, {})["active"] = node
    current = {}
    states = []
    for frame, update in sorted(changes.items()):
        if frame >= round(duration * FPS):
            break
        current.update(update)
        states.append({"start": frame / FPS, **current})
    return states


def build_plan(project, aspect="9:16", tts_mode="auto", *, base=Path("."), durations=None) -> dict:
    """Build a deterministic plan. Supply measured scene durations after narration is prepared."""
    title = _text(project["title"])
    width, height = ASPECTS[aspect]
    default_style = project.get("style", "lecture_ppt")
    theme = project.get("theme", "warm-light")
    if default_style not in STYLES or theme not in THEMES or tts_mode not in {"auto", "edge", "silent"}:
        raise ValueError("Unsupported slide style, theme or TTS mode.")
    config = project["scenes"]
    if not title or not isinstance(config, list) or not config:
        raise ValueError("A project requires a title and at least one scene.")
    base = Path(base)
    template_version = tts.file_hash(TEMPLATE)
    scenes, seen = [], set()
    elapsed_frames = 0
    for index, scene in enumerate(config, 1):
        scene_id = scene.get("id", f"scene-{index:03d}")
        if not isinstance(scene_id, str) or not ID.fullmatch(scene_id) or scene_id in seen:
            raise ValueError("Scene IDs must be unique and use letters, digits, dashes or underscores.")
        seen.add(scene_id)
        heading = _text(scene["title"])
        narration = _text(scene.get("narration", scene.get("text", "")))
        if not heading or not narration:
            raise ValueError(f"{scene_id}: title and narration are required.")
        style = scene.get("style", default_style)
        if style not in STYLES:
            raise ValueError(f"{scene_id}: unsupported slide style.")
        settings = _settings(project, scene, tts_mode, base)
        raw_duration = (durations or {}).get(scene_id, scene.get("duration", max(2, len(narration) / 4.6)))
        if type(raw_duration) not in (float, int) or not math.isfinite(raw_duration) or raw_duration <= 0:
            raise ValueError(f"{scene_id}: duration must be finite and positive.")
        frame_count = math.ceil(raw_duration * FPS - 1e-9)
        frame_count = max(1, frame_count)
        duration = frame_count / FPS
        start = elapsed_frames / FPS
        elapsed_frames += frame_count
        bullet_values = scene.get("bullets", [])
        if not isinstance(bullet_values, list):
            raise ValueError(f"{scene_id}: bullets must be a list.")
        bullets = [_text(bullet) for bullet in bullet_values]
        diagram = _diagram(scene) if style == "arch_diagram" else {}
        cues = _cues(_text(scene.get("subtitle", narration)), duration)
        artwork = {
            "id": scene_id, "chapter": index, "chapters": len(config), "series": title, "title": heading,
            "style": style, "theme": theme, "narration": narration, "tts": settings,
            "avatar": _avatar(scene.get("avatarPath", project.get("avatarPath")), base),
            "badge": _text(scene.get("badge", project.get("badge", ""))),
            "bullets": [bullet for bullet in bullets if bullet], "duration": duration, "frames": frame_count,
            "states": _states(cues, diagram.get("steps", []), duration), **diagram,
        }
        cache_key = _digest([template_version, FPS, aspect, tts_mode, artwork])
        scenes.append({
            **artwork, "cache_key": cache_key, "start": start, "end": elapsed_frames / FPS,
            "subtitles": [{**cue, "start": start + cue["start"], "end": start + cue["end"]} for cue in cues],
        })
    return {"title": title, "style": default_style, "aspect": aspect, "width": width, "height": height,
            "duration": elapsed_frames / FPS, "tts": tts_mode, "scenes": scenes}


def _stem(scene):
    return f"{scene['chapter']:03d}-{scene['id']}"


def _slide_markup(template, plan, scene):
    avatar = f'<img class="portrait" src="{scene["avatar"]}" alt="">' if scene["avatar"] else ""
    badge = f'<span>{html.escape(scene["badge"])}</span>' if scene["badge"] else ""
    if scene["style"] == "lecture_ppt":
        items = "".join(f"<li>{html.escape(bullet)}</li>" for bullet in scene["bullets"])
        content = f'<ul class="takeaways">{items}</ul>' if items else ""
    else:
        nodes = [f'<div class="node" data-node="{node["id"]}">{html.escape(node["label"])}</div>'
                 for node in scene["nodes"]]
        columns = min(len(nodes), 2) if plan["aspect"] == "9:16" else (
            len(nodes) if len(nodes) <= 5 else (len(nodes) + 1) // 2
        )
        rows = "".join(f'<div class="diagram-row">{"".join(nodes[i:i + columns])}</div>'
                       for i in range(0, len(nodes), columns))
        edges = "".join(f'<polyline class="edge" data-from="{edge["from"]}" data-to="{edge["to"]}"/>'
                        for edge in scene["edges"])
        content = (f'<div class="diagram" style="--columns:{columns}">{rows}'
                   f'<svg class="diagram-edges" aria-hidden="true">{edges}</svg></div>')
        if scene["callout"]:
            content += f'<aside class="callout">{html.escape(scene["callout"])}</aside>'
    states = json.dumps(scene["states"], ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return template.substitute(
        width=plan["width"], height=plan["height"], mode="portrait" if plan["aspect"] == "9:16" else "landscape",
        style=scene["style"], theme=scene["theme"], title=html.escape(scene["title"]),
        series=html.escape(scene["series"]), badge=f'<div class="badge">{avatar}{badge}</div>' if avatar or badge else "",
        content=content, states=states, duration=scene["duration"], chapter=scene["chapter"], chapters=scene["chapters"],
        progress=100 * scene["chapter"] / scene["chapters"],
    )


def write_slides(plan, directory) -> list[Path]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    template = Template(TEMPLATE.read_text(encoding="utf-8"))
    paths = []
    for scene in plan["scenes"]:
        path = directory / f"{_stem(scene)}.html"
        path.write_text(_slide_markup(template, plan, scene), encoding="utf-8")
        paths.append(path)
    return paths


def _prepare_audio(plan, out):
    paths, durations = {}, {}
    for scene in plan["scenes"]:
        settings, narration = scene["tts"], scene["narration"]
        if settings["provider"] == "silent":
            continue
        fingerprint = tts.audio_fingerprint(settings, narration)
        cache = out / ".cache" / "audio" / fingerprint
        wav = tts.reusable_audio(cache, "narration", fingerprint)
        if wav is None:
            cache.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=out) as directory:
                work = Path(directory)
                clean = work / "narration.wav"
                tts.clean_audio(tts.synthesize_raw(settings, narration, work), clean)
                tts.wav_samples(clean)
                manifest = clean.with_suffix(".json")
                write_json(manifest, {"fingerprint": fingerprint, "audioSha256": tts.file_hash(clean)})
                publish(clean, cache / clean.name)
                publish(manifest, cache / manifest.name)
            wav = cache / "narration.wav"
        paths[scene["id"]] = wav
        durations[scene["id"]] = tts.wav_samples(wav) / tts.SAMPLE_RATE
    return paths, durations


def _encode_slide(scene, work, output):
    states = scene["states"]
    manifest = ["ffconcat version 1.0"]
    for index, state in enumerate(states):
        end = states[index + 1]["start"] if index + 1 < len(states) else scene["duration"]
        manifest.extend((f"file '{index:04d}.png'", f"option framerate {FPS}",
                         f"duration {end - state['start']:.9f}"))
    manifest.extend((f"file '{len(states) - 1:04d}.png'", f"option framerate {FPS}"))
    listing = work / "states.ffconcat"
    listing.write_text("\n".join(manifest) + "\n", encoding="utf-8")
    tts.run_media(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                   "-i", str(listing), "-vf", f"fps={FPS},format=yuv420p", "-frames:v", str(scene["frames"]),
                   "-an", "-c:v", "libx264", "-preset", "veryfast", "-threads", "4", "-crf", "19", str(output)])


def _render_scene(page, scene, slide, cache, out):
    with tempfile.TemporaryDirectory(dir=out) as directory:
        work = Path(directory)
        page.goto(slide.resolve().as_uri())
        page.evaluate("document.fonts.ready.then(() => Promise.all([...document.images].map(img => img.decode())))")
        for index, state in enumerate(scene["states"]):
            page.evaluate("window.renderAt", state["start"])
            page.screenshot(path=work / f"{index:04d}.png", animations="disabled")
        part, frame = work / "scene.mp4", work / "0000.png"
        _encode_slide(scene, work, part)
        manifest = work / "manifest.json"
        write_json(manifest, {"frame": tts.file_hash(frame), "video": tts.file_hash(part)})
        publish(frame, cache / "frame.png")
        publish(part, cache / "scene.mp4")
        publish(manifest, cache / manifest.name)


def _cached_scene(cache):
    try:
        manifest = json.loads((cache / "manifest.json").read_text(encoding="utf-8"))
        return (manifest["frame"] == tts.file_hash(cache / "frame.png")
                and manifest["video"] == tts.file_hash(cache / "scene.mp4"))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _render_slides(plan, slides, out):
    parts = []
    with ExitStack() as stack:
        page = None
        for scene, slide in zip(plan["scenes"], slides, strict=True):
            cache = out / ".cache" / "slides" / scene["cache_key"]
            if not _cached_scene(cache):
                if page is None:
                    try:
                        from playwright.sync_api import sync_playwright
                    except ImportError:
                        raise RuntimeError("PNG rendering needs Playwright and Chromium.") from None
                    playwright = stack.enter_context(sync_playwright())
                    executable = Path(playwright.chromium.executable_path)
                    system = shutil.which("chromium") or shutil.which("chromium-browser")
                    options = {"executable_path": system} if not executable.is_file() and system else {}
                    browser = playwright.chromium.launch(**options)
                    stack.callback(browser.close)
                    page = browser.new_page(viewport={"width": plan["width"], "height": plan["height"]},
                                            device_scale_factor=1)
                _render_scene(page, scene, slide, cache, out)
            publish(cache / "frame.png", out / "frames" / f"{_stem(scene)}.png")
            parts.append(cache / "scene.mp4")
    return parts


def _assemble(plan, parts, audio, out):
    with tempfile.TemporaryDirectory(dir=out) as directory:
        work = Path(directory)
        listing = work / "parts.ffconcat"
        paths = [f"file '../{part.relative_to(out).as_posix()}'" for part in parts]
        listing.write_text("ffconcat version 1.0\n" + "\n".join(paths) + "\n", encoding="utf-8")
        wav = work / "narration.wav"
        with wave.open(str(wav), "wb") as track:
            track.setparams((1, 2, tts.SAMPLE_RATE, 0, "NONE", "not compressed"))
            for scene in plan["scenes"]:
                samples = scene["frames"] * (tts.SAMPLE_RATE // FPS)
                source = audio.get(scene["id"])
                spoken = b""
                if source:
                    with wave.open(str(source), "rb") as reader:
                        spoken = reader.readframes(samples)
                track.writeframesraw(spoken)
                remaining = samples - len(spoken) // 2
                while remaining > 0:
                    block = min(remaining, tts.SAMPLE_RATE)
                    track.writeframesraw(b"\0" * (block * 2))
                    remaining -= block
        output = work / "longform.mp4"
        tts.run_media(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                       "-i", str(listing), "-i", str(wav), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                       "-c:a", "aac", "-movflags", "+faststart", str(output)])
        output.replace(out / output.name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--aspect", choices=ASPECTS, default="9:16")
    parser.add_argument("--tts", choices=("auto", "edge", "silent"), default="auto")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--export-article", action="store_true")
    args = parser.parse_args(argv)
    try:
        project = json.loads(args.project.read_text(encoding="utf-8"))
        base = args.project.resolve().parent
        plan = build_plan(project, args.aspect, args.tts, base=base)
        out = args.out.resolve()
        out.mkdir(parents=True, exist_ok=True)
        if args.export_article:
            write_article_draft(out / "article.md", plan["title"], plan["scenes"],
                                project.get("audience", ""), project.get("cta", ""))
        if not args.dry_run:
            audio, durations = _prepare_audio(plan, out)
            if durations:
                plan = build_plan(project, args.aspect, args.tts, base=base, durations=durations)
        slides = write_slides(plan, out / "slides")
        summary = {**plan, "scenes": [{key: value for key, value in scene.items() if key != "avatar"}
                                      for scene in plan["scenes"]]}
        write_json(out / "plan.json", summary)
        if not args.dry_run:
            parts = _render_slides(plan, slides, out)
            _assemble(plan, parts, audio, out)
        print(json.dumps(summary, ensure_ascii=False))
    except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
        print(f"longform_studio: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
