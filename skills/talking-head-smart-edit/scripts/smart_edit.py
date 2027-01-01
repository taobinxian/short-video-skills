#!/usr/bin/env python3
"""Analyze talking-head footage, then render a reviewed edit."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from difflib import SequenceMatcher
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import talking_head_editor as editor


CORRECTION = r"(?:重来|说错了|重说一遍|刚才那句)"
FILLER = re.compile(r"^(?:(?:呃|嗯|啊)[，、。,.!?！？\s]+)+")
SENTENCE_END = re.compile(r"[。！？.!?；;…][”’」』）\"']*$")
CARD_CUE = re.compile(r"第[一二三四五六七八九十\d]+步|以前.+?现在")


def clean(text):
    return text.replace("\u625b", "").strip()


def build_segments(duration, silences, silence_sec=0.45, pad=0.08, words=()):
    silences = [(start, end) for start, end in editor._union(silences, duration)
                if end - start + 1e-9 >= silence_sec]
    keep = editor.compute_keep_segments(duration, silences, silence_sec, pad, pad)
    words = [(start, end, word) for start, end, word in sorted(words)
             if not any(left <= (start + end) / 2 < right for left, right in silences)]
    segments = []

    def add(start, end, text="", silence=False):
        if end > start:
            segments.append({"id": f"segment-{len(segments) + 1:03d}", "start": start, "end": end,
                             "type": "silence" if silence else "speech", "cut": silence,
                             "reason": "空白停顿" if silence else "", "text": clean(text), "card": None})

    cursor = 0.0
    for span in keep:
        start, end = span["start"], span["end"]
        add(cursor, start, silence=True)
        spoken = [(a, b, word) for a, b, word in words if start <= (a + b) / 2 < end]
        sentence = []
        for (_, word_end, word), (next_start, _, _) in zip(spoken, spoken[1:]):
            sentence.append(word)
            if SENTENCE_END.search(word.rstrip()):
                boundary = min(end, editor._seconds((word_end + next_start) / 2))
                if start < boundary < end:
                    add(start, boundary, "".join(sentence))
                    start, sentence = boundary, []
        add(start, end, "".join(sentence) + (spoken[-1][2] if spoken else ""))
        cursor = end
    add(cursor, duration, silence=True)
    return segments


def mark_ng_takes(segments):
    previous, previous_text = None, ""
    for segment in segments:
        if segment["cut"] or segment["type"] != "speech":
            continue
        text = "".join(char for char in FILLER.sub("", segment["text"]).lower() if char.isalnum())
        if not text:
            continue
        standalone = re.fullmatch(CORRECTION, text)
        leading = re.match(CORRECTION, text)
        if previous is not None and (leading or SequenceMatcher(None, previous_text, text).ratio() >= 0.85):
            previous.update(cut=True, reason="下一句重拍了这段话")
        if standalone or re.search(CORRECTION + "$", text):
            segment.update(cut=True, reason="这句说错了")
            previous, previous_text = None, ""
        else:
            previous, previous_text = segment, text


def suggest_focus_cards(segments):
    card_starts = []
    elapsed = 0.0
    for segment in segments:
        if segment["cut"]:
            continue
        text = segment["text"].strip()
        if (segment["type"] == "speech" and not segment["card"] and CARD_CUE.search(text)
                and (len(card_starts) < 3 or elapsed - card_starts[-3] >= 60)):
            segment["card"] = {"type": "callout", "text": clean(text)[:18].rstrip("，、。；,.; ")}
        if segment["card"]:
            card_starts.append(elapsed)
        elapsed += segment["end"] - segment["start"]


def transcribe_words(source, model):
    with redirect_stdout(sys.stderr):
        try:
            import mlx_whisper
        except ImportError:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                import shutil as _shutil, subprocess as _sp, json as _json
                if _shutil.which("uv"):
                    code = (
                        "import json, sys, mlx_whisper\n"
                        "res = mlx_whisper.transcribe(sys.argv[1], path_or_hf_repo=sys.argv[2], word_timestamps=True, verbose=False)\n"
                        "out = [[w['start'], w['end'], w['word']] for s in res.get('segments', []) for w in s.get('words', [])]\n"
                        "sys.stdout.write(json.dumps(out, ensure_ascii=False))\n"
                    )
                    proc = _sp.run(
                        ["uv", "run", "--python", "3.12", "--with", "mlx-whisper", "python3", "-c", code, str(source), str(model)],
                        capture_output=True,
                        text=True,
                    )
                    if proc.returncode == 0 and proc.stdout.strip():
                        return [(float(a), float(b), str(w)) for a, b, w in _json.loads(proc.stdout)]
                raise ValueError("Install mlx-whisper (or run via `uv run --python 3.12 --with mlx-whisper`) or faster-whisper to use --whisper-model.") from exc
            recognizer = WhisperModel(str(model), device="cpu", compute_type="int8", local_files_only=True)
            segments, _ = recognizer.transcribe(str(source), word_timestamps=True)
            return [(word.start, word.end, word.word) for segment in segments for word in (segment.words or [])]
        result = mlx_whisper.transcribe(str(source), path_or_hf_repo=str(model), word_timestamps=True, verbose=False)
        return [(word["start"], word["end"], word["word"]) for segment in result["segments"]
                for word in segment.get("words", [])]


def check_destinations(out, names, *protected):
    if any((out / name).resolve() in protected for name in names):
        raise ValueError("An output path points to an input file. Choose a different output directory.")
    out.mkdir(parents=True, exist_ok=True)


def analyze(args, source, duration, audio):
    if (not all(map(math.isfinite, (args.silence_db, args.silence_sec, args.pad)))
            or args.silence_sec <= 0 or args.pad < 0):
        raise ValueError("Use a finite silence threshold, positive silence duration, and nonnegative padding.")
    model = args.whisper_model
    if model and not model.is_dir():
        raise ValueError("--whisper-model must point to a local model directory.")
    silences = editor.detect_silences(source, duration, args.silence_db, args.silence_sec) if audio else []
    words = transcribe_words(source, model) if model and audio else []
    segments = build_segments(duration, silences, args.silence_sec, args.pad, words)
    mark_ng_takes(segments)
    suggest_focus_cards(segments)
    check_destinations(args.out, ["segments.json"], source)
    path = args.out / "segments.json"
    with tempfile.TemporaryDirectory(dir=args.out) as directory:
        temporary = Path(directory) / path.name
        editor.write_json(temporary, {"input": clean(str(args.input)), "duration": duration,
                                      "silence_sec": args.silence_sec, "segments": segments})
        temporary.replace(path)
    return {"segments": str(path)}


def review_edl(segments, duration, aspect):
    cuts, silences, subtitles, overlays = [], [], [], []
    previous_end = 0
    for segment in segments:
        start, end = editor._ranges([[segment["start"], segment["end"]]])[0]
        if not previous_end <= start < end <= duration + 1e-9:
            raise ValueError("Review segments must be in order, within the source duration, and nonoverlapping.")
        previous_end = end
        if segment["type"] == "silence":
            silences.append([start, end])
        if segment["cut"]:
            cuts.append([start, end])
            continue
        bounds = {"start": start, "end": end}
        text = clean(segment["text"])
        if text:
            subtitles.append({**bounds, "text": text})
        card = segment.get("card")
        if card:
            text = clean(card["text"])
            if card["type"] != "callout" or not text:
                raise ValueError("Review cards require type callout and nonempty text.")
            overlays.append({**bounds, "type": "callout", "text": text})
    keep = editor.compute_keep_segments(duration, [], cut_ranges=cuts)
    if not keep:
        raise ValueError("The review leaves no footage to render.")
    return {"aspect": aspect, "duration": duration, "edited_duration": keep[-1]["edited_end"],
            "keep_segments": keep, "silences": silences,
            "subtitles": editor.map_overlays_to_edited_timeline(subtitles, keep),
            "overlays": editor.map_overlays_to_edited_timeline(overlays, keep)}


def render(args, source, duration, audio):
    review = json.loads(args.segments.read_text(encoding="utf-8"))
    edl = review_edl(review["segments"], duration, args.aspect)
    margins = (76, 144, 461) if args.aspect == "9:16" else None
    ass = editor.generate_ass_subtitles(edl["subtitles"], args.aspect, edl["overlays"],
                                        margins=margins, strip_trailing=True)
    files = {"video": "edited.mp4", "edl": "edl.json", "subtitles": "subtitles.ass"}
    if args.export_article:
        files["article"] = "article.md"
    check_destinations(args.out, files.values(), source, args.segments.resolve())
    with tempfile.TemporaryDirectory(dir=args.out) as directory:
        work = Path(directory)
        editor.write_json(work / files["edl"], edl)
        (work / files["subtitles"]).write_text(ass, encoding="utf-8")
        if args.export_article:
            title = " ".join(clean(args.title).split()) or "口播整理"
            paragraphs = [FILLER.sub("", item["text"]) for item in edl["subtitles"]]
            article = "\n\n".join([f"# {title}", *filter(None, paragraphs)]) + "\n"
            (work / files["article"]).write_text(article, encoding="utf-8")
        burned = editor.render_edit(source, work / files["video"], edl, ass, audio,
                                    args.zoom, loudnorm=args.loudnorm)
        for name in files.values():
            (work / name).replace(args.out / name)
    if "\nDialogue:" in ass and not burned:
        print("FFmpeg lacks ASS support. Subtitles and callouts are in subtitles.ass.", file=sys.stderr)
    return {**{key: str(args.out / name) for key, name in files.items()}, "subtitles_burned": burned}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    analysis = commands.add_parser("analyze")
    editing = commands.add_parser("render")
    for command in (analysis, editing):
        command.add_argument("--input", required=True, type=Path)
        command.add_argument("--out", required=True, type=Path)
    analysis.add_argument("--silence-sec", type=float, default=0.45)
    analysis.add_argument("--silence-db", type=float, default=-35)
    analysis.add_argument("--pad", type=float, default=0.08)
    analysis.add_argument("--whisper-model", type=Path, help="Local Whisper model directory for word timestamps.")
    editing.add_argument("--segments", required=True, type=Path)
    editing.add_argument("--title", default="口播整理")
    editing.add_argument("--aspect", choices=editor.CANVAS, default="9:16")
    for flag in ("zoom", "loudnorm", "export-article"):
        editing.add_argument("--" + flag, action="store_true")
    args = parser.parse_args(argv)
    try:
        source = args.input.resolve()
        if not source.is_file():
            raise ValueError("--input must point to a local video file.")
        duration, audio = editor.probe_media(source)
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("Input duration must be finite and positive.")
        handler = analyze if args.command == "analyze" else render
        print(json.dumps(handler(args, source, duration, audio), ensure_ascii=False))
    except (KeyError, TypeError, ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"smart_edit: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
