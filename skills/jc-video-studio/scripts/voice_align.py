#!/usr/bin/env python3
"""Natural Paragraph-Beat TTS + Forced Monotonic Pinyin DP Alignment Engine.

Solves BOTH audio rhythm AND subtitle sync simultaneously:
  1. Synthesize TTS in coherent natural paragraph beats (45-95 CJK chars, 2-4 sentences, real punctuation)
     so voice prosody, cadence, breathing, and emotion sound 100% human (zero 1.5s choppy stitches).
  2. Speech-gated RMS/ebur128 leveling + sibilant-safe trim (-45 dBFS, 40ms pre-roll, 80ms post-roll)
     + exact integer PCM frame accumulation (0ms rounding drift).
  3. Align pre-declared semantic <=16-char verbatim cues inside each beat using offline mlx_whisper
     (with initial_prompt=beat_tts) + Monotonic Pinyin/Syllable Needleman-Wunsch DP + outlier
     interpolation + Acoustic RMS/VAD energy-valley snapping (±80ms).
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import struct
import subprocess
import tempfile
import unicodedata
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Sequence
from urllib.request import ProxyHandler, Request, build_opener

from pypinyin import Style, lazy_pinyin

try:
    from opencc import OpenCC
    _T2S = OpenCC("t2s")
except Exception:
    _T2S = None

import sync_guard

_DIRECT_OPENER = build_opener(ProxyHandler({}))
DEFAULT_ENV_FILE = Path("~/.config/jc-video-studio/volc_speech.env").expanduser()
DEFAULT_SPEAKER = "zh_male_taocheng_uranus_bigtts"
DEFAULT_WHISPER_MODEL = os.environ.get("VOICE_ALIGN_MODEL", "mlx-community/whisper-large-v3-turbo")

_PUNCT_RE = re.compile(r"[，。？！、：；,.?!:;'\"“”‘’（）()【】\[\]—–\-\s·/]")
_CJK_RE = re.compile(r"[\u3400-\u9fff]")


def load_volc_config(env_file: Path = DEFAULT_ENV_FILE) -> dict[str, str]:
    keys = ("VOLC_SPEECH_API_KEY", "VOLC_SPEECH_HOST", "VOLC_SPEECH_SPEAKER_ID")
    values: dict[str, str] = {}
    if env_file.is_file():
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip().removeprefix("export ")
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k in keys:
                values[k] = v.strip().strip('"').strip("'")
    cfg = {k: os.environ.get(k, values.get(k, "")).strip() for k in keys}
    cfg["VOLC_SPEECH_HOST"] = cfg["VOLC_SPEECH_HOST"] or "https://openspeech.bytedance.com"
    return cfg


def synth_doubao_v3(
    text: str,
    cfg: dict[str, str],
    *,
    speaker: str = DEFAULT_SPEAKER,
    speech_rate: int = 11,
    context_text: str | None = None,
) -> bytes:
    """Doubao 2.0 v3 unidirectional TTS with automatic seed-tts-2.0 / seed-icl-2.0 routing."""
    resource = "seed-icl-2.0" if speaker.startswith("S_") else "seed-tts-2.0"
    additions: dict[str, Any] = {"disable_markdown_filter": True}
    if context_text:
        additions["context_texts"] = [context_text]
    payload = {
        "user": {"uid": "jc-video-studio"},
        "req_params": {
            "text": text,
            "speaker": speaker,
            "audio_params": {"format": "mp3", "sample_rate": 24000, "speech_rate": speech_rate},
            "additions": json.dumps(additions, ensure_ascii=False),
        },
    }
    req = Request(
        cfg["VOLC_SPEECH_HOST"].rstrip("/") + "/api/v3/tts/unidirectional",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-api-key": cfg["VOLC_SPEECH_API_KEY"],
            "X-Api-Resource-Id": resource,
            "X-Api-Request-Id": str(uuid.uuid4()),
        },
    )
    buf = bytearray()
    with _DIRECT_OPENER.open(req, timeout=90) as resp:
        for chunk in resp:
            line = chunk.decode("utf-8").strip().removeprefix("data:").strip()
            if not line or line == "[DONE]":
                continue
            ev = json.loads(line)
            if ev.get("data"):
                buf.extend(base64.b64decode(ev["data"], validate=True))
            elif ev.get("code") not in (None, 0, 20000000):
                raise RuntimeError(f"Doubao v3 TTS error: {ev}")
    if not buf:
        raise RuntimeError("Doubao v3 TTS returned empty audio")
    return bytes(buf)


def _to_simplified(text: str) -> str:
    return _T2S.convert(text) if _T2S else text


def _int_to_cn_pinyin(tok: str) -> list[tuple[str, str]]:
    """Map Arabic digits to spoken Chinese pinyin (10->shi, 15->shi wu, 20->er shi, 2027->er ling er qi)."""
    d_map = {"0": "ling", "1": "yi", "2": "er", "3": "san", "4": "si",
             "5": "wu", "6": "liu", "7": "qi", "8": "ba", "9": "jiu"}
    tok = unicodedata.normalize("NFKC", tok)
    if not tok.isascii() or not tok.isdigit():
        return [(tok, tok)]
    if len(tok) == 4 and tok.startswith(("19", "20")):  # Years read digit-by-digit
        return [(d, d_map[d]) for d in tok]
    n = int(tok)
    if n == 0:
        return [("0", "ling")]
    if n < 10:
        s_n = str(n)
        return [(s_n, d_map[s_n])]
    if n < 20:
        out = [("10", "shi")]
        if n % 10:
            out.append((str(n % 10), d_map[str(n % 10)]))
        return out
    if n < 100:
        out = [(str(n // 10), d_map[str(n // 10)]), ("10", "shi")]
        if n % 10:
            out.append((str(n % 10), d_map[str(n % 10)]))
        return out
    return [(d, d_map[d]) for d in tok]


def _tokenize_phonetic(text: str) -> list[dict[str, Any]]:
    """Convert text into phonetic units (1 per CJK char or ASCII word/digit) with syllable keys."""
    s = unicodedata.normalize("NFKC", _to_simplified(text))
    s = re.sub(r"([一二两三四五六七八九十百千几多逐半每0-9])航", r"\1行", s)
    units: list[dict[str, Any]] = []
    i = 0
    while i < len(s):
        ch = s[i]
        if _PUNCT_RE.match(ch):
            i += 1
            continue
        if _CJK_RE.match(ch):
            py = lazy_pinyin(ch, style=Style.NORMAL)[0].lower()
            units.append({"char": ch, "py": py, "weight": 1.0})
            i += 1
        elif ch.isalnum():
            j = i
            while j < len(s) and s[j].isalnum():
                j += 1
            tok = s[i:j].lower()
            if tok.isdigit():
                for ch_d, py_d in _int_to_cn_pinyin(tok):
                    units.append({"char": ch_d, "py": py_d, "weight": 0.9})
            else:
                units.append({"char": tok, "py": tok, "weight": max(1.0, min(2.2, len(tok) * 0.45))})
            i = j
        else:
            i += 1
    return units


def _phonetic_sim(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if a in ("er", "liang") and b in ("er", "liang"):
        return 0.95
    if (a == "c" and b in ("xi", "si", "sei")) or (b == "c" and a in ("xi", "si", "sei")):
        return 0.85
    if (a == "ai" and b in ("ai", "ei")) or (b == "ai" and a in ("ai", "ei")):
        return 0.9
    if a[:1] == b[:1] and len(a) >= 2 and len(b) >= 2:
        return 0.45
    return -0.6


def trim_and_level_beat(
    raw_mp3: Path,
    out_wav: Path,
    pad_after: float,
    *,
    target_lufs: float = -16.0,
) -> tuple[int, int, float, float]:
    """Speech-gated leveling + sibilant-safe trim (-45 dBFS, 40ms pre / 80ms post) + exact PCM frames.

    Returns (num_frames, sample_rate, first_speech_s, last_speech_s) measured on out_wav.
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
    hop = int(sr * 0.01)
    rms_list = [
        math.sqrt(sum(x * x for x in samples[i : i + hop]) / len(samples[i : i + hop])) / 32768.0
        for i in range(0, len(samples), hop)
        if samples[i : i + hop]
    ]
    # -45 dBFS (~0.0056) protects Chinese sibilants (s/sh/x/q/f/h)
    thresh = 0.0056
    first_i = next((i for i, r in enumerate(rms_list) if r >= thresh), 0)
    last_i = next((i for i in range(len(rms_list) - 1, -1, -1) if rms_list[i] >= thresh), max(0, len(rms_list) - 1))
    start_s = max(0.0, first_i * 0.01 - 0.040)
    end_s = min(len(samples) / sr, (last_i + 1) * 0.01 + 0.080)
    speech_dur = max(0.30, end_s - start_s)

    # Speech-gated RMS: average ONLY active frames (>= -42 dBFS) so internal pauses never over-boost beat!
    active_sq = []
    for idx in range(max(0, int(start_s * 100)), min(len(rms_list), int(end_s * 100) + 1)):
        if rms_list[idx] >= 0.008:
            active_sq.append(rms_list[idx] ** 2)
    gated_rms = math.sqrt(sum(active_sq) / max(1, len(active_sq))) if active_sq else 0.08
    cur_db = 20.0 * math.log10(max(1e-5, gated_rms))
    # Target speech-gated RMS ~ -17.5 dBFS corresponds closely to -16 LUFS without clipping
    gain_db = max(-8.0, min(10.0, (target_lufs - 1.5) - cur_db))

    fade = min(0.012, speech_dur / 8.0)
    af = (
        f"atrim=start={start_s:.4f}:end={end_s:.4f},asetpts=PTS-STARTPTS,"
        f"highpass=f=70,volume={gain_db:.2f}dB,alimiter=limit=0.90:attack=2:release=45,"
        f"afade=t=in:st=0:d={fade:.4f},afade=t=out:st={max(0.0, speech_dur - fade):.4f}:d={fade:.4f},"
        f"apad=pad_dur={pad_after:.3f}"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(tmp_wav), "-af", af, "-ar", "44100", "-ac", "2", str(out_wav)],
        check=True,
    )
    tmp_wav.unlink(missing_ok=True)
    first_sp, last_sp, _ = sync_guard.measure_wav_speech_bounds(out_wav, thresh_norm=0.008)
    with wave.open(str(out_wav), "rb") as wf:
        nf = wf.getnframes()
        out_sr = wf.getframerate()
    return nf, out_sr, first_sp, last_sp


def _wav_rms_envelope(wav_path: Path, hop_ms: int = 10) -> tuple[list[float], float]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    samples = struct.unpack(f"<{nf * nch}h", raw)
    hop = int(sr * hop_ms / 1000.0) * nch
    env = [
        math.sqrt(sum(x * x for x in samples[k : k + hop]) / len(samples[k : k + hop])) / 32768.0
        for k in range(0, len(samples), hop)
        if samples[k : k + hop]
    ]
    return env, hop_ms / 1000.0


def _snap_to_valley(t: float, env: list[float], hop_s: float, window_s: float = 0.085) -> float:
    """Snap a cue boundary within ±window_s to the quietest acoustic RMS energy valley."""
    if not env:
        return t
    center = int(round(t / hop_s))
    rad = int(round(window_s / hop_s))
    lo = max(0, center - rad)
    hi = min(len(env) - 1, center + rad)
    best_i = center
    best_val = env[min(len(env) - 1, max(0, center))]
    for i in range(lo, hi + 1):
        # Slight preference for staying close to DP anchor when valley is flat
        score = env[i] + 0.0004 * abs(i - center)
        if score < best_val:
            best_val = score
            best_i = i
    return round(best_i * hop_s, 3)


def _whisper_beat_words(beat_specs: list[dict[str, Any]], model: str = DEFAULT_WHISPER_MODEL) -> list[list[dict[str, Any]]]:
    """Run offline mlx_whisper across beats (with per-WAV sidecar JSON cache so re-runs are instant!)."""
    results: list[list[dict[str, Any]] | None] = [None] * len(beat_specs)
    todo: list[tuple[int, dict[str, Any], Path]] = []
    for idx, sp in enumerate(beat_specs):
        wav_p = Path(sp["wav"])
        cache_p = wav_p.with_suffix(".asr.json")
        if cache_p.is_file() and cache_p.stat().st_mtime >= wav_p.stat().st_mtime:
            try:
                cached = json.loads(cache_p.read_text(encoding="utf-8"))
                if cached.get("prompt") == sp["prompt"] and cached.get("model") == model:
                    results[idx] = cached["words"]
                    continue
            except Exception:
                pass
        todo.append((idx, sp, cache_p))

    if todo:
        py_code = """
import json, sys, wave, struct, math, tempfile, subprocess
from pathlib import Path
import mlx_whisper

def wav_last_speech(wav_path):
    with wave.open(wav_path, "rb") as wf:
        sr, nch, nf = wf.getframerate(), wf.getnchannels(), wf.getnframes()
        raw = wf.readframes(nf)
    s = struct.unpack(f"<{nf*nch}h", raw)
    hop = int(sr * 0.01) * nch
    last_t = 0.0
    for k in range(0, len(s), hop):
        c = s[k:k+hop]
        if c and (math.sqrt(sum(x*x for x in c)/len(c))/32768.0) >= 0.012:
            last_t = (k / nch) / sr + 0.01
    return last_t

def run_tr(wav_path, model, prompt=None, cond_prev=False):
    kw = dict(path_or_hf_repo=model, language="zh", word_timestamps=True, condition_on_previous_text=cond_prev)
    if prompt:
        kw["initial_prompt"] = prompt
    res = mlx_whisper.transcribe(wav_path, **kw)
    return [{"w": (w.get("word") or "").strip(), "s": float(w["start"]), "e": float(w["end"])}
            for seg in res.get("segments", []) for w in seg.get("words", []) if (w.get("word") or "").strip()]

specs = json.loads(sys.argv[1])
model = sys.argv[2]
all_words = []
for sp in specs:
    wav_p = sp["wav"]
    last_sp = wav_last_speech(wav_p)
    words = run_tr(wav_p, model, prompt=sp["prompt"], cond_prev=False)
    # Guard against Whisper early <|endoftext|> truncation!
    if (not words) or (words[-1]["e"] < last_sp - 0.65):
        words2 = run_tr(wav_p, model, prompt=None, cond_prev=True)
        if words2 and ((not words) or words2[-1]["e"] > words[-1]["e"]):
            words = words2
    # If tail is STILL truncated, slice the uncovered tail and stitch timestamps
    if words and words[-1]["e"] < last_sp - 0.65:
        cut_s = words[-1]["e"] + 0.04
        with tempfile.TemporaryDirectory() as td:
            tail_wav = str(Path(td) / "tail.wav")
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{cut_s:.3f}", "-i", wav_p, tail_wav], check=True)
            tail_w = run_tr(tail_wav, model, prompt=None, cond_prev=True)
            for w in tail_w:
                words.append({"w": w["w"], "s": round(w["s"] + cut_s, 3), "e": round(w["e"] + cut_s, 3)})
    all_words.append(words)
print(json.dumps(all_words, ensure_ascii=False))
"""
        out = subprocess.check_output(
            ["uv", "run", "--python", "3.12", "--with", "mlx-whisper", "python", "-c", py_code,
             json.dumps([sp for _, sp, _ in todo], ensure_ascii=False), model],
            text=True,
        ).strip().splitlines()[-1]
        fresh = json.loads(out)
        for (idx, sp, cache_p), words in zip(todo, fresh):
            results[idx] = words
            cache_p.write_text(json.dumps({"model": model, "prompt": sp["prompt"], "words": words}, ensure_ascii=False), encoding="utf-8")
    return [r or [] for r in results]


def _deglue_word_start(ws: float, we: float, env: list[float], hop_s: float) -> float:
    """Strip Whisper's systematically glued leading breath silence from a word's start timestamp.

    Whisper word_timestamps frequently attaches the entire preceding pause onto the next word's `start`
    (e.g. reporting [58.66..59.16] when 58.66..59.04 is silence and the syllable is at 59.05..59.16).
    Walking backwards from `we` over active speech recovers the exact physical syllable onset.
    """
    if not env or we <= ws + 0.16:
        return ws
    i_s = max(0, int(ws / hop_s))
    i_e = min(len(env) - 1, int(we / hop_s))
    # Find the rightmost silence run (>= 40ms of <0.012 RMS) strictly before the final speech burst
    # First walk back from i_e to find the active tail of this word
    active_end = next((k for k in range(i_e, i_s - 1, -1) if env[k] >= 0.015), i_e)
    # Now scan backward from active_end looking for >= 4 consecutive quiet bins (<0.012)
    k = active_end
    while k >= i_s:
        if env[k] < 0.012:
            q_end = k
            while k >= i_s and env[k] < 0.012:
                k -= 1
            q_len = q_end - k
            if q_len >= 4:  # >= 40ms real breath pause glued onto word start!
                true_start_i = min(active_end, q_end + 1)
                return round(true_start_i * hop_s, 3)
        else:
            k -= 1
    # Also strip pure leading silence right at i_s
    first_act = next((m for m in range(i_s, active_end + 1) if env[m] >= 0.015), i_s)
    return round(first_act * hop_s, 3)


def split_clause_cues(cues: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Auto-split any cue containing an internal clause pause (，：；？！。) into atomic single-breath cues.

    Eliminates the #1 perceptual 'subtitle faster than voice' issue where a 2-clause subtitle shows
    its second half ~1.0s before the narrator finishes the comma pause and speaks it.
    Preserves `orig_idx` on each sub-cue and keeps `sfx`/`trig` on the first sub-cue only.
    """
    out: list[dict[str, Any]] = []
    for pos, c in enumerate(cues):
        tts = c["tts"]
        sub = c["sub"]
        orig_idx = c.get("orig_idx", pos)
        # Split tts on clause punctuation (，：；？！。) AND also on '、' when both sides are >= 3 spoken chars
        parts = re.split(r"(?<=[，：；？！。])", tts)
        expanded: list[str] = []
        for p in parts:
            if "、" in p:
                sub_p = re.split(r"(?<=、)", p)
                # Only split on '、' when every piece has >= 3 spoken chars (splits '导四张表、复制粘贴两小时', keeps '一、二或三' & '规格、规则')
                if len(sub_p) > 1 and all(len(sync_guard.normalize_cn_numbers(x)) >= 3 for x in sub_p if x.strip()):
                    expanded.extend(sub_p)
                    continue
            expanded.append(p)
        parts = [p for p in expanded if p.strip()]
        # Merge trailing tiny fragments (<2 spoken chars) back, or skip split if only 1 real clause
        merged: list[str] = []
        for p in parts:
            norm_p = sync_guard.normalize_cn_numbers(p)
            if not norm_p:
                if merged:
                    merged[-1] += p
                continue
            merged.append(p)
        if len(merged) <= 1 or c.get("hide_sub"):
            out.append({**c, "orig_idx": orig_idx})
            continue

        # Map each tts clause cleanly onto its exact verbatim slice of `sub`!
        sub_slices: list[str] = []
        sub_rem = sub.strip()
        ok = True
        for pi, t_part in enumerate(merged):
            if pi == len(merged) - 1:
                sub_slices.append(sub_rem.strip())
                break
            target_norm = sync_guard.normalize_cn_numbers(t_part)
            # Find shortest prefix of sub_rem whose normalized form equals target_norm
            found_k = -1
            for k in range(1, len(sub_rem) + 1):
                if sync_guard.normalize_cn_numbers(sub_rem[:k]) == target_norm:
                    # Prefer stopping right before whitespace if next char is space
                    if k < len(sub_rem) and sub_rem[k].isspace():
                        found_k = k
                        break
                    found_k = k
                    break
            if found_k <= 0 or not sub_rem[found_k:].strip():
                ok = False
                break
            sub_slices.append(sub_rem[:found_k].strip())
            sub_rem = sub_rem[found_k:].strip()

        if not ok or any(not s for s in sub_slices):
            out.append({**c, "orig_idx": orig_idx})
            continue

        hl = c.get("hl", "")
        for pi, (tp, sp) in enumerate(zip(merged, sub_slices)):
            sub_c = {**c, "tts": tp, "sub": sp, "orig_idx": orig_idx}
            if pi > 0:
                # Avoid firing SFX or animations twice on split sub-cues
                if "sfx" in sub_c:
                    sub_c["sfx"] = ""
                if "trig" in sub_c:
                    sub_c["trig"] = ""
            if "hl" in sub_c:
                sub_c["hl"] = hl if (hl and hl in sp) else ""
            out.append(sub_c)
    return out


def align_cues_in_beat(
    cues: Sequence[dict[str, Any]],
    asr_words: Sequence[dict[str, Any]],
    beat_wav: Path,
    first_speech: float,
    last_speech: float,
) -> list[dict[str, Any]]:
    """Align pre-declared semantic cues to a natural beat WAV via De-Glued Pinyin DP + Physical RMS Onset.

    NEVER alters subtitle text or cuts mid-phrase. Strips Whisper's glued leading pauses before DP
    and locks every cue's [s, e] onto the exact physical speech onset/offset (zero early subtitles!).
    """
    env, hop_s = _wav_rms_envelope(beat_wav, hop_ms=10)

    # 1. Expand ground-truth cue tokens and track cue index per unit
    gt_units: list[dict[str, Any]] = []
    cue_spans: list[tuple[int, int]] = []
    for ci, c in enumerate(cues):
        start_u = len(gt_units)
        toks = _tokenize_phonetic(c["tts"])
        for t in toks:
            gt_units.append({**t, "cue_idx": ci})
        cue_spans.append((start_u, len(gt_units)))

    n_gt = len(gt_units)
    if n_gt == 0:
        return []

    # 2. Expand ASR words into phonetic units AFTER stripping glued leading silence from each word!
    asr_units: list[dict[str, Any]] = []
    for w in asr_words:
        toks = _tokenize_phonetic(w["w"])
        if not toks:
            continue
        raw_ws, we = float(w["s"]), float(w["e"])
        ws = _deglue_word_start(raw_ws, we, env, hop_s)
        dur = max(0.0, we - ws)
        valid = (dur >= 0.035 * len(toks)) and (dur <= 0.48 * len(toks)) and (ws >= max(0.0, first_speech - 0.10))
        tot_w = sum(t["weight"] for t in toks)
        cur = ws
        for t in toks:
            step = (dur * (t["weight"] / tot_w)) if valid else 0.0
            asr_units.append({
                "py": t["py"],
                "s": cur if valid else None,
                "e": (cur + step) if valid else None,
            })
            cur += step

    # 3. Needleman-Wunsch Monotonic Pinyin DP alignment (gt_units x asr_units)
    n_asr = len(asr_units)
    gt_times: list[tuple[float | None, float | None]] = [(None, None)] * n_gt
    if n_asr > 0:
        gap = -0.55
        dp = [[0.0] * (n_asr + 1) for _ in range(n_gt + 1)]
        bt = [[0] * (n_asr + 1) for _ in range(n_gt + 1)]  # 1=diag, 2=up(skip gt), 3=left(skip asr)
        for i in range(1, n_gt + 1):
            dp[i][0] = i * gap
            bt[i][0] = 2
        for j in range(1, n_asr + 1):
            dp[0][j] = j * gap
            bt[0][j] = 3
        for i in range(1, n_gt + 1):
            py_i = gt_units[i - 1]["py"]
            row_prev = dp[i - 1]
            row_cur = dp[i]
            bt_cur = bt[i]
            for j in range(1, n_asr + 1):
                s_diag = row_prev[j - 1] + _phonetic_sim(py_i, asr_units[j - 1]["py"])
                s_up = row_prev[j] + gap
                s_left = row_cur[j - 1] + gap
                if s_diag >= s_up and s_diag >= s_left:
                    row_cur[j] = s_diag
                    bt_cur[j] = 1
                elif s_up >= s_left:
                    row_cur[j] = s_up
                    bt_cur[j] = 2
                else:
                    row_cur[j] = s_left
                    bt_cur[j] = 3
        i, j = n_gt, n_asr
        while i > 0 or j > 0:
            move = bt[i][j]
            if move == 1:
                if _phonetic_sim(gt_units[i - 1]["py"], asr_units[j - 1]["py"]) >= 0.45:
                    if asr_units[j - 1]["s"] is not None:
                        gt_times[i - 1] = (asr_units[j - 1]["s"], asr_units[j - 1]["e"])
                i -= 1
                j -= 1
            elif move == 2:
                i -= 1
            else:
                j -= 1

    # 4. Monotonic syllable-weighted interpolation for any unanchored units
    anchored = [idx for idx, (s, e) in enumerate(gt_times) if s is not None and e is not None]
    # Remove any non-monotonic or physically impossible anchor glitches
    # (e.g., when Whisper skips a 3-6 char phrase and glues its audio onto the next char,
    # leaving <60ms/char of actual active speech for the skipped phrase).
    def _active_speech_s(t0: float, t1: float) -> float:
        if not env or t1 <= t0:
            return 0.0
        i0 = max(0, int(t0 / hop_s))
        i1 = min(len(env) - 1, int(t1 / hop_s))
        return sum(1 for k in range(i0, i1 + 1) if env[k] >= 0.015) * hop_s

    clean_anchors: list[int] = []
    last_idx = -1
    last_t = first_speech - 0.05
    for idx in anchored:
        s, e = gt_times[idx]
        assert s is not None and e is not None
        gap_chars = (idx - last_idx - 1) if last_idx >= 0 else idx
        prev_t = last_t if last_idx >= 0 else first_speech
        impossible_skip = (
            gap_chars >= 3
            and _active_speech_s(max(0.0, prev_t), s) < 0.055 * gap_chars
        )
        if (not impossible_skip) and s >= last_t - 0.02 and e >= s and e <= last_speech + 0.10:
            clean_anchors.append(idx)
            last_idx = idx
            last_t = e
        else:
            gt_times[idx] = (None, None)

    def _fill_range(lo: int, hi: int, t0: float, t1: float):
        if hi <= lo:
            return
        span_t = max(0.02 * (hi - lo), t1 - t0)
        tot_w = sum(gt_units[k]["weight"] for k in range(lo, hi))
        cur = t0
        for k in range(lo, hi):
            dt = span_t * (gt_units[k]["weight"] / tot_w)
            gt_times[k] = (cur, cur + dt)
            cur += dt

    if not clean_anchors:
        _fill_range(0, n_gt, first_speech, last_speech)
    else:
        first_a = clean_anchors[0]
        if first_a > 0:
            _fill_range(0, first_a, first_speech, max(first_speech + 0.05, gt_times[first_a][0] or first_speech))
        for a, b in zip(clean_anchors, clean_anchors[1:]):
            if b > a + 1:
                _fill_range(a + 1, b, gt_times[a][1] or first_speech, max((gt_times[a][1] or first_speech) + 0.04, gt_times[b][0] or last_speech))
        last_a = clean_anchors[-1]
        if last_a < n_gt - 1:
            t_start = gt_times[last_a][1] or first_speech
            _fill_range(last_a + 1, n_gt, t_start, max(t_start + 0.05, last_speech))

    # 5. Assemble cue boundaries: lock EVERY cue's [s, e] to exact physical speech onset/offset!
    # Never collapse two cues separated by a breath pause onto one midpoint (which caused early subtitles!).
    raw_bounds: list[tuple[float, float]] = []
    for ci, (u0, u1) in enumerate(cue_spans):
        cs = gt_times[u0][0] if u0 < u1 else first_speech
        ce = gt_times[u1 - 1][1] if u0 < u1 else last_speech
        raw_bounds.append((cs or first_speech, ce or last_speech))

    # Find monotonic separator points centered in the deepest quiet valley between prev_end and next_start
    splits: list[float] = [max(0.0, first_speech)]
    for ci in range(len(cues) - 1):
        prev_e = raw_bounds[ci][1]
        next_s = raw_bounds[ci + 1][0]
        # Search for quietest valley across [min(prev_e, next_s)-0.08, max(prev_e, next_s)+0.08]
        v_lo = max(0, int(max(0.0, min(prev_e, next_s) - 0.08) / hop_s))
        v_hi = min(len(env) - 1, int((max(prev_e, next_s) + 0.08) / hop_s))
        if v_hi >= v_lo and env:
            # Prefer the CENTER of the longest quiet run (<0.012) inside [v_lo, v_hi]
            best_run_len, best_run_mid = 0, int(round(0.5 * (prev_e + next_s) / hop_s))
            k = v_lo
            while k <= v_hi:
                if env[k] < 0.012:
                    r0 = k
                    while k <= v_hi and env[k] < 0.012:
                        k += 1
                    rlen = k - r0
                    if rlen > best_run_len:
                        best_run_len = rlen
                        best_run_mid = (r0 + k - 1) // 2
                else:
                    k += 1
            if best_run_len >= 2:
                snapped = round(best_run_mid * hop_s, 3)
            else:
                snapped = _snap_to_valley(0.5 * (prev_e + next_s), env, hop_s, window_s=0.10)
        else:
            snapped = round(0.5 * (prev_e + next_s), 3)
        snapped = max(splits[-1] + 0.18, min(last_speech - 0.18 * (len(cues) - 1 - ci), snapped))
        splits.append(snapped)
    splits.append(last_speech + 0.03)

    # Lock each cue's start strictly to the first sustained active speech frame (>=0.015) AFTER splits[ci]
    # (zero early lead -> subtitle NEVER flashes during breath silence before the narrator speaks!)
    speech_thresh = 0.015
    aligned: list[dict[str, Any]] = []
    for ci, c in enumerate(cues):
        lo_t, hi_t = splits[ci], splits[ci + 1]
        lo_i = max(0, int(lo_t / hop_s))
        hi_i = min(len(env) - 1, int(hi_t / hop_s))
        first_act = next(
            (k for k in range(lo_i, hi_i + 1)
             if env[k] >= speech_thresh and (k == hi_i or env[k + 1] >= 0.012)),
            lo_i,
        )
        last_act = next((k for k in range(hi_i, lo_i - 1, -1) if env[k] >= speech_thresh), hi_i)
        s_rel = round(max(lo_t, first_act * hop_s), 3)
        e_rel = round(min(hi_t - (0.01 if ci < len(cues) - 1 else 0.0), (last_act + 1) * hop_s + 0.025), 3)
        if e_rel <= s_rel + 0.14:
            s_rel = round(lo_t, 3)
            e_rel = round(max(s_rel + 0.15, hi_t - (0.01 if ci < len(cues) - 1 else 0.0)), 3)
        u0, u1 = cue_spans[ci]
        words = [
            {"w": gt_units[k]["char"], "s": round(gt_times[k][0] or s_rel, 3), "e": round(gt_times[k][1] or e_rel, 3)}
            for k in range(u0, u1)
        ]
        aligned.append({**c, "s": s_rel, "e": e_rel, "words": words})
    return aligned


def build_aligned_narration(
    beats: Sequence[dict[str, Any]],
    work_dir: Path,
    out_voice_wav: Path,
    *,
    speaker: str = DEFAULT_SPEAKER,
    speech_rate: int = 11,
    context_text: str = "像平时跟朋友聊干货一样，语流连贯自然，有重音起伏，句尾自然落下，不要机械停顿。",
    whisper_model: str = DEFAULT_WHISPER_MODEL,
) -> dict[str, Any]:
    """Full end-to-end natural paragraph-beat TTS + forced alignment pipeline.

    Each beat dict:
      {
        "beat_id": "b01",
        "pause_after": 0.22,
        "cues": [
          {"tts": "这周又出了三个新框架，", "sub": "这周又出了三个新框架", "sc": "gn_01", "shot": "wide", "sfx": "thud"},
          ...
        ]
      }
    """
    # 1. Auto-split any 2-clause comma cues into atomic single-breath cues, then verify 100% verbatim!
    norm_beats: list[dict[str, Any]] = []
    running_orig = 0
    for b in beats:
        tagged = [{**c, "orig_idx": c.get("orig_idx", running_orig + k)} for k, c in enumerate(b["cues"])]
        running_orig += len(b["cues"])
        norm_beats.append({**b, "cues": split_clause_cues(tagged)})
    beats = norm_beats

    all_pairs = [(c["tts"], c["sub"]) for b in beats for c in b["cues"]]
    sync_guard.assert_verbatim_cues(all_pairs, max_sub_width=17)

    beat_dir = work_dir / "beats"
    beat_dir.mkdir(parents=True, exist_ok=True)
    cfg = load_volc_config()

    def _synth_beat(bi: int):
        b = beats[bi]
        bid = b.get("beat_id") or f"b{bi:02d}"
        beat_tts = "".join(c["tts"] for c in b["cues"])
        # Ensure natural sentence ending punctuation
        if beat_tts and beat_tts[-1] not in "。？！.?!":
            beat_tts += "。"
        pad = float(b.get("pause_after", 0.20))
        raw_mp3 = beat_dir / f"{bid}.raw.mp3"
        wav_path = beat_dir / f"{bid}.wav"
        if not raw_mp3.is_file() or raw_mp3.stat().st_size < 1000:
            raw_mp3.write_bytes(synth_doubao_v3(beat_tts, cfg, speaker=speaker, speech_rate=speech_rate, context_text=context_text))
        nf, sr, first_sp, last_sp = trim_and_level_beat(raw_mp3, wav_path, pad)
        return bi, bid, beat_tts, wav_path, nf, sr, first_sp, last_sp

    synth_results: dict[int, tuple] = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        for fut in as_completed([ex.submit(_synth_beat, i) for i in range(len(beats))]):
            r = fut.result()
            synth_results[r[0]] = r

    # 2. Run offline mlx_whisper once across all natural beats
    whisper_specs = [
        {"wav": str(synth_results[i][3]), "prompt": synth_results[i][2]}
        for i in range(len(beats))
    ]
    all_asr_words = _whisper_beat_words(whisper_specs, model=whisper_model)

    # 3. Exact integer PCM frame concat + monotonic DP alignment per beat
    clist = work_dir / "beats_concat.txt"
    clist.write_text("\n".join(f"file '{synth_results[i][3].as_posix()}'" for i in range(len(beats))) + "\n", encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(clist), "-ar", "44100", "-ac", "2", str(out_voice_wav)],
        check=True,
    )

    frame_cursor = 0
    sr_ref = 44100
    out_beats: list[dict[str, Any]] = []
    out_cues: list[dict[str, Any]] = []
    out_words: list[dict[str, Any]] = []
    cue_idx = 0

    for bi in range(len(beats)):
        _, bid, beat_tts, wav_path, nf, sr, first_sp, last_sp = synth_results[bi]
        sr_ref = sr
        offset_s = frame_cursor / sr
        beat_dur = nf / sr
        rel_cues = align_cues_in_beat(beats[bi]["cues"], all_asr_words[bi], wav_path, first_sp, last_sp)
        beat_cue_ids = []
        for rc in rel_cues:
            abs_s = round(offset_s + rc["s"], 3)
            abs_e = round(min(offset_s + beat_dur - 0.01, offset_s + rc["e"]), 3)
            abs_words = [
                {"w": w["w"], "s": round(offset_s + w["s"], 3), "e": round(offset_s + w["e"], 3), "cue_idx": cue_idx}
                for w in rc["words"]
            ]
            out_words.extend(abs_words)
            entry = {k: v for k, v in rc.items() if k != "words"}
            entry.update({"idx": cue_idx, "beat_id": bid, "s": abs_s, "e": abs_e, "words": abs_words})
            out_cues.append(entry)
            beat_cue_ids.append(cue_idx)
            cue_idx += 1
        out_beats.append({
            "beat_id": bid, "start": round(offset_s, 3), "end": round(offset_s + beat_dur, 3),
            "tts": beat_tts, "cue_ids": beat_cue_ids,
        })
        frame_cursor += nf

    # Add slot_start / slot_end for seamless shot stitching
    total_dur = round(frame_cursor / sr_ref, 3)
    for i, c in enumerate(out_cues):
        c["slot_start"] = 0.0 if i == 0 else out_cues[i - 1]["slot_end"]
        c["slot_end"] = total_dur if i == len(out_cues) - 1 else round(0.5 * (c["e"] + out_cues[i + 1]["s"]), 3)

    timeline = {"duration": total_dur, "fps": 30, "beats": out_beats, "cues": out_cues, "lines": out_cues}
    sync_guard.assert_timeline_invariants(timeline)
    sync_guard.assert_all_cues_waveform_onset(timeline, out_voice_wav)
    return timeline


def mix_zero_latency_lufs(
    voice_wav: Path,
    bgm_wav: Path,
    out_wav: Path,
    *,
    bgm_volume: float = 0.24,
    target_lufs: float = -16.0,
) -> float:
    """Mix voice + BGM and normalize to target_lufs using ebur128 linear gain + alimiter (0ms lag)."""
    dur = sync_guard.ffprobe_dur(voice_wav)
    with tempfile.TemporaryDirectory(prefix="jc_mix_") as td:
        pre_mix = Path(td) / "pre_mix.wav"
        af_mix = (
            f"[0:a]volume=1.0[v0];"
            f"[1:a]atrim=0:{dur:.3f},afade=t=in:st=0:d=0.5,afade=t=out:st={max(0.0, dur - 1.2):.3f}:d=1.1,volume={bgm_volume:.3f}[v1];"
            f"[v0][v1]amix=inputs=2:duration=first:normalize=0[out]"
        )
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-i", str(voice_wav), "-i", str(bgm_wav), "-filter_complex", af_mix, "-map", "[out]",
             "-ar", "44100", "-ac", "2", str(pre_mix)],
            check=True,
        )
        eb = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(pre_mix), "-af", "ebur128", "-f", "null", "-"],
                            capture_output=True, text=True).stderr
        m_i = re.findall(r"I:\s*(-?\d+\.\d+)\s*LUFS", eb)
        cur_lufs = float(m_i[-1]) if m_i else -18.0
        gain_db = max(-6.0, min(8.0, target_lufs - cur_lufs))
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(pre_mix),
             "-af", f"volume={gain_db:.2f}dB,alimiter=limit=0.90:attack=2:release=45",
             "-ar", "44100", "-ac", "2", str(out_wav)],
            check=True,
        )
        return round(gain_db, 2)


def write_srt(cues: Sequence[dict[str, Any]], out_srt: Path) -> None:
    def _ts(sec: float) -> str:
        ms = int(round(max(0.0, sec) * 1000))
        return f"{ms // 3600000:02d}:{(ms % 3600000) // 60000:02d}:{(ms % 60000) // 1000:02d},{ms % 1000:03d}"

    rows = [f"{i + 1}\n{_ts(c['s'])} --> {_ts(c['e'])}\n{c['sub']}\n" for i, c in enumerate(cues)]
    out_srt.write_text("\n".join(rows), encoding="utf-8")
