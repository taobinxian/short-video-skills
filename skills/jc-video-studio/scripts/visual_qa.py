#!/usr/bin/env python3
"""Minimum-Viable 2-Sheet Visual QA & Shot-Cadence Guard (<=25s, 0 main-context image bloat).

Provides:
  1. Pre-render timeline/overlay cadence validation:
     - Enforces healthy shot cadence (no unintended >max_hold frozen static screen)
     - Blocks ahead-of-audio overlay spoilers (overlay start < target cue start)
  2. Sheet 1 (Pre-Render Asset + 175px Cover Sheet):
     Stitches generated scene images + an exact 175px mobile thumbnail preview of the cover into 1 JPEG
     so a read-only vision subagent catches garbled AI text / face cropping / cover blur BEFORE rendering.
  3. Sheet 2 (Post-Render 6-Risk-Frame Strip):
     Extracts 6 highest-risk timestamps from the final MP4 into 1 compact 3x2 JPEG for 15s subagent review.
"""
from __future__ import annotations

import json
import math
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, ImageDraw


def validate_shot_cadence(shots: Sequence[dict[str, Any]], *, max_hold_s: float = 6.5) -> list[str]:
    """Return warnings for any static shot held longer than max_hold_s (keeps pacing dynamic)."""
    warns: list[str] = []
    for i, sh in enumerate(shots):
        dur = float(sh["end"]) - float(sh["start"])
        if dur > max_hold_s:
            warns.append(f"shot#{i:02d} ({sh.get('sc')}/{sh.get('shot')}) held {dur:.2f}s > {max_hold_s}s")
    return warns


def assert_no_overlay_spoiler(overlays: Sequence[dict[str, Any]], cues: Sequence[dict[str, Any]]) -> None:
    """Fail build if any text overlay starts before its spoken cue OR contradicts the cue's spoken words."""
    import re
    import sync_guard

    errs: list[str] = []
    for ov in overlays:
        cue_idx = int(ov["cue_idx"])
        ov_s = float(ov["s"])
        cue = cues[cue_idx]
        cue_s = float(cue["s"])
        if ov_s < cue_s - 0.08:
            errs.append(f"overlay '{ov.get('id')}' starts at {ov_s:.3f}s before spoken cue#{cue_idx} ({cue_s:.3f}s)")
        ov_text = str(ov.get("text") or "").strip()
        if ov_text:
            norm_ov = sync_guard.normalize_cn_numbers(ov_text)
            norm_tts = sync_guard.normalize_cn_numbers(str(cue.get("tts") or cue.get("sub") or ""))
            # Remove pure punctuation/spaces; verify >=80% of overlay characters actually appear in spoken cue
            ov_chars = [ch for ch in norm_ov if not re.match(r"[\s\W_]", ch)]
            if ov_chars and norm_tts:
                hits = sum(1 for ch in ov_chars if ch in norm_tts)
                cov = hits / len(ov_chars)
                if cov < 0.80:
                    errs.append(
                        f"overlay '{ov.get('id')}' text mismatch ({cov*100:.0f}% < 80%): "
                        f"overlay='{ov_text}' vs spoken='{cue.get('tts')}'"
                    )
    if errs:
        raise RuntimeError("VISUAL_SPOILER_FAIL:\n" + "\n".join(errs))


def make_asset_cover_sheet(
    asset_paths: Sequence[Path],
    out_jpg: Path,
    *,
    cover_path: Path | None = None,
    cols: int = 4,
    cell_w: int = 440,
    cell_h: int = 248,
) -> Path:
    """Sheet 1 (Pre-Render): all scene assets + exact 175px mobile thumbnail cover preview."""
    items = [(p.name, p) for p in asset_paths if p.is_file()]
    if cover_path and cover_path.is_file():
        items.append(("COVER_FULL", cover_path))
        items.append(("COVER_175PX_THUMB", cover_path))
    rows = max(1, math.ceil(len(items) / cols))
    pad = 12
    sheet = Image.new("RGB", (cols * cell_w + (cols + 1) * pad, rows * (cell_h + 26) + (rows + 1) * pad), (18, 20, 26))
    draw = ImageDraw.Draw(sheet)
    for idx, (label, path) in enumerate(items):
        r, c = divmod(idx, cols)
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + 26 + pad)
        draw.rectangle([x0, y0, x0 + cell_w, y0 + 24], fill=(38, 46, 58))
        draw.text((x0 + 8, y0 + 6), label[:40], fill=(245, 245, 245))
        im = Image.open(path).convert("RGB")
        if label == "COVER_175PX_THUMB":
            # Render exact 175px-wide mobile double-column thumbnail on dark backdrop
            tw = 175
            th = int(round(tw * im.height / im.width))
            thumb = im.resize((tw, th), Image.LANCZOS)
            box = Image.new("RGB", (cell_w, cell_h), (28, 30, 36))
            box.paste(thumb, ((cell_w - tw) // 2, max(0, (cell_h - th) // 2)))
            sheet.paste(box, (x0, y0 + 24))
        else:
            im.thumbnail((cell_w, cell_h), Image.LANCZOS)
            box = Image.new("RGB", (cell_w, cell_h), (12, 14, 18))
            box.paste(im, ((cell_w - im.width) // 2, (cell_h - im.height) // 2))
            sheet.paste(box, (x0, y0 + 24))
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_jpg, format="JPEG", quality=86)
    return out_jpg


def make_risk_frame_strip(
    mp4_path: Path,
    timeline_json: Path,
    out_jpg: Path,
    *,
    extra_timestamps: Sequence[tuple[float, str]] = (),
) -> Path:
    """Sheet 2 (Post-Render): 3x2 JPEG of the 6 highest-risk timestamps in the rendered MP4."""
    tl = json.loads(timeline_json.read_text(encoding="utf-8"))
    cues = tl.get("cues") or tl["lines"]
    dur = float(tl["duration"])

    if extra_timestamps:
        picks = list(extra_timestamps)[:6]
    else:
        # 6 highest-risk anchors: opening slam, 1st scene switch, ~25%, ~55%, end-2.2s CTA, end-0.4s
        first_switch = next((c["s"] + 0.35 for c in cues if c.get("sc") != cues[0].get("sc")), min(15.0, dur * 0.12))
        picks = [
            (min(0.65, dur * 0.05), "01_open_0.65s"),
            (min(dur - 1.0, first_switch), f"02_cut1_{first_switch:.1f}s"),
            (dur * 0.25, f"03_q1_{dur * 0.25:.1f}s"),
            (dur * 0.55, f"04_mid_{dur * 0.55:.1f}s"),
            (max(0.5, dur - 2.2), f"05_cta_{max(0.5, dur - 2.2):.1f}s"),
            (max(0.5, dur - 0.45), f"06_end_{max(0.5, dur - 0.45):.1f}s"),
        ]

    cw, ch, pad = 640, 360, 12
    sheet = Image.new("RGB", (3 * cw + 4 * pad, 2 * (ch + 28) + 3 * pad), (16, 18, 24))
    draw = ImageDraw.Draw(sheet)
    with tempfile.TemporaryDirectory(prefix="jc_vqa_") as td:
        for i, (ts, lbl) in enumerate(picks[:6]):
            ts_clamped = max(0.05, min(dur - 0.1, float(ts)))
            tmp = Path(td) / f"f_{i}.png"
            subprocess.run(
                ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{ts_clamped:.3f}",
                 "-i", str(mp4_path), "-frames:v", "1", str(tmp)],
                check=True,
            )
            im = Image.open(tmp).convert("RGB")
            im.thumbnail((cw, ch), Image.LANCZOS)
            box = Image.new("RGB", (cw, ch), (10, 12, 16))
            box.paste(im, ((cw - im.width) // 2, (ch - im.height) // 2))
            r, c = divmod(i, 3)
            x0 = pad + c * (cw + pad)
            y0 = pad + r * (ch + 28 + pad)
            draw.rectangle([x0, y0, x0 + cw, y0 + 26], fill=(38, 46, 58))
            draw.text((x0 + 8, y0 + 6), lbl, fill=(255, 255, 255))
            sheet.paste(box, (x0, y0 + 26))
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_jpg, format="JPEG", quality=88)
    return out_jpg
