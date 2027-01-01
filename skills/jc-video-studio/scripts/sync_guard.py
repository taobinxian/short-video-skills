#!/usr/bin/env python3
"""General-Purpose Zero-Desync Subtitle & Audio-Visual Audit Gate for jc-video-studio.

Zero single-episode hardcoded word tables. Enforces:
  1. Algorithmic Chinese numeral/range/decimal + polyphone (航<->行) canonicalization + OpenCC t2s.
  2. Pre-TTS 100% verbatim single-line subtitle check (assert_verbatim_cues).
  3. Timeline structural invariant check (0 overlap, monotonic, bounded gaps & speech rate).
  4. Post-render MP4 Sync Audit Gate (verify_rendered_sync):
     - video vs audio duration diff <= 0.16s
     - normalized Pearson cross-correlation lag vs voice.wav <= 40ms (head & tail)
     - Playwright tl.seek(t) (DEFAULT suppressEvents=true!) declarative .sub-cue DOM match
     - Offline mlx_whisper real-audio verification (clean voice onset + MP4 transcript match)
     - Isolated per-run temporary directories (zero /tmp race conditions)
"""
from __future__ import annotations

import difflib
import json
import math
import re
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any, Sequence

try:
    from opencc import OpenCC
    _T2S = OpenCC("t2s")
except Exception:
    _T2S = None

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _cn_int_to_str(token: str) -> str:
    """Convert any Chinese integer or digit-by-digit year string (e.g. 二零二七, 十五, 二十, 三百) to Arabic."""
    if not token:
        return token
    # Pure digit-by-digit sequence (e.g. 二零二七 -> 2027, 一二三 -> 123)
    if all(ch in _CN_DIGITS for ch in token):
        return "".join(str(_CN_DIGITS[ch]) for ch in token)
    # Compound Chinese numeral (e.g. 十五 -> 15, 二十 -> 20, 二十五 -> 25, 一百二十 -> 120)
    total = 0
    section = 0
    number = 0
    for ch in token:
        if ch in _CN_DIGITS:
            number = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if unit == 10000:
                section = (section + number) * unit
                total += section
                section = 0
            else:
                if number == 0 and unit == 10 and section == 0:
                    number = 1
                section += number * unit
            number = 0
    return str(total + section + number)


def normalize_cn_numbers(text: str) -> str:
    """General algorithmic Chinese numeral, decimal, and range canonicalizer (no episode word table!)."""
    s = _T2S.convert(text) if _T2S else text
    s = s.strip().lower()
    # Polyphone guard: 航 -> 行 only in line-count / 逐行 contexts
    s = re.sub(r"([一二两三四五六七八九十百千几多逐半每0-9])航", r"\1行", s)
    # Decimals: 零点零零 -> 0.00, 一点五 -> 1.5
    def _dec(m: re.Match) -> str:
        left = _cn_int_to_str(m.group(1))
        right = "".join(str(_CN_DIGITS.get(c, c)) for c in m.group(2))
        return f"{left}.{right}"
    s = re.sub(r"([零〇一二两三四五六七八九十百千]+)点([零〇一二两三四五六七八九]+)", _dec, s)
    # Ranges: 零到两 / 三到八 / 一至两 / 一两 -> 02 / 38 / 12 (unified with 0–2 / 3-8)
    s = re.sub(r"([零〇一二两三四五六七八九十百千0-9]+)[到至]([零〇一二两三四五六七八九十百千0-9]+)",
               lambda m: _cn_int_to_str(m.group(1)) + _cn_int_to_str(m.group(2)), s)
    # Spoken list: 一二或三 -> 123
    s = re.sub(r"([一二两三四五六七八九0-9]+)或([一二两三四五六七八九0-9]+)", r"\1\2", s)
    # Any remaining Chinese integer tokens (十五 -> 15, 二零二七 -> 2027, 两三 -> 23)
    s = re.sub(r"[零〇一二两三四五六七八九十百千万]+", lambda m: _cn_int_to_str(m.group(0)), s)
    # Strip punctuation, dashes, spaces
    s = re.sub(r"[，。？！、：；,.?!:;'\"“”‘’（）()【】\[\]—–\-\s·/]", "", s)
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

        nt = normalize_cn_numbers(tts)
        ns = normalize_cn_numbers(sub)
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


def assert_timeline_invariants(timeline: dict[str, Any], *, max_gap_s: float = 1.25) -> None:
    """Verify zero cue overlaps, strict monotonicity, and healthy pacing bounds."""
    cues = timeline.get("cues") or timeline.get("lines") or []
    dur = float(timeline["duration"])
    if not cues:
        raise RuntimeError("TIMELINE_INVARIANT_FAIL: empty cues")
    errs: list[str] = []
    prev_e = 0.0
    for i, c in enumerate(cues):
        s, e = float(c["s"]), float(c["e"])
        if s < -0.001 or e > dur + 0.05:
            errs.append(f"#{i:02d} out-of-bounds [{s:.3f}, {e:.3f}] vs dur={dur:.3f}")
        if e <= s + 0.08:
            errs.append(f"#{i:02d} degenerate cue duration [{s:.3f}, {e:.3f}]")
        if i > 0 and s < prev_e - 0.002:
            errs.append(f"#{i:02d} overlap with prev cue: s={s:.3f} < prev_e={prev_e:.3f}")
        if i > 0 and (s - prev_e) > max_gap_s:
            errs.append(f"#{i:02d} dead-air gap {s - prev_e:.3f}s > {max_gap_s}s")
        prev_e = e
    if errs:
        raise RuntimeError("TIMELINE_INVARIANT_FAIL:\n" + "\n".join(errs[:15]))


def ffprobe_dur(path: Path) -> float:
    return float(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            text=True,
        ).strip()
    )


def measure_wav_speech_bounds(wav_path: Path, thresh_norm: float = 0.008) -> tuple[float, float, float]:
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


def _read_envelope_10ms(media_path: Path, ss: float, dur: float) -> list[float]:
    raw = subprocess.check_output(
        [
            "ffmpeg", "-v", "error", "-ss", f"{ss:.3f}", "-i", str(media_path),
            "-t", f"{dur:.3f}", "-ac", "1", "-ar", "1000", "-f", "s16le", "-",
        ]
    )
    s = struct.unpack(f"<{len(raw) // 2}h", raw)
    return [sum(abs(x) for x in s[i : i + 10]) / 10.0 for i in range(0, len(s), 10)]


def _normalized_cross_corr_lag_ms(ref: list[float], cand: list[float], max_lag_bins: int = 60) -> int:
    """Zero-mean Pearson normalized cross-correlation lag in ms (eliminates lag=0 bias!)."""
    best_l, best_r = 0, -2.0
    for lag in range(-max_lag_bins, max_lag_bins + 1):
        sa = max(0, -lag)
        sb = max(0, lag)
        n = min(len(ref) - sa, len(cand) - sb)
        if n <= 20:
            continue
        xs = ref[sa : sa + n]
        ys = cand[sb : sb + n]
        mx = sum(xs) / n
        my = sum(ys) / n
        num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
        dy = math.sqrt(sum((y - my) ** 2 for y in ys))
        r = num / (dx * dy) if (dx > 1e-9 and dy > 1e-9) else -1.0
        if r > best_r:
            best_r = r
            best_l = lag
    return best_l * 10


def assert_all_cues_waveform_onset(
    timeline: dict[str, Any],
    voice_wav: Path,
    *,
    max_lead_silence_s: float = 0.09,
) -> None:
    """Physical 100%-cue audit on clean voice.wav: blocks ANY cue appearing >90ms before real speech!"""
    with wave.open(str(voice_wav), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    samples = struct.unpack(f"<{nf * nch}h", raw)
    hop = int(sr * 0.01) * nch
    env = [
        math.sqrt(sum(x * x for x in samples[k : k + hop]) / len(samples[k : k + hop])) / 32768.0
        for k in range(0, len(samples), hop)
        if samples[k : k + hop]
    ]
    cues = timeline.get("cues") or timeline.get("lines") or []
    errs: list[str] = []
    for c in cues:
        i0 = max(0, int(float(c["s"]) * 100))
        i1 = min(len(env) - 1, int(float(c["e"]) * 100))
        first_sp = next((k for k in range(i0, i1 + 1) if env[k] >= 0.014), i1)
        lead_sil = (first_sp - i0) * 0.01
        if lead_sil > max_lead_silence_s:
            errs.append(f"#{c.get('idx', '?')} s={c['s']:.3f}s lead_silence={lead_sil:.2f}s > {max_lead_silence_s:.2f}s | '{c['sub']}'")
        # Also block 2-clause merged subtitles (with space/comma separator) that have >=240ms internal breath pause
        if not c.get("hide_sub") and (" " in c["sub"] or re.search(r"[，：；？！、]", c.get("tts", "")[:-1])):
            best_p, run = 0.0, 0
            for k in range(first_sp, i1 + 1):
                if env[k] < 0.010:
                    run += 1
                    best_p = max(best_p, run * 0.01)
                else:
                    run = 0
            if best_p >= 0.24:
                errs.append(f"#{c.get('idx', '?')} s={c['s']:.3f}s internal_pause={best_p:.2f}s >= 0.24s (unsplit 2-clause sub!) | '{c['sub']}'")
    if errs:
        raise RuntimeError(f"SYNC_AUDIT_FAIL: EARLY_SUBTITLE ({len(errs)}/{len(cues)} cues start during silence!):\n" + "\n".join(errs[:15]))


def verify_rendered_sync(
    mp4_path: Path,
    timeline_json: Path,
    *,
    voice_wav: Path | None = None,
    html_path: Path | None = None,
    run_whisper: bool = True,
    max_av_diff_s: float = 0.16,
    max_lag_ms: int = 40,
    min_whisper_sim: float = 0.72,
    max_onset_delta_s: float = 0.18,
) -> dict[str, Any]:
    """Mandatory post-render Sync Audit Gate on final MP4. Raises RuntimeError on any defect."""
    tl = json.loads(timeline_json.read_text(encoding="utf-8"))
    assert_timeline_invariants(tl)
    if voice_wav and voice_wav.is_file():
        assert_all_cues_waveform_onset(tl, voice_wav)
    lines = tl.get("cues") or tl["lines"]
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

    # 2. Normalized Pearson cross-correlation lag vs voice.wav (head + tail)
    head_lag_ms = 0
    tail_lag_ms = 0
    if voice_wav and voice_wav.is_file():
        head_lag_ms = _normalized_cross_corr_lag_ms(
            _read_envelope_10ms(voice_wav, 0.0, min(25.0, total_dur)),
            _read_envelope_10ms(mp4_path, 0.0, min(25.0, total_dur)),
        )
        tail_ss = max(0.0, total_dur - 28.0)
        tail_lag_ms = _normalized_cross_corr_lag_ms(
            _read_envelope_10ms(voice_wav, tail_ss, min(24.0, total_dur - tail_ss)),
            _read_envelope_10ms(mp4_path, tail_ss, min(24.0, total_dur - tail_ss)),
        )
        if abs(head_lag_ms) > max_lag_ms or abs(tail_lag_ms) > max_lag_ms:
            raise RuntimeError(f"SYNC_AUDIT_FAIL: audio lag vs voice.wav head={head_lag_ms:+d}ms tail={tail_lag_ms:+d}ms > {max_lag_ms}ms")

    # Pick 6 representative cues across duration (snap to nearest cue with >=4 spoken chars so 1-char interjections don't skew Whisper)
    long_idxs = [i for i, ln in enumerate(lines) if len(normalize_cn_numbers(ln["sub"])) >= 4]
    if not long_idxs:
        long_idxs = list(range(len(lines)))
    anchor_idxs = sorted({
        min(long_idxs, key=lambda i: abs(i - int(len(lines) * f)))
        for f in (0.04, 0.20, 0.40, 0.60, 0.80, 0.95)
    })
    anchors = [(idx, round((lines[idx]["s"] + lines[idx]["e"]) / 2.0, 3), lines[idx]) for idx in anchor_idxs]

    # 3. Playwright deterministic tl.seek(t) (DEFAULT suppressEvents=true!) DOM subtitle check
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
                # Allow subtitle intentionally muted during Act 1 slam if cue sets hide_sub=True
                expected = [] if ln.get("hide_sub") else [ln["sub"]]
                if vis["active"] != expected:
                    br.close()
                    raise RuntimeError(
                        f"SYNC_AUDIT_FAIL: DOM seek({mid_t}s) with suppressEvents=true showed {vis['active']} expected {expected}"
                    )
                dom_checks.append({"t": mid_t, "sub": ln["sub"], "ok": True})
            br.close()

    # 4. Offline mlx_whisper real-audio verification on final MP4 (isolated temp dir + tight margin!)
    whisper_checks = []
    if run_whisper:
        with tempfile.TemporaryDirectory(prefix="jc_sync_audit_") as td:
            tmp_dir = Path(td)
            clip_specs = []
            for idx, mid_t, ln in anchors:
                # Tight ±0.08s padding catches 150-250ms shift cleanly!
                pad_pre = 0.08
                ss = max(0.0, ln["s"] - pad_pre)
                actual_pre = ln["s"] - ss
                dur = max(0.55, (ln["e"] - ln["s"]) + actual_pre + 0.10)
                cwav = tmp_dir / f"anchor_{idx:03d}.wav"
                subprocess.run(
                    ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{ss:.3f}", "-i", str(mp4_path),
                     "-t", f"{dur:.3f}", "-ar", "16000", "-ac", "1", str(cwav)],
                    check=True,
                )
                clip_specs.append({"idx": idx, "t": mid_t, "sub": ln["sub"], "tts": ln.get("tts", ln["sub"]),
                                   "wav": str(cwav), "expected_onset": round(actual_pre, 3)})

            py_code = """
import json, sys, mlx_whisper
specs = json.loads(sys.argv[1])
model = "mlx-community/whisper-large-v3-turbo"
out = []
for sp in specs:
    res = mlx_whisper.transcribe(
        sp["wav"],
        path_or_hf_repo=model,
        language="zh",
        word_timestamps=True,
        condition_on_previous_text=False,
    )
    words = [w for seg in res.get("segments", []) for w in seg.get("words", [])]
    first_w = float(words[0]["start"]) if words else 0.0
    out.append({**sp, "heard": res.get("text", "").strip(), "heard_onset": round(first_w, 3)})
print(json.dumps(out, ensure_ascii=False))
"""
            w_out = subprocess.check_output(
                ["uv", "run", "--python", "3.12", "--with", "mlx-whisper", "python", "-c", py_code,
                 json.dumps(clip_specs, ensure_ascii=False)],
                text=True,
            ).strip().splitlines()[-1]
            heard_rows = json.loads(w_out)
            for row in heard_rows:
                ns = normalize_cn_numbers(row["sub"])
                nh = normalize_cn_numbers(row["heard"])
                sm = difflib.SequenceMatcher(None, ns, nh)
                sim = sm.ratio()
                # Also measure ground-truth recall (immune to Whisper short-clip echo repetition)
                matched = sum(b.size for b in sm.get_matching_blocks())
                recall = matched / max(1, len(ns))
                effective_sim = max(sim, recall if len(nh) <= len(ns) * 2.2 else sim)
                onset_delta = abs(float(row["heard_onset"]) - float(row["expected_onset"]))
                rec = {
                    "idx": row["idx"], "t": row["t"], "sub": row["sub"],
                    "heard": _T2S.convert(row["heard"]) if _T2S else row["heard"],
                    "sim": round(effective_sim, 2), "onset_delta_s": round(onset_delta, 3),
                }
                whisper_checks.append(rec)
                if effective_sim < min_whisper_sim:
                    raise RuntimeError(
                        f"SYNC_AUDIT_FAIL: MP4 audio at t={row['t']}s heard '{rec['heard']}' vs sub '{row['sub']}' (sim={effective_sim:.2f} < {min_whisper_sim})"
                    )
                if onset_delta > max_onset_delta_s:
                    raise RuntimeError(
                        f"SYNC_AUDIT_FAIL: MP4 onset drift at t={row['t']}s delta={onset_delta:.3f}s > {max_onset_delta_s}s"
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
