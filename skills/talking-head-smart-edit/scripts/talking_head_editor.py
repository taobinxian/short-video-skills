#!/usr/bin/env python3
"""Plan and render a cut from talking-head footage and original-timeline annotations.

Optional config keys: cut_ranges ([[start, end], ...]), subtitles ({start, end, text}),
overlays ({start, end, type, path or text, optional source_start}), and zoom (boolean).
Overlay paths are relative to the config. Use type broll for video, diagram for an
image card, and callout for text. ASS subtitles and callouts are burned into the
video when FFmpeg has libass. All timestamps are in seconds.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import unicodedata

SENTENCE_END = "。！？!?；;…"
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
    clauses, start, idx = [], 0, 0
    while idx < len(units):
        if units[idx] in SENTENCE_END or units[idx] in CLAUSE_END:
            end = idx + 1
            while end < len(units) and units[end] in NO_LINE_START:
                end += 1
            clauses.append(units[start:end])
            start = idx = end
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


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def run_media(args):
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{Path(args[0]).name} 失败：{result.stderr.strip()[-1400:]}")
    return result.stdout



CANVAS = {"9:16": (1080, 1920, 320), "16:9": (1920, 1080, 120)}
FPS = 30
SILENCE_EVENT = re.compile(r"\bsilence_(start|end):\s*(-?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)", re.I)


def _seconds(value):
    return round(value, 9)


def _union(ranges, duration):
    merged = []
    for start, end in sorted((start, end) for start, end in ranges):
        start, end = max(0, start), min(duration, end)
        if end <= start:
            continue
        if merged and start <= merged[-1][1] + 1e-9:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def parse_silencedetect(ffmpeg_stderr: str, total_duration: float) -> list[tuple[float, float]]:
    ranges = []
    start = None
    for event, value in SILENCE_EVENT.findall(ffmpeg_stderr):
        point = float(value)
        if event == "start":
            if start is None:
                start = point
        elif start is not None:
            ranges.append((start, point))
            start = None
    if start is not None:
        ranges.append((start, total_duration))
    return _union(ranges, total_duration)


def compute_keep_segments(duration, silences, min_silence=0.45, pad_pre=0.10, pad_post=0.12,
                          cut_ranges=None) -> list[dict]:
    """Keep speech with pre/post roll. Manual cuts remove their full range."""
    if not all(math.isfinite(value) and value >= 0 for value in (duration, min_silence, pad_pre, pad_post)):
        raise ValueError("Duration, minimum silence and padding must be finite and nonnegative.")
    removed = list(cut_ranges or [])
    for start, end in _union(silences, duration):
        if end - start + 1e-9 >= min_silence:
            removed.append((start + pad_post if start > 0 else 0,
                            end - pad_pre if end < duration else duration))
    keep = []
    cursor = edited = 0.0
    for start, end in [*_union(removed, duration), (duration, duration)]:
        if start - cursor > 1e-9:
            edited_end = _seconds(edited + start - cursor)
            keep.append({"start": _seconds(cursor), "end": _seconds(start),
                         "edited_start": edited, "edited_end": edited_end})
            edited = edited_end
        cursor = end
    return keep


def map_overlays_to_edited_timeline(overlays, keep_segments) -> list[dict]:
    """Split annotations at cuts, retaining the original B-roll playback offset."""
    mapped = []
    for overlay in overlays:
        for segment in keep_segments:
            start = max(overlay["start"], segment["start"])
            end = min(overlay["end"], segment["end"])
            if end <= start:
                continue
            shift = segment["edited_start"] - segment["start"]
            item = {**overlay, "start": _seconds(start + shift), "end": _seconds(end + shift)}
            if overlay.get("type") == "broll" or "source_start" in overlay:
                item["source_start"] = _seconds(overlay.get("source_start", 0) + start - overlay["start"])
            mapped.append(item)
    return sorted(mapped, key=lambda item: item["start"])


def _ass_time(centiseconds):
    minutes, seconds = divmod(centiseconds, 6000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds // 100:02d}.{seconds % 100:02d}"


def _ass_literal(text):
    # Disable override blocks and the special ASS newline/space sequences in source text.
    return re.sub(r"\\(?=[Nnh])", "＼", text.translate(str.maketrans("{}", "｛｝")))


def _dialogue(style, start, end, lines, layer=0):
    if end <= start:
        return ""
    text = r"\N".join(_ass_literal(line) for line in lines)
    return f"Dialogue: {layer},{_ass_time(start)},{_ass_time(end)},{style},,0,0,0,,{text}\n"


def generate_ass_subtitles(segments, aspect="9:16", overlays=(), *, margins=None, strip_trailing=False) -> str:
    width, height, bottom = CANVAS[aspect]
    left, right = (76, 126) if aspect == "9:16" else (112, 112)
    if margins is not None:
        left, right, bottom = margins
    font_size = 52 if aspect == "9:16" else 55
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Subtitle,Arial,{font_size},&H00FFFFFF,&H00FFFFFF,&H500D151E,&H500D151E,-1,0,0,0,100,100,0,0,3,10,0,2,{left},{right},{bottom},1
Style: Callout,Arial,{font_size - 6},&H00FFFFFF,&H00FFFFFF,&H20223844,&H20223844,-1,0,0,0,100,100,0,0,3,10,0,8,{left},{right},160,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = [header]
    previous_end = 0
    for segment in sorted(segments, key=lambda item: item["start"]):
        start = max(previous_end, round(segment["start"] * 100))
        end = round(segment["end"] * 100)
        cues = split_subtitles(" ".join(segment["text"].split()))
        if strip_trailing:
            for cue in cues:
                while cue:
                    cue[-1] = cue[-1].rstrip(" ，、。；,.;")
                    if cue[-1]:
                        break
                    cue.pop()
            cues = [cue for cue in cues if cue]
        if end <= start or not cues:
            continue
        weights = [sum(len(characters(line)) for line in cue) for cue in cues]
        span, total = end - start, sum(weights)
        boundary, elapsed = start, 0
        for cue, weight in zip(cues, weights):
            elapsed += weight
            next_boundary = start + round(span * elapsed / total)
            events.append(_dialogue("Subtitle", boundary, next_boundary, cue))
            boundary = next_boundary
        previous_end = end
    for item in overlays:
        if item["type"] == "callout":
            cues = split_subtitles(" ".join(item["text"].split()))
            if cues:
                events.append(_dialogue("Callout", round(item["start"] * 100), round(item["end"] * 100),
                                        cues[0], layer=1))
    return "".join(events)


def _input_options(restrict_input):
    return ["-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm"] if restrict_input else []


def probe_media(path, *, restrict_input=False):
    info = json.loads(run_media(["ffprobe", "-v", "error", *_input_options(restrict_input), "-show_entries",
                                 "format=duration:stream=codec_type", "-of", "json", str(path)]))
    if not any(stream["codec_type"] == "video" for stream in info["streams"]):
        raise ValueError("Input must contain a video stream.")
    return float(info["format"]["duration"]), any(stream["codec_type"] == "audio" for stream in info["streams"])


def detect_silences(path, duration, silence_db, min_silence, *, restrict_input=False):
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", *_input_options(restrict_input),
         "-i", str(path), "-map", "0:a:0", "-vn", "-af",
         f"asetpts=PTS-STARTPTS,silencedetect=noise={silence_db}dB:d={min_silence}", "-f", "null", "-"],
        capture_output=True, text=True, timeout=180,
    )
    if result.returncode:
        raise RuntimeError(f"Silence detection failed: {result.stderr[-1400:].strip()}")
    return parse_silencedetect(result.stderr, duration)


def _annotation(item, base, overlay=False):
    for key in ("start", "end"):
        if type(item.get(key)) not in (int, float) or not math.isfinite(item[key]):
            raise ValueError(f"Annotation {key} must be a finite time.")
    if item["start"] < 0 or item["end"] <= item["start"]:
        raise ValueError("Annotations need a nonnegative start and an end after the start.")
    kind = item.get("type") if overlay else "subtitle"
    if kind in ("callout", "subtitle"):
        if not isinstance(item.get("text"), str) or not item["text"].strip():
            raise ValueError(f"{kind} requires text.")
        return item
    if kind not in ("broll", "diagram") or not isinstance(item.get("path"), str) or not item["path"]:
        raise ValueError("An overlay requires type broll or diagram with a path, or a callout with text.")
    offset = item.get("source_start", 0)
    if type(offset) not in (int, float) or not math.isfinite(offset) or offset < 0:
        raise ValueError("source_start must be finite and nonnegative.")
    return {**item, "path": str((base / item["path"]).resolve())}


def _ranges(value):
    if not isinstance(value, list):
        raise ValueError("Cut and silence ranges must be a list.")
    for pair in value:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or not all(type(point) in (int, float) and math.isfinite(point) for point in pair)
                or pair[0] >= pair[1]):
            raise ValueError("Each cut or silence range needs a finite start and a greater end.")
    return value


def detect_subtitle_filter():
    filters = run_media(["ffmpeg", "-hide_banner", "-filters"])
    names = re.findall(r"^\s*\S+\s+(ass|subtitles)\s+V->V\b", filters, re.MULTILINE)
    return next((name for name in ("ass", "subtitles") if name in names), None)


def detect_filter_complex_file_option():
    version = re.match(r"ffmpeg version n?(\d+)\b", run_media(["ffmpeg", "-version"]))
    if version and int(version[1]) <= 6:
        listing = run_media(["ffmpeg", "-hide_banner", "-h", "full"])
        if re.search(r"^\s*-filter_complex_script\b", listing, re.MULTILINE):
            return "-filter_complex_script"
    return "-/filter_complex"


def render_edit(input_path, output, edl, ass, audio, zoom, *, loudnorm=True,
                subtitle_filter="auto", restrict_input=False) -> bool:
    """Render the edit and report whether ASS events were burned into the video."""
    has_events = "\nDialogue:" in ass
    if has_events and subtitle_filter == "auto":
        subtitle_filter = detect_subtitle_filter()
    burned = has_events and subtitle_filter is not None
    width, height, _ = CANVAS[edl["aspect"]]
    duration = edl["edited_duration"]
    keep = edl["keep_segments"]
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
               *_input_options(restrict_input), "-i", str(input_path)]
    geometry = (f"fps={FPS},scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},setsar=1")
    graph = []
    if len(keep) > 1:
        graph.append(f"[0:v:0]split={len(keep)}" + "".join(f"[srcv{i}]" for i in range(len(keep))))
        if audio:
            graph.append(f"[0:a:0]asplit={len(keep)}" + "".join(f"[srca{i}]" for i in range(len(keep))))
    concat = []
    for i, span in enumerate(keep):
        start, end = span["start"], span["end"]
        vsrc = f"srcv{i}" if len(keep) > 1 else "0:v:0"
        zoom_crop = (f",crop={int(width / 1.05) // 2 * 2}:{int(height / 1.05) // 2 * 2},scale={width}:{height},setsar=1"
                     if zoom and i % 2 else "")
        graph.append(f"[{vsrc}]setpts=PTS-STARTPTS,trim=start={start}:end={end},setpts=PTS-STARTPTS,"
                     f"{geometry}{zoom_crop}[v{i}]")
        concat.append(f"[v{i}]")
        if audio:
            asrc = f"srca{i}" if len(keep) > 1 else "0:a:0"
            length = end - start
            fade = min(0.015, length / 2)
            graph.append(f"[{asrc}]asetpts=PTS-STARTPTS,atrim=start={start}:end={end},asetpts=PTS-STARTPTS,"
                         f"afade=t=in:d={fade:.9f},afade=t=out:st={length - fade:.9f}:d={fade:.9f}[a{i}]")
            concat.append(f"[a{i}]")
    graph.append("".join(concat) + f"concat=n={len(keep)}:v=1:a={int(audio)}[cut]" + ("[audio]" if audio else ""))
    if audio and loudnorm:
        graph.append("[audio]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[aout]")
    base = "cut"
    index = 0
    for item in edl["overlays"]:
        if item["type"] == "callout":
            continue
        index += 1
        path = Path(item["path"])
        if not path.is_file():
            raise ValueError(f"Overlay media is missing: {path}")
        command += ["-i", str(path)]
        start, end = item["start"], item["end"]
        span = _seconds(end - start)
        offset = item.get("source_start", 0)
        card = item["type"] == "diagram"
        if card:
            w, h, x, y = int(width * 0.76) // 2 * 2, int(height * 0.48) // 2 * 2, "(W-w)/2", "H*0.16"
            fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease"
            offset = 0
        else:
            fit = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
            x = y = "0"
        graph.append(f"[{index}:v]setpts=PTS-STARTPTS,trim=start={offset},setpts=PTS-STARTPTS,"
                     f"{fit},setsar=1,tpad=stop_mode=clone:stop_duration={span},"
                     f"trim=duration={span},setpts=PTS-STARTPTS+{start}/TB[asset{index}]")
        graph.append(f"[{base}][asset{index}]overlay=x={x}:y={y}:eof_action=pass:repeatlast=0:"
                     f"enable='gte(t,{start})*lt(t,{end})'[overlay{index}]")
        base = f"overlay{index}"

    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        work = Path(directory)
        burn = f"{subtitle_filter}=subtitles.ass," if burned else ""
        graph.append(f"[{base}]{burn}format=yuv420p[vout]")
        (work / "subtitles.ass").write_text(ass, encoding="utf-8")
        (work / "filters.txt").write_text(";\n".join(graph), encoding="utf-8")
        command += ["-filter_complex_threads", "2", detect_filter_complex_file_option(), "filters.txt",
                    "-map", "[vout]"]
        if audio:
            command += ["-map", "[aout]" if loudnorm else "[audio]", "-c:a", "aac"]
        command += ["-t", str(duration), "-c:v", "libx264", "-preset", "veryfast", "-threads", "4",
                    "-movflags", "+faststart", "edited.mp4"]
        result = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=1800)
        if result.returncode:
            raise RuntimeError(f"FFmpeg editing failed: {result.stderr[-1800:].strip()}")
        (work / "edited.mp4").replace(output)
    return burned


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--aspect", choices=CANVAS, default="9:16")
    parser.add_argument("--silence-db", type=float, default=-35)
    parser.add_argument("--min-silence", type=float, default=0.45)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--duration", type=float)
    parser.add_argument("--silences-json", help="Inline JSON ranges or a JSON file path for dry runs.")
    args = parser.parse_args(argv)
    if not args.dry_run and (args.duration is not None or args.silences_json is not None):
        parser.error("--duration and --silences-json are dry-run options.")
    try:
        config = json.loads(args.config.read_text(encoding="utf-8")) if args.config else {}
        base = args.config.resolve().parent if args.config else Path.cwd()
        if not math.isfinite(args.silence_db) or not math.isfinite(args.min_silence) or args.min_silence <= 0:
            raise ValueError("Silence detection requires a finite threshold and a positive minimum duration.")
        if args.dry_run and args.duration is not None and args.silences_json is not None:
            value = args.silences_json.strip()
            duration = args.duration
            silences = _ranges(json.loads(value if value.startswith("[") else Path(value).read_text(encoding="utf-8")))
        else:
            if args.duration is not None or args.silences_json is not None:
                raise ValueError("Offline planning needs both --duration and --silences-json.")
            if not args.input or not args.input.is_file():
                raise ValueError("Provide --input or use --dry-run with --duration and --silences-json.")
            duration, audio = probe_media(args.input)
            silences = detect_silences(args.input, duration, args.silence_db, args.min_silence) if audio else []
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("Input duration must be finite and positive.")
        keep = compute_keep_segments(duration, silences, args.min_silence,
                                     cut_ranges=_ranges(config.get("cut_ranges", [])))
        overlays = [_annotation(item, base, overlay=True) for item in config.get("overlays", [])]
        subtitles = [_annotation(item, base) for item in config.get("subtitles", [])]
        edited_overlays = map_overlays_to_edited_timeline(overlays, keep)
        edited_subtitles = map_overlays_to_edited_timeline(subtitles, keep)
        edl = {"aspect": args.aspect, "duration": duration, "edited_duration": keep[-1]["edited_end"] if keep else 0,
               "keep_segments": keep, "silences": silences, "overlays": edited_overlays, "subtitles": edited_subtitles}
        ass = generate_ass_subtitles(edited_subtitles, args.aspect, edited_overlays)
        args.out.mkdir(parents=True, exist_ok=True)
        write_json(args.out / "edl.json", edl)
        (args.out / "subtitles.ass").write_text(ass, encoding="utf-8")
        if not args.dry_run:
            if not keep:
                raise ValueError("The edit leaves no footage to render. See edl.json.")
            burned = render_edit(args.input.resolve(), args.out / "edited.mp4", edl, ass, audio,
                                 config.get("zoom", True))
            if "\nDialogue:" in ass and not burned:
                print("FFmpeg lacks ASS support. Subtitles and callouts are in subtitles.ass.", file=sys.stderr)
        print(json.dumps(edl, ensure_ascii=False))
    except (KeyError, TypeError, ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"talking_head_editor: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
