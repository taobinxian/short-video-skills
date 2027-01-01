#!/usr/bin/env python3
"""
Local ffmpeg & script QA toolkit for ai-dialogue-director.

Commands:
  sheet         Extract frames every N seconds, burn timestamps, tile into a contact sheet,
                and run ffmpeg scene-change detection.
  check-script  Validate 4.6 chars/sec rhythm, <=130 chars/segment, <=14 chars/line,
                and export clean subtitles.txt (one sentence per line, no speaker prefix).
  voice-split   Extract a clean reference voice clip (WAV) from a generated segment.
  mix           Concatenate segments, normalize dialogue (+10dB with limiter), mix BGM (-10dB),
                optional speed factor, and optional bottom white-text black-outline SRT burn-in.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def run(cmd: list[str], capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def ffprobe_duration(video: Path) -> float:
    res = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video),
        ],
        capture=True,
    )
    return float(res.stdout.strip() or 0.0)


def cmd_sheet(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser().resolve()
    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not video.is_file():
        print(f"ERROR: video not found: {video}", file=sys.stderr)
        return 1

    duration = ffprobe_duration(video)
    interval = max(0.5, float(args.interval))
    cols = max(1, int(args.cols))
    tile_w = int(args.tile_width)

    frames_dir = out_dir / "frames"
    frames_dir.mkdir(exist_ok=True)
    for old in frames_dir.glob("frame_*.png"):
        old.unlink()

    # Extract 1 frame every `interval` seconds (avoid drawtext dependency on libfreetype)
    run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(video),
            "-vf",
            f"fps=1/{interval},scale={tile_w}:-2",
            str(frames_dir / "frame_%04d.png"),
        ]
    )

    frames = sorted(frames_dir.glob("frame_*.png"))
    if not frames:
        print("ERROR: no frames extracted", file=sys.stderr)
        return 1

    # Burn MM:SS timestamps via Pillow if available (works even when ffmpeg lacks drawtext)
    try:
        from PIL import Image, ImageDraw  # type: ignore

        for idx, fp in enumerate(frames):
            sec = int(round(idx * interval))
            label = f"{sec // 60:02d}:{sec % 60:02d}"
            with Image.open(fp) as im:
                im = im.convert("RGB")
                draw = ImageDraw.Draw(im)
                draw.rectangle([(6, 6), (68, 28)], fill=(0, 0, 0))
                draw.text((12, 10), label, fill=(255, 255, 255))
                im.save(fp)
    except Exception:
        pass

    rows = math.ceil(len(frames) / cols)
    sheet_path = out_dir / f"{video.stem}_contact_sheet.png"
    run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-framerate",
            "1",
            "-i",
            str(frames_dir / "frame_%04d.png"),
            "-vf",
            f"tile={cols}x{rows}:padding=4:color=0x111111",
            "-frames:v",
            "1",
            str(sheet_path),
        ]
    )

    # Detect scene cuts via ffmpeg showinfo
    scene_res = subprocess.run(
        [
            "ffmpeg",
            "-i",
            str(video),
            "-vf",
            f"select='gt(scene,{args.scene_threshold})',showinfo",
            "-f",
            "null",
            "-",
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    cuts = [0.0]
    for m in re.finditer(r"pts_time:([0-9]+(?:\.[0-9]+)?)", scene_res.stderr):
        t = round(float(m.group(1)), 2)
        if t - cuts[-1] >= 0.4:
            cuts.append(t)
    shots = []
    for i, start in enumerate(cuts):
        end = cuts[i + 1] if i + 1 < len(cuts) else round(duration, 2)
        shots.append({"shot": i + 1, "start": start, "end": end, "duration": round(end - start, 2)})

    report = {
        "video": str(video),
        "duration_sec": round(duration, 2),
        "interval_sec": interval,
        "frame_count": len(frames),
        "contact_sheet": str(sheet_path),
        "scene_threshold": args.scene_threshold,
        "detected_shots": len(shots),
        "shots": shots,
    }
    report_path = out_dir / f"{video.stem}_qa_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def count_spoken_chars(text: str) -> int:
    # Count CJK chars, digits, and Latin words/chars excluding punctuation & whitespace
    cleaned = re.sub(r"[\s\u3000，。！？、；：\"'“”‘’（）()【】\[\]《》—\-…·,.!?;:~`*_#|>]+", "", text)
    return len(cleaned)


def cmd_check_script(args: argparse.Namespace) -> int:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.is_file():
        print(f"ERROR: script not found: {script_path}", file=sys.stderr)
        return 1

    raw_lines = script_path.read_text(encoding="utf-8").splitlines()
    segments: list[dict] = []
    current: dict | None = None
    all_clean_sentences: list[str] = []

    seg_header_re = re.compile(r"^#{1,3}\s*(第\s*\d+[A-Z]?\s*段[^\n]*|Segment\s*\d+[^\n]*)", re.IGNORECASE)
    dialogue_re = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?([^：:\s*]{1,8})(?:\*\*)?\s*[：:]\s*(.+?)\s*$")
    meta_keys = {"标题", "选题", "格式", "时长", "要图", "用图", "备用拆分点", "台词核对", "画风", "画风三句", "场景", "人物", "尺度推进", "字幕", "全片设定", "定位", "来源", "日期", "状态"}

    has_seg_headers = any(seg_header_re.match(l) for l in raw_lines)
    if not has_seg_headers:
        current = {"name": "段1", "lines": []}

    for line in raw_lines:
        mh = seg_header_re.match(line)
        if mh:
            if current and current["lines"]:
                segments.append(current)
            current = {"name": mh.group(1).strip(), "lines": []}
            continue
        if current is None:
            continue
        md = dialogue_re.match(line)
        if md:
            speaker, spoken = md.group(1).strip(), md.group(2).strip()
            if speaker in meta_keys or line.lstrip().startswith(("- **", "* **")):
                continue
            current["lines"].append({"speaker": speaker, "text": spoken, "chars": count_spoken_chars(spoken)})
            # Clean pause markers like "……" for subtitle txt export
            sub_line = re.sub(r"…+", "，", spoken).strip()
            if sub_line:
                all_clean_sentences.append(sub_line)

    if current and current["lines"]:
        segments.append(current)

    max_seg_chars = int(args.max_seg_chars)
    max_line_chars = int(args.max_line_chars)
    cps = float(args.cps)

    issues: list[str] = []
    total_chars = 0
    seg_summary = []
    for seg in segments:
        seg_chars = sum(item["chars"] for item in seg["lines"])
        total_chars += seg_chars
        est_sec = round(seg_chars / cps, 1)
        long_lines = [item for item in seg["lines"] if item["chars"] > max_line_chars]
        if seg_chars > max_seg_chars:
            issues.append(f"{seg['name']} 台词 {seg_chars} 字超过上限 {max_seg_chars} 字（易被视频模型吞词）")
        for item in long_lines:
            issues.append(f"{seg['name']} 单句超 {max_line_chars} 字（{item['chars']} 字）：{item['speaker']}：{item['text']}")
        seg_summary.append(
            {
                "segment": seg["name"],
                "lines": len(seg["lines"]),
                "chars": seg_chars,
                "est_sec": est_sec,
                "over_seg_limit": seg_chars > max_seg_chars,
                "over_line_limit_count": len(long_lines),
            }
        )

    if args.export_txt:
        out_txt = Path(args.export_txt).expanduser().resolve()
        out_txt.parent.mkdir(parents=True, exist_ok=True)
        out_txt.write_text("\n".join(all_clean_sentences) + "\n", encoding="utf-8")

    result = {
        "script": str(script_path),
        "segment_count": len(segments),
        "total_sentences": len(all_clean_sentences),
        "total_chars": total_chars,
        "est_total_sec": round(total_chars / cps, 1),
        "cps_baseline": cps,
        "segments": seg_summary,
        "issues": issues,
        "passed": len(issues) == 0,
        "exported_txt": str(Path(args.export_txt).expanduser().resolve()) if args.export_txt else None,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 2


def cmd_voice_split(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            str(args.start),
            "-t",
            str(args.duration),
            "-i",
            str(video),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "24000",
            "-ac",
            "1",
            str(out),
        ]
    )
    print(json.dumps({"ok": True, "out": str(out), "start": args.start, "duration": args.duration}, ensure_ascii=False))
    return 0


def cmd_mix(args: argparse.Namespace) -> int:
    segments = [Path(p).expanduser().resolve() for p in args.segments]
    for seg in segments:
        if not seg.is_file():
            print(f"ERROR: segment not found: {seg}", file=sys.stderr)
            return 1
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    speed = float(args.speed)

    with tempfile.TemporaryDirectory(prefix="dialogue_mix_") as tmp:
        tmp_dir = Path(tmp)
        concat_list = tmp_dir / "concat.txt"
        concat_list.write_text(
            "\n".join(f"file '{str(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p in segments) + "\n",
            encoding="utf-8",
        )
        merged = tmp_dir / "merged.mp4"
        run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                str(merged),
            ]
        )

        v_filters = []
        if abs(speed - 1.0) > 1e-3:
            v_filters.append(f"setpts=PTS/{speed}")
        if args.srt:
            srt_esc = str(Path(args.srt).expanduser().resolve()).replace(":", "\\:")
            v_filters.append(
                f"subtitles='{srt_esc}':force_style='FontName=PingFang SC,FontSize=18,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=0,MarginV=24'"
            )

        voice_chain = f"volume={args.voice_db}dB,alimiter=limit=0.95"
        if abs(speed - 1.0) > 1e-3:
            voice_chain = f"atempo={speed}," + voice_chain

        cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(merged)]
        if args.bgm:
            bgm = Path(args.bgm).expanduser().resolve()
            cmd += ["-stream_loop", "-1", "-i", str(bgm)]
            fc = f"[0:a]{voice_chain}[v_a];[1:a]volume={args.bgm_db}dB[b_a];[v_a][b_a]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            if v_filters:
                fc = f"[0:v]{','.join(v_filters)}[vout];" + fc
                cmd += ["-filter_complex", fc, "-map", "[vout]", "-map", "[aout]"]
            else:
                cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[aout]"]
        else:
            if v_filters:
                cmd += ["-vf", ",".join(v_filters)]
            cmd += ["-af", voice_chain]

        cmd += ["-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
        run(cmd)

    print(json.dumps({"ok": True, "out": str(out), "duration_sec": round(ffprobe_duration(out), 2)}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="AI Dialogue Director local ffmpeg & script QA toolkit")
    sub = p.add_subparsers(dest="command", required=True)

    ps = sub.add_parser("sheet", help="Extract frames + timestamped contact sheet + scene cuts")
    ps.add_argument("video", help="Input video path")
    ps.add_argument("--out", required=True, help="Output directory")
    ps.add_argument("--interval", type=float, default=2.0, help="Frame sample interval in seconds (default 2.0)")
    ps.add_argument("--cols", type=int, default=5, help="Columns in contact sheet (default 5)")
    ps.add_argument("--tile-width", type=int, default=384, help="Tile width in pixels (default 384)")
    ps.add_argument("--scene-threshold", type=float, default=0.3, help="ffmpeg scene threshold (default 0.3)")
    ps.set_defaults(func=cmd_sheet)

    pc = sub.add_parser("check-script", help="Check 4.6 chars/s rhythm, <=130 chars/seg, <=14 chars/line")
    pc.add_argument("script", help="Script markdown file")
    pc.add_argument("--max-seg-chars", type=int, default=130)
    pc.add_argument("--max-line-chars", type=int, default=14)
    pc.add_argument("--cps", type=float, default=4.6)
    pc.add_argument("--export-txt", help="Optional path to write clean one-sentence-per-line subtitles.txt")
    pc.set_defaults(func=cmd_check_script)

    pv = sub.add_parser("voice-split", help="Extract clean reference voice WAV from a segment")
    pv.add_argument("video", help="Source video segment")
    pv.add_argument("--start", type=float, default=0.0, help="Start time in seconds")
    pv.add_argument("--duration", type=float, default=6.0, help="Clip duration in seconds")
    pv.add_argument("--out", required=True, help="Output WAV path")
    pv.set_defaults(func=cmd_voice_split)

    pm = sub.add_parser("mix", help="Concatenate segments, mix voice +10dB / BGM -10dB, optional speed & SRT")
    pm.add_argument("--segments", nargs="+", required=True, help="Ordered list of video segments")
    pm.add_argument("--bgm", help="Optional background music audio path")
    pm.add_argument("--srt", help="Optional SRT subtitle file to burn at bottom")
    pm.add_argument("--voice-db", type=float, default=10.0, help="Voice gain in dB (default +10)")
    pm.add_argument("--bgm-db", type=float, default=-10.0, help="BGM gain in dB (default -10)")
    pm.add_argument("--speed", type=float, default=1.0, help="Playback speed multiplier (e.g. 1.1)")
    pm.add_argument("--out", required=True, help="Output MP4 path")
    pm.set_defaults(func=cmd_mix)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
