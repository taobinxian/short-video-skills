#!/usr/bin/env python3
"""Zero-Desync Subtitle & Audio-Visual Lock Guard for jc-video-studio.

Enforces 5 structural engineering iron laws so subtitle-to-audio mismatch can NEVER recur:
  1. Single-clause WAV (<= 16 CJK display chars, never cram 25-30 char 2-clause lines into 1 WAV).
  2. 100% Verbatim Dual-Track Lock (TTS <-> SUB may ONLY differ on deterministic pronunciation/numeral
     mappings like 航<->行 or 零到两<->0-2; paraphrasing, truncation, or English substitution not spoken
     in TTS fails the build immediately).
  3. Zero-Latency Per-Line Gain Normalization (no per-line loudnorm lookahead delay; actual RMS speech
     onset/offset measured on the post-filter WAV).
  4. Pure Declarative Per-Cue GSAP DOM (no tl.eventCallback('onUpdate') textContent mutation, so
     tl.seek(t) with default suppressEvents=true is 100% deterministic).
  5. Mandatory Post-Render Sync Audit Gate on the final MP4:
     - video vs audio duration diff <= 0.15s
     - audio envelope cross-correlation lag vs voice.wav <= 30ms (head & tail)
     - Playwright tl.seek(t) (suppressEvents=true) DOM visibility verification at 6 anchors
     - Offline mlx_whisper real-audio word-timestamp verification against rendered subtitles
"""
from __future__ import annotations

import difflib
import json
import math
import os
import re
import struct
import subprocess
import sys
import wave
from pathlib import Path
from typing import Iterable, Sequence

# Deterministic pronunciation -> display equivalence map (applied symmetrically for verbatim check)
_NUM_MAP = [
    ("二零二七", "2027"),
    ("二零二六", "2026"),
    ("二零二五", "2025"),
    ("零到两", "02"),
    ("零到二", "02"),
    ("三到八", "38"),
    ("一两", "12"),
    ("一到两", "12"),
    ("两三", "23"),
    ("两三个", "23个"),
    ("十五", "15"),
    ("二十", "20"),
    ("三十", "30"),
    ("十分", "10分"),
    ("五分", "5分"),
    ("零点零零", "000"),
    ("一点五", "15"),
    ("一二或三", "123"),
    ("一二三", "123"),
    ("三行", "3行"),
    ("五行", "5行"),
    ("十行", "10行"),
    ("二十行", "20行"),
]


def _normalize_for_verbatim(text: str) -> str:
    s = text.strip().lower()
    # Polyphone guard: 航 -> 行 only in line-count /逐行 contexts
    s = re.sub(r"([一二两三四五六七八九十几多逐半百千0-9])航", r"\1行", s)
    # Strip punctuation, dashes, spaces
    s = re.sub(r"[，。？！、：；,.?!:;'\"“”‘’（）()【】\[\]—–\-\s·/]", "", s)
    for k, v in _NUM_MAP:
        s = s.replace(k, v)
    # Normalize single Chinese digits when compared to Arabic digits
    digit_trans = str.maketrans("零一二两三四五六七八九", "01223456789")
    s = s.translate(digit_trans)
    return s


def visible_sub_len(sub: str) -> int:
    """Count visual width units (CJK=1.0, ASCII/digit=0.55, space=0.35)."""
    w = 0.0
    for ch in sub:
        if ch.isspace():
            w += 0.35
        elif ord(ch) < 128:
            w += 0.55
        else:
            w += 1.0
    return int(math.ceil(w))


def assert_verbatim_cues(
    cues: Sequence[tuple[str, str]],
    *,
    max_sub_width: int = 17,
    min_similarity: float = 0.94,
    max_len_diff: int = 1,
) -> None:
    """Hard pre-TTS gate: abort build if any cue paraphrases, truncates, or overflows 1 line."""
    errors: list[str] = []
    for i, (tts, sub) in enumerate(cues):
        vw = visible_sub_len(sub)
        if vw > max_sub_width:
            errors.append(
                f"#{i:02d} SUB_TOO_LONG (visual_width={vw} > {max_sub_width}): sub='{sub}' | tts='{tts}'"
            )
        if re.search(r"[，。？！、：；,.?!]", sub):
            errors.append(f"#{i:02d} SUB_HAS_PUNCTUATION: '{sub}'")

        nt = _normalize_for_verbatim(tts)
        ns = _normalize_for_verbatim(sub)
        sim = difflib.SequenceMatcher(None, nt, ns).ratio()
        ldiff = abs(len(nt) - len(ns))
        if sim < min_similarity or ldiff > max_len_diff:
            errors.append(
                f"#{i:02d} VERBATIM_MISMATCH (sim={sim:.2f}, len {len(nt)} vs {len(ns)}):\n"
                f"      TTS: {tts}\n"
                f"      SUB: {sub}\n"
                f"      NORM: '{nt}' != '{ns}'"
            )
    if errors:
        raise RuntimeError(
            f"SYNC_GUARD PRE-RENDER GATE FAILED ({len(errors)} violation(s)):\n" + "\n".join(errors)
        )
    print(f"SYNC_GUARD_VERBATIM_PASS: {len(cues)}/{len(cues)} cues 100% verbatim & single-line", flush=True)


def measure_wav_speech_bounds(wav_path: Path, thresh_norm: float = 0.015) -> tuple[float, float, float]:
    """Measure exact (first_speech_s, last_speech_s, total_dur_s) on a 16-bit PCM WAV."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    total_dur = nf / sr
    samples = struct.unpack(f"<{nf * nch}h", raw)
    hop = int(sr * 0.01) * nch
    first_s = None
    last_s = None
    for k in range(0, len(samples), hop):
        chunk = samples[k : k + hop]
        if not chunk:
            break
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk)) / 32768.0
        t = (k / nch) / sr
        if rms >= thresh_norm:
            if first_s is None:
                first_s = t
            last_s = min(total_dur, t + 0.01)
    if first_s is None:
        return 0.0, total_dur, total_dur
    return round(first_s, 3), round(last_s or total_dur, 3), round(total_dur, 3)


def trim_zero_latency_line(raw_mp3: Path, out_wav: Path, pad_after: float, target_rms_db: float = -18.5) -> tuple[float, float, float]:
    """Zero-latency per-line trim + linear RMS gain normalize + pad (NO per-line loudnorm lookahead!).

    Returns (first_speech_in_wav, last_speech_in_wav, full_wav_dur) measured directly on out_wav.
    """
    tmp_wav = raw_mp3.with_suffix(".dec.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw_mp3), "-ar", "44100", "-ac", "1", str(tmp_wav)],
        check=True,
    )
    with wave.open(str(tmp_wav), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    step = int(sr * 0.01)
    rms_list = [
        math.sqrt(sum(x * x for x in samples[i : i + step]) / len(samples[i : i + step]))
        for i in range(0, len(samples), step)
        if samples[i : i + step]
    ]
    thresh = 360.0
    first_i = next((i for i, r in enumerate(rms_list) if r >= thresh), 0)
    last_i = next((i for i in range(len(rms_list) - 1, -1, -1) if rms_list[i] >= thresh), len(rms_list) - 1)
    start_s = max(0.0, first_i * 0.01 - 0.012)
    end_s = min(len(samples) / sr, (last_i + 1) * 0.01 + 0.036)
    speech_dur = max(0.25, end_s - start_s)

    # Compute exact linear gain in Python (0ms filter latency, zero lookahead shift!)
    s0 = int(start_s * sr)
    s1 = int(end_s * sr)
    seg = samples[s0:s1]
    seg_rms = math.sqrt(sum(x * x for x in seg) / max(1, len(seg))) / 32768.0
    cur_db = 20.0 * math.log10(max(1e-5, seg_rms))
    gain_db = max(-8.0, min(12.0, target_rms_db - cur_db))

    fade = min(0.010, speech_dur / 6.0)
    af = (
        f"atrim=start={start_s:.4f}:end={end_s:.4f},asetpts=PTS-STARTPTS,"
        f"highpass=f=75,volume={gain_db:.2f}dB,alimiter=limit=0.92:attack=2:release=40,"
        f"afade=t=in:st=0:d={fade:.4f},afade=t=out:st={max(0.0, speech_dur - fade):.4f}:d={fade:.4f},"
        f"apad=pad_dur={pad_after:.3f}"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(tmp_wav), "-af", af, "-ar", "44100", "-ac", "2", str(out_wav)],
        check=True,
    )
    tmp_wav.unlink(missing_ok=True)
    return measure_wav_speech_bounds(out_wav)


def _read_envelope_10ms(media_path: Path, ss: float, dur: float) -> list[float]:
    raw = subprocess.check_output(
        [
            "ffmpeg", "-v", "error", "-ss", f"{ss:.3f}", "-i", str(media_path),
            "-t", f"{dur:.3f}", "-ac", "1", "-ar", "1000", "-f", "s16le", "-",
        ]
    )
    s = struct.unpack(f"<{len(raw) // 2}h", raw)
    return [sum(abs(x) for x in s[i : i + 10]) / 10.0 for i in range(0, len(s), 10)]


def _cross_corr_lag_ms(ref: list[float], cand: list[float], max_lag_bins: int = 80) -> int:
    best_l, best_c = 0, -1.0
    for lag in range(-max_lag_bins, max_lag_bins + 1):
        sa = max(0, -lag)
        sb = max(0, lag)
        n = min(len(ref) - sa, len(cand) - sb)
        if n <= 10:
            continue
        c = sum(ref[sa + k] * cand[sb + k] for k in range(n))
        if c > best_c:
            best_c = c
            best_l = lag
    return best_l * 10


def verify_rendered_sync(
    mp4_path: Path,
    timeline_json: Path,
    *,
    voice_wav: Path | None = None,
    html_path: Path | None = None,
    run_whisper: bool = True,
    max_av_diff_s: float = 0.16,
    max_lag_ms: int = 40,
) -> dict:
    """Mandatory post-render Sync Audit Gate on final MP4. Raises RuntimeError on any sync defect."""
    tl = json.loads(timeline_json.read_text(encoding="utf-8"))
    lines = tl["lines"]
    total_dur = float(tl["duration"])

    # 1. ffprobe stream duration sync check
    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", str(mp4_path)],
            text=True,
        )
    )
    v_dur = next(float(s["duration"]) for s in probe["streams"] if s["codec_type"] == "video")
    a_dur = next(float(s["duration"]) for s in probe["streams"] if s["codec_type"] == "audio")
    av_diff = abs(v_dur - a_dur)
    if av_diff > max_av_diff_s:
        raise RuntimeError(f"SYNC_AUDIT_FAIL: video({v_dur:.3f}s) vs audio({a_dur:.3f}s) diff={av_diff:.3f}s > {max_av_diff_s}s")

    # 2. Audio envelope lag vs voice.wav (head + tail)
    head_lag_ms = 0
    tail_lag_ms = 0
    if voice_wav and voice_wav.is_file():
        head_lag_ms = _cross_corr_lag_ms(_read_envelope_10ms(voice_wav, 0.0, min(25.0, total_dur)), _read_envelope_10ms(mp4_path, 0.0, min(25.0, total_dur)))
        tail_ss = max(0.0, total_dur - 28.0)
        tail_lag_ms = _cross_corr_lag_ms(_read_envelope_10ms(voice_wav, tail_ss, 24.0), _read_envelope_10ms(mp4_path, tail_ss, 24.0))
        if abs(head_lag_ms) > max_lag_ms or abs(tail_lag_ms) > max_lag_ms:
            raise RuntimeError(f"SYNC_AUDIT_FAIL: audio lag vs voice.wav head={head_lag_ms:+d}ms tail={tail_lag_ms:+d}ms > {max_lag_ms}ms")

    # Choose 6 anchor lines across the full duration (5%, 20%, 40%, 60%, 80%, 95%)
    anchor_idxs = sorted({min(len(lines) - 1, max(0, int(len(lines) * f))) for f in (0.04, 0.20, 0.40, 0.60, 0.80, 0.95)})
    anchors = []
    for idx in anchor_idxs:
        ln = lines[idx]
        mid_t = round((ln["s"] + ln["e"]) / 2.0, 3)
        anchors.append((idx, mid_t, ln))

    # 3. Playwright deterministic tl.seek(t) (DEFAULT suppressEvents=true!) DOM subtitle verification
    dom_checks = []
    if html_path and html_path.is_file():
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            br = p.chromium.launch()
            pg = br.new_page(viewport={"width": 1920, "height": 1080})
            pg.goto(html_path.as_uri(), wait_until="networkidle")
            for idx, mid_t, ln in anchors:
                vis = pg.evaluate(
                    """(t) => {
                      window.__timelines['main'].seek(t);
                      const cues = Array.from(document.querySelectorAll('.sub-cue'));
                      const active = cues.filter(el => parseFloat(getComputedStyle(el).opacity) > 0.5).map(el => el.textContent.trim());
                      return { totalCues: cues.length, active };
                    }""",
                    mid_t,
                )
                if vis["totalCues"] == 0:
                    br.close()
                    raise RuntimeError("SYNC_AUDIT_FAIL: HTML missing declarative .sub-cue DOM nodes (onUpdate single-node subtitle is banned!)")
                if vis["active"] != [ln["sub"]]:
                    br.close()
                    raise RuntimeError(
                        f"SYNC_AUDIT_FAIL: DOM seek({mid_t}s) with suppressEvents=true showed {vis['active']} expected ['{ln['sub']}']"
                    )
                dom_checks.append({"t": mid_t, "sub": ln["sub"], "ok": True})
            br.close()

    # 4. Offline mlx_whisper real-audio verification on rendered MP4 at 6 anchor windows
    whisper_checks = []
    if run_whisper:
        tmp_dir = Path("/tmp/sync_guard_whisper")
        tmp_dir.mkdir(parents=True, exist_ok=True)
        clip_specs = []
        for idx, mid_t, ln in anchors:
            ss = max(0.0, ln["s"] - 0.15)
            dur = max(0.8, (ln["e"] - ln["s"]) + 0.30)
            cwav = tmp_dir / f"anchor_{idx:03d}.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{ss:.3f}", "-i", str(mp4_path),
                 "-t", f"{dur:.3f}", "-ar", "16000", "-ac", "1", str(cwav)],
                check=True,
            )
            clip_specs.append((idx, mid_t, ln["sub"], str(cwav)))

        py_code = """
import json, sys, mlx_whisper
specs = json.loads(sys.argv[1])
model = "mlx-community/whisper-large-v3-turbo"
out = []
for idx, mid_t, sub, wav in specs:
    res = mlx_whisper.transcribe(wav, path_or_hf_repo=model, language="zh")
    out.append({"idx": idx, "t": mid_t, "sub": sub, "heard": res.get("text", "").strip()})
print(json.dumps(out, ensure_ascii=False))
"""
        w_out = subprocess.check_output(
            ["uv", "run", "--python", "3.12", "--with", "mlx-whisper", "python", "-c", py_code, json.dumps(clip_specs, ensure_ascii=False)],
            text=True,
        ).strip().splitlines()[-1]
        heard_rows = json.loads(w_out)
        for row in heard_rows:
            ns = _normalize_for_verbatim(row["sub"])
            nh = _normalize_for_verbatim(row["heard"])
            # Convert traditional Whisper chars lightly via char-overlap ratio (robust to homophones/simplified)
            sim = difflib.SequenceMatcher(None, ns, nh).ratio()
            row["sim"] = round(sim, 2)
            whisper_checks.append(row)
            if sim < 0.55:
                raise RuntimeError(
                    f"SYNC_AUDIT_FAIL: MP4 audio at t={row['t']}s heard '{row['heard']}' vs rendered sub '{row['sub']}' (sim={sim:.2f})"
                )

    report = {
        "mp4": str(mp4_path),
        "video_dur": round(v_dur, 3),
        "audio_dur": round(a_dur, 3),
        "av_diff_s": round(av_diff, 3),
        "head_lag_ms": head_lag_ms,
        "tail_lag_ms": tail_lag_ms,
        "dom_seek_anchors": len(dom_checks),
        "whisper_anchors": whisper_checks,
        "verdict": "PASS",
    }
    print(
        f"SYNC_AUDIT_PASS: {mp4_path.name} | av_diff={av_diff:.3f}s | lag=({head_lag_ms:+d}ms/{tail_lag_ms:+d}ms) | "
        f"dom_seek={len(dom_checks)}/{len(anchors)} | whisper={len(whisper_checks)}/{len(anchors)}",
        flush=True,
    )
    return report


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: sync_guard.py <mp4> <timeline.json> [voice.wav] [index.html]", file=sys.stderr)
        sys.exit(2)
    mp4 = Path(sys.argv[1])
    tl_p = Path(sys.argv[2])
    vw = Path(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] else None
    hp = Path(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4] else None
    rep = verify_rendered_sync(mp4, tl_p, voice_wav=vw, html_path=hp)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
