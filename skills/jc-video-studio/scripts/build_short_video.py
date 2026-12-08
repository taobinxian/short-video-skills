#!/usr/bin/env python3
"""Build a JC聊AI vertical video, per-scene QA frames and two covers."""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import wave

import digital_human_provider as human
import tts_providers as tts

ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 1080, 1920
LAYOUTS = {"hook", "compare", "steps", "stat", "checklist", "cta"}
THEMES = {"work": "JC 的 AI 工作实录", "family": "JC 的 AI 养娃实录"}
SENTENCE_END = "。！？；!?;…"
CLAUSE_END = "，、：,:"
CLOSING = "”’」』）】》〉〕])"
NO_LINE_START = SENTENCE_END + CLAUSE_END + CLOSING


def characters(text):
    units = []
    for char in text:
        joins_previous = (
            unicodedata.category(char).startswith("M")
            or char == "\u200d" or "\U0001f3fb" <= char <= "\U0001f3ff"
            or (units and units[-1].endswith("\u200d"))
        )
        is_flag = "\U0001f1e6" <= char <= "\U0001f1ff"
        pairs_flag = is_flag and units and len(units[-1]) == 1 and "\U0001f1e6" <= units[-1] <= "\U0001f1ff"
        if units and (joins_previous or pairs_flag):
            units[-1] += char
        else:
            units.append(char)
    return units


def split_subtitles(text):
    units = characters(text.strip())
    clauses = []
    start = 0
    idx = 0
    while idx < len(units):
        if units[idx] in SENTENCE_END or units[idx] in CLAUSE_END:
            end = idx + 1
            while end < len(units) and units[end] in NO_LINE_START:
                end += 1
            clauses.append(units[start:end])
            start = end
            idx = end
        else:
            idx += 1
    if start < len(units):
        clauses.append(units[start:])

    def ends_sentence(segment):
        for ch in reversed(segment):
            if ch in CLOSING:
                continue
            return ch in SENTENCE_END
        return False

    lines = []
    for clause in clauses:
        if len(clause) <= 14:
            if lines and not ends_sentence(lines[-1]) and len(lines[-1]) + len(clause) <= 14:
                lines[-1] = lines[-1] + clause
            else:
                lines.append(clause)
        else:
            rem = list(clause)
            while len(rem) > 14:
                cut = 14
                if rem[cut] in NO_LINE_START:
                    while cut > 1 and rem[cut] in NO_LINE_START:
                        cut -= 1
                    cut = max(cut, 1)
                lines.append(rem[:cut])
                rem = rem[cut:]
            if rem:
                lines.append(rem)

    rendered = ["".join(line) for line in lines]
    return [rendered[i:i + 2] for i in range(0, len(rendered), 2)]


def checked_text(value, name, limit, *, optional=False):
    if value is None and optional:
        return ""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 必须为非空字符串")
    value = value.strip()
    if len(characters(value)) > limit:
        raise ValueError(f"{name} 最多 {limit} 个字")
    return value


def checked_number(value, name, minimum, maximum):
    if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{name} 必须在 {minimum} 到 {maximum} 之间")
    return value


def asset(config, key, base):
    if key in config:
        config[key] = human.local_file(config[key], base, key)


def validate_project(config, base):
    if not isinstance(config, dict):
        raise ValueError("project.json 根节点必须是对象")
    project = dict(config)
    theme = project.get("theme")
    if not isinstance(theme, str) or theme not in THEMES:
        raise ValueError("theme 必须是 work 或 family")
    project["series"] = THEMES[theme]
    project["episode"] = checked_text(project.get("episode"), "episode", 12)
    project["gapSec"] = checked_number(project.get("gapSec", 0.22), "gapSec", 0, 4)
    project["tailSec"] = checked_number(project.get("tailSec", 0.5), "tailSec", 0, 4)
    cover = project.get("cover")
    if not isinstance(cover, dict):
        raise ValueError("cover 必须是对象")
    project["cover"] = cover = dict(cover)
    cover["title"] = checked_text(cover.get("title"), "cover.title", 32)
    cover["subtitle"] = checked_text(cover.get("subtitle"), "cover.subtitle", 36, optional=True)
    asset(project, "avatarPath", base)
    asset(cover, "avatarPath", base)
    project_tts = project.get("tts", {})
    if not isinstance(project_tts, dict):
        raise ValueError("tts 必须是对象")
    if project_tts.get("provider") == "custom_audio":
        tts.validate_settings({**project_tts, "audioPath": "."})
    else:
        tts.validate_settings(project_tts)

    scenes = project.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("scenes 必须是非空数组")
    project["scenes"] = []
    ids = set()
    for scene in scenes:
        if not isinstance(scene, dict):
            raise ValueError("每幕必须为对象")
        scene = dict(scene)
        scene_id = scene.get("id")
        if not isinstance(scene_id, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}", scene_id):
            raise ValueError("分镜 id 需要 1 至 40 位英数、下划线或连字符，且以英数开头")
        if scene_id.lower() in ids:
            raise ValueError(f"分镜 id 重复：{scene_id}")
        ids.add(scene_id.lower())
        layout = scene.get("layout")
        if not isinstance(layout, str) or layout not in LAYOUTS:
            raise ValueError(f"{scene_id}: layout 须为 {', '.join(sorted(LAYOUTS))}")
        scene["title"] = checked_text(scene.get("title"), f"{scene_id}.title", 30)
        scene["text"] = checked_text(scene.get("text"), f"{scene_id}.text", 600)
        scene["subtitle"] = checked_text(scene.get("subtitle", scene["text"]), f"{scene_id}.subtitle", 600)
        scene["subtitle"] = re.sub(r"\s+", " ", scene["subtitle"])
        scene["subtitleLeadSec"] = checked_number(scene.get("subtitleLeadSec", 0), "subtitleLeadSec", 0, 4)
        scene["qaFrac"] = checked_number(scene.get("qaFrac", 0.84), "qaFrac", 0, 1)
        scene["subtitleNote"] = checked_text(scene.get("subtitleNote"), f"{scene_id}.subtitleNote", 30, optional=True)
        asset(scene, "avatarPath", base)
        human.validate_clip(scene, base)
        validate_layout(scene)

        override = scene.get("tts", {})
        if not isinstance(override, dict):
            raise ValueError(f"{scene_id}.tts 必须为对象")
        settings = {**project_tts, **override}
        if "audioPath" in scene:
            settings["audioPath"] = scene["audioPath"]
            if "provider" not in override:
                settings["provider"] = "custom_audio"
        if "audioPath" in settings:
            settings["audioPath"] = human.local_file(settings["audioPath"], base, f"{scene_id}.audioPath")
            scene["audioPath"] = settings["audioPath"]
        scene["tts"] = tts.validate_settings(settings)
        project["scenes"].append(scene)
    return project


def validate_layout(scene):
    layout = scene["layout"]
    limits = {"compare": (2, 2), "steps": (3, 4), "stat": (2, 3), "checklist": (2, 5)}
    if layout in {"hook", "cta"}:
        scene["detail"] = checked_text(scene.get("detail"), f"{layout}.detail", 52)
    if layout == "stat":
        scene["value"] = checked_text(scene.get("value"), "stat.value", 12)
    if layout == "checklist":
        scene["tag"] = checked_text(scene.get("tag"), "checklist.tag", 12, optional=True) or "今晚试一题"
    if layout in limits:
        minimum, maximum = limits[layout]
        items = scene.get("items")
        if not isinstance(items, list) or not minimum <= len(items) <= maximum:
            raise ValueError(f"{layout}.items 需要 {minimum} 至 {maximum} 项")
        clean_items = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError(f"{layout}.items 每项必须为对象")
            clean_items.append({
                "label": checked_text(item.get("label"), f"{layout}.items.label", 18),
                "text": checked_text(item.get("text"), f"{layout}.items.text", 38, optional=True),
            })
        scene["items"] = clean_items


def make_timeline(scenes, sample_counts, fps, gap, tail):
    frame = 0
    sample_rate = tts.SAMPLE_RATE
    timed = []
    for index, (scene, samples) in enumerate(zip(scenes, sample_counts, strict=True)):
        lead = scene.get("subtitleLeadSec", 0)
        if lead >= samples / sample_rate:
            raise ValueError(f"{scene['id']}: subtitleLeadSec 超过该幕配音时长")
        padding = tail if index == len(scenes) - 1 else gap
        start_sample = round(frame * sample_rate / fps)
        target_sample = start_sample + samples + round(padding * sample_rate)
        end_frame = (target_sample * fps + sample_rate - 1) // sample_rate
        start, end = frame / fps, end_frame / fps
        speech_end = (start_sample + samples) / sample_rate
        subtitles = split_subtitles(scene.get("subtitle", scene["text"]))
        weights = [sum(max(1, len(characters(line.strip()))) for line in cue) for cue in subtitles]
        total_weight = sum(weights)
        cue_start = start + lead
        elapsed = 0
        cues = []
        for lines, weight in zip(subtitles, weights):
            boundary = cue_start + (speech_end - cue_start) * elapsed / total_weight
            elapsed += weight
            cue_end = speech_end if elapsed == total_weight else cue_start + (speech_end - cue_start) * elapsed / total_weight
            cues.append({"start": boundary, "end": cue_end, "lines": lines})
        timed.append({
            "id": scene["id"], "layout": scene.get("layout"), "startFrame": frame, "endFrame": end_frame,
            "startSample": start_sample, "audioSamples": samples, "start": start,
            "speechEnd": speech_end, "end": end, "subtitles": cues,
        })
        frame = end_frame
    return {"fps": fps, "totalFrames": frame, "totalDuration": frame / fps,
            "totalSamples": round(frame * sample_rate / fps), "scenes": timed}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def publish(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=f".{destination.name}.", delete=False) as temp:
        temp_path = Path(temp.name)
    try:
        shutil.copyfile(source, temp_path)
        temp_path.chmod(0o644)
        temp_path.replace(destination)
    finally:
        temp_path.unlink(missing_ok=True)


def log(message):
    print(message, file=sys.stderr, flush=True)


def prepare_audio(project, run_dir, cache_dir, reuse_dir, fps):
    audio = run_dir / "audio"
    audio.mkdir()
    paths, counts, reused = [], [], []
    for scene in project["scenes"]:
        scene_id, narration, settings = scene["id"], scene["text"], scene["tts"]
        fingerprint = tts.audio_fingerprint(settings, narration)
        wav = audio / f"{scene_id}.wav"
        cached = tts.reusable_audio(reuse_dir, scene_id, fingerprint, target=wav)
        if cached:
            reused.append(scene_id)
        else:
            with tempfile.TemporaryDirectory(dir=run_dir) as raw_dir:
                raw = tts.synthesize_raw(settings, narration, Path(raw_dir))
                tts.clean_audio(raw, wav)
        sample_count = tts.wav_samples(wav)
        manifest = wav.with_suffix(".json")
        write_json(manifest, {"fingerprint": fingerprint, "audioSha256": tts.file_hash(wav)})
        publish(wav, cache_dir / wav.name)
        publish(manifest, cache_dir / manifest.name)
        paths.append(wav)
        counts.append(sample_count)
        log(f"配音 {scene_id} · {sample_count / tts.SAMPLE_RATE:.2f} 秒" + (" · 复用" if cached else ""))

    timeline = make_timeline(project["scenes"], counts, fps, project["gapSec"], project["tailSec"])
    write_json(run_dir / "timeline.json", timeline)
    mix = run_dir / "narration.wav"
    with wave.open(str(mix), "wb") as track:
        track.setparams((1, 2, tts.SAMPLE_RATE, 0, "NONE", "not compressed"))
        position = 0
        for path, scene in zip(paths, timeline["scenes"], strict=True):
            track.writeframesraw(b"\0" * (2 * (scene["startSample"] - position)))
            with wave.open(str(path), "rb") as part:
                track.writeframesraw(part.readframes(scene["audioSamples"]))
            position = scene["startSample"] + scene["audioSamples"]
        track.writeframesraw(b"\0" * (2 * (timeline["totalSamples"] - position)))
    return mix, timeline, paths, reused


def avatar_data(path, cache):
    if not path:
        return ""
    if path not in cache:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-frames:v", "1",
             "-vf", "scale=480:480:force_original_aspect_ratio=decrease", "-c:v", "png",
             "-f", "image2pipe", "-"], capture_output=True, check=True,
        )
        if not result.stdout:
            raise ValueError(f"头像无法解码：{path}")
        cache[path] = "data:image/png;base64," + base64.b64encode(result.stdout).decode("ascii")
    return cache[path]


def render_scene(page, scene, timing, output, fps, crf):
    frame_count = timing["endFrame"] - timing["startFrame"]
    clip = scene.get("clipPath")
    pipe_codec = "png" if clip else "mjpeg"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "image2pipe", "-framerate", str(fps), "-c:v", pipe_codec, "-i", "pipe:0"]
    if clip:
        cmd += ["-ss", str(scene["clipStart"]), "-i", clip, "-filter_complex_threads", "2",
                "-filter_complex",
                f"[1:V:0]{human.clip_filters(fps, frame_count / fps)}[base];"
                "[base][0:v]overlay=shortest=1:format=auto,format=yuv420p[v]", "-map", "[v]"]
    else:
        cmd += ["-vf", "scale=in_range=pc:out_range=tv,format=yuv420p"]
    cmd += ["-an", "-frames:v", str(frame_count), "-c:v", "libx264", "-preset", "veryfast",
            "-threads", "4", "-crf", str(crf), "-pix_fmt", "yuv420p", str(output)]
    page.evaluate("window.showScene", scene)
    page.evaluate("document.fonts.ready.then(() => Promise.all([...document.images].map(image => image.decode())))")
    screenshot = {"type": "png", "omit_background": True} if clip else {"type": "jpeg", "quality": 92}
    with tempfile.TemporaryFile() as encoder_log:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=encoder_log) as encoder:
            try:
                for frame in range(timing["startFrame"], timing["endFrame"]):
                    page.evaluate("window.renderAt", frame / fps)
                    encoder.stdin.write(page.screenshot(**screenshot))
                encoder.stdin.close()
            except BrokenPipeError:
                encoder.wait()
            except BaseException:
                encoder.kill()
                raise
            if encoder.wait():
                encoder_log.seek(0)
                raise RuntimeError(f"分镜 {scene['id']} 编码失败：{encoder_log.read().decode(errors='replace')[-1600:]}")
    frame_info = tts.run_media(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                 "-show_entries", "stream=nb_frames", "-of", "json", str(output)])
    streams = json.loads(frame_info)["streams"]
    actual_count = streams[0].get("nb_frames") if streams else None
    actual_count = int(str(actual_count).strip().rstrip(",")) if actual_count is not None else None
    if actual_count != frame_count:
        raise RuntimeError(f"分镜 {scene['id']} 帧数异常（计划 {frame_count}，实际 {actual_count}）")
    log(f"渲染 {scene['id']} · {frame_count} 帧")


def render_assets(project, timeline, directory, fps, crf):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        raise RuntimeError("缺少 Playwright，请先安装 playwright 和 Chromium") from None
    media = {}
    badge = f"{project['series']} · {project['episode']}"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
            page.goto((ROOT / "templates" / "vertical_studio.html").as_uri())
            page.evaluate("window.setup", {"theme": project["theme"], "badge": badge,
                                          "totalDuration": timeline["totalDuration"]})
            parts = []
            for index, (scene, timing) in enumerate(zip(project["scenes"], timeline["scenes"], strict=True)):
                part = directory / f"segment_{index:04d}.mp4"
                artwork = {**scene, **timing, "overlayOnly": bool(scene.get("clipPath")),
                           "avatar": avatar_data(scene.get("avatarPath", project.get("avatarPath")), media)}
                render_scene(page, artwork, timing, part, fps, crf)
                parts.append(part)
            page.goto((ROOT / "templates" / "cover_studio.html").as_uri())
            cover = {**project["cover"], "theme": project["theme"], "badge": badge,
                     "avatar": avatar_data(project["cover"].get("avatarPath", project.get("avatarPath")), media)}
            for height, label in [(1920, "9x16"), (1440, "3x4")]:
                page.set_viewport_size({"width": WIDTH, "height": height})
                page.evaluate("window.renderCover", cover)
                page.evaluate("document.fonts.ready.then(() => Promise.all([...document.images].map(image => image.decode())))")
                page.screenshot(path=directory / f"cover_{label}.png")
            browser.close()
    except Error as exc:
        raise RuntimeError(f"Playwright 渲染失败：{exc}") from None
    return parts


def mux_video(parts, narration, output, timeline, bgm, bgm_volume):
    concat = output.parent / "segments.txt"
    entries = zip(parts, timeline["scenes"], strict=True)
    concat.write_text("".join(
        f"file '{part.name}'\nduration {(scene['endFrame'] - scene['startFrame']) / timeline['fps']:.9f}\n"
        for part, scene in entries
    ), encoding="utf-8")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "concat", "-safe", "1", "-i", str(concat), "-i", str(narration), "-map", "0:v:0"]
    if bgm and bgm_volume > 0:
        cmd += [
            "-stream_loop", "-1", "-i", str(bgm), "-filter_complex",
            f"[2:a:0]aresample=44100,aformat=channel_layouts=mono,volume={bgm_volume}[bed];"
            "[1:a:0][bed]amix=inputs=2:duration=first:normalize=0,"
            "alimiter=limit=0.94:level=false:latency=true[audio]", "-map", "[audio]",
        ]
    else:
        cmd += ["-map", "1:a:0"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "1",
            "-t", f"{timeline['totalDuration']:.9f}", "-movflags", "+faststart", str(output)]
    tts.run_media(cmd)


def verify_mp4(path, timeline):
    info = json.loads(tts.run_media([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height,nb_frames,sample_rate,channels",
        "-of", "json", str(path),
    ]))
    video = next((stream for stream in info["streams"] if stream.get("codec_type") == "video"), {})
    audio = next((stream for stream in info["streams"] if stream.get("codec_type") == "audio"), {})
    duration = float(info["format"]["duration"])
    if (video.get("codec_name"), video.get("width"), video.get("height"), video.get("nb_frames")) != (
        "h264", WIDTH, HEIGHT, str(timeline["totalFrames"])
    ):
        raise RuntimeError("成片视频编码、尺寸或帧数与计划不一致")
    if (audio.get("codec_name"), audio.get("sample_rate"), audio.get("channels")) != ("aac", "44100", 1):
        raise RuntimeError("成片音频须为 AAC、44100 Hz、单声道")
    if abs(duration - timeline["totalDuration"]) > 1 / timeline["fps"]:
        raise RuntimeError("成片时长与时间轴相差超过一帧")
    return duration


def capture_qa(video, directory, project, timeline):
    output = []
    for scene, timing in zip(project["scenes"], timeline["scenes"], strict=True):
        frames = timing["endFrame"] - timing["startFrame"]
        local_frame = min(frames - 1, int(frames * scene["qaFrac"]))
        when = (timing["startFrame"] + local_frame) / timeline["fps"]
        path = directory / f"qa_{scene['id']}.jpg"
        tts.run_media([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{when:.9f}", "-i", str(video),
            "-map", "0:v:0", "-frames:v", "1", "-q:v", "2", str(path),
        ])
        if not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f"未生成抽帧：{scene['id']}")
        output.append(path)
    return output


def asr_qa(project, paths, directory):
    output = directory / "asr_qa.json"
    script = r"""
import json, os, sys, unicodedata
from pathlib import Path
from mlx_whisper import transcribe

def comparable(text):
    return "".join(char for char in unicodedata.normalize("NFKC", text).lower() if char.isalnum())

def distance(expected, heard):
    row = list(range(len(heard) + 1))
    for index, target in enumerate(expected, 1):
        next_row = [index]
        for column, actual in enumerate(heard, 1):
            next_row.append(min(next_row[-1] + 1, row[column] + 1, row[column - 1] + (actual != target)))
        row = next_row
    return row[-1]

model = os.environ.get("JC_ASR_MODEL", "mlx-community/whisper-large-v3-turbo")
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for scene in data:
    heard = transcribe(scene.pop("wav"), path_or_hf_repo=model, language="zh", verbose=False)["text"].strip()
    expected = comparable(scene["expected"])
    scene["heard"] = heard
    scene["characterErrorRate"] = round(distance(expected, comparable(heard)) / max(len(expected), 1), 4)
Path(sys.argv[2]).write_text(json.dumps({"model": model, "scenes": data}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
"""
    inputs = directory / "asr_inputs.json"
    write_json(inputs, [{"id": scene["id"], "expected": scene["text"], "wav": str(path)}
                        for scene, path in zip(project["scenes"], paths, strict=True)])
    result = subprocess.run(
        ["uv", "run", "--no-project", "--offline", "--with", "mlx-whisper",
         "--python", os.environ.get("JC_ASR_PYTHON", "3.12"), "python", "-c", script, str(inputs), str(output)],
        capture_output=True, text=True, env={**os.environ, "HF_HUB_OFFLINE": "1"},
    )
    if result.returncode or not output.is_file():
        raise RuntimeError(f"本地 ASR 校对失败，请检查 mlx-whisper 与模型缓存：{result.stderr.strip()[-1400:]}")
    return output


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-json", type=Path, required=True)
    parser.add_argument("--out-mp4", type=Path, required=True)
    for option in ("work-dir", "qa-dir", "cover-dir", "reuse-audio-dir", "bgm"):
        parser.add_argument(f"--{option}", type=Path)
    parser.add_argument("--bgm-volume", type=float, default=0.08)
    parser.add_argument("--fps", type=int, default=20)
    parser.add_argument("--crf", type=int, default=21)
    parser.add_argument("--rate", help="覆盖项目默认配音语速，例如 +5%% 或 0%%")
    parser.add_argument("--verify-asr", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def plan_build(args, project, *, omnihuman_env=None):
    out = args.out_mp4.resolve()
    if out.suffix.lower() != ".mp4":
        raise ValueError("--out-mp4 必须以 .mp4 结尾")
    if out == args.project_json.resolve():
        raise ValueError("项目输入与 MP4 输出不能使用同一文件")
    checked_number(args.fps, "fps", 1, 60)
    checked_number(args.crf, "crf", 0, 51)
    checked_number(args.bgm_volume, "bgm-volume", 0, 1)
    if args.bgm and not args.bgm.is_file():
        raise ValueError(f"--bgm 文件不存在：{args.bgm}")
    if args.reuse_audio_dir and not args.reuse_audio_dir.is_dir():
        raise ValueError(f"--reuse-audio-dir 目录不存在：{args.reuse_audio_dir}")
    work = (args.work_dir or (out.parent / f"{out.stem}_work")).resolve()
    qa = (args.qa_dir or (out.parent / "qa")).resolve()
    covers = (args.cover_dir or (out.parent / "covers")).resolve()
    result = {
        "status": "dry-run" if args.dry_run else "ok", "outMp4": str(out), "resolution": [WIDTH, HEIGHT],
        "fps": args.fps, "timeline": str(work / "timeline.json"), "audioDir": str(work / "audio"),
        "qaFrames": [str(qa / f"qa_{scene['id']}.jpg") for scene in project["scenes"]],
        "covers": [str(covers / label) for label in ("cover_9x16.png", "cover_3x4.png")],
        "asrQa": str(work / "asr_qa.json") if args.verify_asr else None,
        "scenes": [{"id": scene["id"], "layout": scene["layout"], "tts": scene["tts"]["provider"],
                    "overlayOnly": bool(scene.get("clipPath")), "clipProvider": scene.get("clipProvider")}
                   for scene in project["scenes"]],
    }
    inputs = {args.project_json.resolve()}
    if args.bgm:
        inputs.add(args.bgm.resolve())
    for record in [project, project["cover"], *project["scenes"]]:
        inputs.update(Path(record[key]).resolve() for key in ("audioPath", "avatarPath", "clipPath") if key in record)
    outputs = {out, Path(result["timeline"]), *(Path(name) for name in result["qaFrames"] + result["covers"])}
    if result["asrQa"]:
        outputs.add(Path(result["asrQa"]))
    for scene in project["scenes"]:
        outputs.update(work / "audio" / f"{scene['id']}.{ext}" for ext in ("wav", "json"))
    for scene, planned in zip(project["scenes"], result["scenes"], strict=True):
        if scene.get("clipPath") or scene.get("clipProvider") != "omnihuman":
            continue
        if omnihuman_env is None:
            omnihuman_env = human.load_omnihuman_env()
        path = work / "clips" / f"{scene['id']}_omnihuman.mp4"
        if path.resolve() == out:
            raise ValueError("--out-mp4 不能覆盖 OmniHuman 分镜缓存")
        outputs.add(path)
        missing = [key for key, value in human.omnihuman_credentials(omnihuman_env).items() if not value]
        if not all(scene.get(field, "").strip() for field in ("clipImageUrl", "clipAudioUrl")):
            upload_key = "VOLC_OMNIHUMAN_UPLOAD_CMD"
            if not omnihuman_env.get(upload_key, "").strip():
                missing.append(upload_key)
        planned["overlayOnly"] = True
        planned["clipGeneration"] = {
            "status": "cached" if path.is_file() else "will_generate",
            "path": str(path), "configReady": not missing, "missingConfig": missing,
        }
    if inputs.intersection(path.resolve() for path in outputs):
        raise ValueError("输入素材与输出文件路径重叠，请更换输出目录")
    return result


def build(args):
    source = args.project_json.resolve()
    config = json.loads(source.read_text(encoding="utf-8-sig"))
    if args.rate is not None and isinstance(config, dict) and isinstance(config.get("tts", {}), dict):
        config["tts"] = {**config.get("tts", {}), "rate": args.rate}
    project = validate_project(config, source.parent)
    has_omnihuman = any(scene.get("clipProvider") == "omnihuman" and "clipPath" not in scene
                        for scene in project["scenes"])
    omnihuman_env = human.load_omnihuman_env() if has_omnihuman else None
    summary = plan_build(args, project, omnihuman_env=omnihuman_env)
    if args.dry_run:
        return summary
    for scene, planned in zip(project["scenes"], summary["scenes"], strict=True):
        generation = planned.get("clipGeneration")
        if generation and generation["status"] == "cached":
            scene["clipPath"] = generation["path"]
        if "clipPath" in scene:
            human.probe_clip(Path(scene["clipPath"]), scene["clipStart"])
        elif generation:
            if generation["missingConfig"]:
                missing = ", ".join(generation["missingConfig"])
                raise ValueError(f"{scene['id']} 的 OmniHuman 配置缺少 {missing}，请配置凭证及素材公网 URL 或上传命令")
        elif "clipProvider" in scene:
            result = human.generate_clip(human.ClipRequest(scene["clipProvider"], scene["id"], 0))
            raise ValueError(result.message)

    cache = Path(summary["audioDir"])
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".jc-build-", dir=cache.parent) as temp:
        directory = Path(temp)
        narration, timeline, paths, reused = prepare_audio(project, directory, cache, args.reuse_audio_dir, args.fps)
        for scene, planned, timing, audio in zip(project["scenes"], summary["scenes"], timeline["scenes"],
                                                paths, strict=True):
            generation = planned.get("clipGeneration")
            if generation and "clipPath" not in scene:
                avatar = scene.get("avatarPath") or project.get("avatarPath")
                request = human.ClipRequest(
                    "omnihuman", scene["id"], timing["audioSamples"] / tts.SAMPLE_RATE,
                    avatar_path=Path(avatar) if avatar else None, audio_path=audio,
                    image_url=scene.get("clipImageUrl", ""), audio_url=scene.get("clipAudioUrl", ""),
                    prompt=scene.get("clipPrompt", ""), output_dir=Path(generation["path"]).parent,
                )
                path = human.omnihuman_adapter(
                    request, human.omnihuman_credentials(omnihuman_env), env=omnihuman_env,
                )
                human.probe_clip(path, scene["clipStart"])
                scene["clipPath"] = str(path)
                generation["status"] = "generated"
        report = asr_qa(project, paths, directory) if args.verify_asr else None
        parts = render_assets(project, timeline, directory, args.fps, args.crf)
        video = directory / "video.mp4"
        mux_video(parts, narration, video, timeline, args.bgm, args.bgm_volume)
        duration = verify_mp4(video, timeline)
        frames = capture_qa(video, directory, project, timeline)
        publish(video, Path(summary["outMp4"]))
        publish(directory / "timeline.json", Path(summary["timeline"]))
        if report:
            publish(report, Path(summary["asrQa"]))
        for frame, destination in zip(frames, summary["qaFrames"], strict=True):
            publish(frame, Path(destination))
        for destination in map(Path, summary["covers"]):
            publish(directory / destination.name, destination)
    summary.update(sizeBytes=Path(summary["outMp4"]).stat().st_size,
                   durationSec=duration, frames=timeline["totalFrames"], reusedAudio=reused)
    return summary


def main(argv=None):
    args = parse_args(argv)
    try:
        summary = build(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, wave.Error) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

