#!/usr/bin/env python3
"""Tier 2 Acceptance Tests: Algorithmic CN Normalizer, Voice Alignment DP, Sync Guard & Visual QA."""
from __future__ import annotations

import json
import math
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import sync_guard
import visual_qa
import voice_align


def _write_tone_wav(path: Path, segments: list[tuple[float, float, float]], sr: int = 44100):
    """Write a synthetic PCM WAV with silence/tone bursts [(start_s, end_s, amp), ...]."""
    total_s = max(e for _, e, _ in segments) + 0.1
    n = int(total_s * sr)
    buf = [0.0] * n
    for s, e, amp in segments:
        for i in range(int(s * sr), min(n, int(e * sr))):
            buf[i] = amp * math.sin(2 * math.pi * 440.0 * i / sr)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        raw = bytearray()
        for v in buf:
            iv = max(-32767, min(32767, int(v * 32767)))
            raw.extend(struct.pack("<hh", iv, iv))
        wf.writeframes(bytes(raw))


class VoiceAndSyncGuardTests(unittest.TestCase):
    def test_algorithmic_cn_numeral_normalizer(self):
        # General algorithmic normalization with ZERO episode word map!
        cases = [
            ("二零二七年的分水岭", "2027 年的分水岭"),
            ("入行零到两年", "入行 0–2 年"),
            ("工作三到八年", "工作 3–8 年"),
            ("中间十分钟写五航规格", "中间 10 分钟写 5 行规格"),
            ("二十五航核心规则", "25 行核心规则"),
            ("误差零点零零五秒", "误差 0.005 秒"),
            ("聊十五分钟", "聊 15 分钟"),
            ("一百二十人参与", "120 人参与"),
        ]
        for tts, sub in cases:
            self.assertEqual(
                sync_guard.normalize_cn_numbers(tts),
                sync_guard.normalize_cn_numbers(sub),
                f"Failed canonical match: {tts} vs {sub}",
            )

    def test_verbatim_gate_blocks_paraphrase_and_truncation(self):
        sync_guard.assert_verbatim_cues([
            ("中间十分钟写五航规格，", "中间 10 分钟写 5 行规格"),
            ("这是二零二七年的关键转型。", "这是 2027 年的关键转型"),
        ])
        with self.assertRaises(RuntimeError):
            sync_guard.assert_verbatim_cues([("第一底座动工前写清微型规格", "底座一 动工前写清 Spec")])
        with self.assertRaises(RuntimeError):
            sync_guard.assert_verbatim_cues([("普通脚本能解决八成绝不硬塞大模型增加幻觉", "脚本能干八成 绝不硬塞大模型")])

    def test_timeline_invariants_catch_overlap_and_dead_air(self):
        with self.assertRaises(RuntimeError):
            sync_guard.assert_timeline_invariants({
                "duration": 5.0,
                "cues": [{"s": 0.0, "e": 2.2, "sub": "A"}, {"s": 2.0, "e": 4.0, "sub": "B"}],
            })
        with self.assertRaises(RuntimeError):
            sync_guard.assert_timeline_invariants({
                "duration": 5.0,
                "cues": [{"s": 0.0, "e": 1.0, "sub": "A"}, {"s": 3.0, "e": 4.0, "sub": "B"}],
            })

    def test_monotonic_pinyin_dp_alignment_and_glued_silence_stripping(self):
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "beat.wav"
            # Two spoken bursts separated by a 400ms breath pause (1.40s .. 1.80s)
            _write_tone_wav(wav, [(0.10, 1.40, 0.35), (1.80, 2.95, 0.35)])
            cues = [
                {"tts": "中间十分钟，", "sub": "中间 10 分钟"},
                {"tts": "写五航规格。", "sub": "写 5 行规格"},
            ]
            # Simulate Whisper gluing the entire 400ms breath pause onto the start of '寫' [1.40..2.20]!
            asr_words = [
                {"w": "中間", "s": 0.12, "e": 0.60},
                {"w": "10分鐘", "s": 0.62, "e": 1.38},
                {"w": "寫", "s": 1.40, "e": 1.98},
                {"w": "五行", "s": 1.98, "e": 2.35},
                {"w": "規格", "s": 2.35, "e": 2.90},
            ]
            out = voice_align.align_cues_in_beat(cues, asr_words, wav, 0.10, 2.95)
            self.assertEqual(len(out), 2)
            # Cue 1 must end near 1.40s and Cue 2 must NOT start during the 1.40..1.80s silence!
            self.assertLessEqual(out[0]["e"], 1.50)
            self.assertGreaterEqual(out[1]["s"], 1.76)
            self.assertLessEqual(out[1]["s"], 1.84)
            # Physical 100%-cue waveform onset audit must PASS on aligned cues and FAIL on early cue!
            sync_guard.assert_all_cues_waveform_onset({"cues": out}, wav)
            with self.assertRaises(RuntimeError):
                sync_guard.assert_all_cues_waveform_onset({"cues": [{"idx": 1, "s": 1.45, "e": 2.90, "sub": "提前出字"}]}, wav)

    def test_split_clause_cues_eliminates_two_clause_early_display(self):
        cues = [
            {"tts": "中间十分钟，写五航规格和红线；", "sub": "中间 10 分钟 写 5 行规格和红线", "sfx": "ding", "trig": "t2", "hl": "中间 10 分钟"},
            {"tts": "评论区直接扣一、二或三，", "sub": "评论区直接扣 1 2 3", "sfx": "ding", "trig": "cta", "hl": "扣 1 2 3"},
        ]
        out = voice_align.split_clause_cues(cues)
        self.assertEqual([c["sub"] for c in out], ["中间 10 分钟", "写 5 行规格和红线", "评论区直接扣 1 2 3"])
        self.assertEqual(out[0]["sfx"], "ding")
        self.assertEqual(out[1]["sfx"], "")
        self.assertEqual(out[1]["trig"], "")

    def test_visual_qa_spoiler_and_cadence_guards(self):
        cues = [
            {"s": 0.0, "e": 1.8, "tts": "写代码比去年快三倍，"},
            {"s": 1.85, "e": 3.5, "tts": "结果年底绩效拿个 C。"},
        ]
        visual_qa.assert_no_overlay_spoiler([
            {"id": "line1", "cue_idx": 0, "s": 0.0, "text": "写代码快三倍"},
            {"id": "line2", "cue_idx": 1, "s": 1.85, "text": "年底绩效拿 C？"},
        ], cues)
        with self.assertRaises(RuntimeError):
            visual_qa.assert_no_overlay_spoiler([{"id": "line2_early", "cue_idx": 1, "s": 0.05}], cues)
        # Mismatched overlay text ("写接口" vs spoken "写代码") must be blocked!
        with self.assertRaises(RuntimeError):
            visual_qa.assert_no_overlay_spoiler([{"id": "wrong_word", "cue_idx": 0, "s": 0.0, "text": "写接口快三倍"}], cues)
        warns = visual_qa.validate_shot_cadence([{"sc": "s1", "shot": "wide", "start": 0.0, "end": 9.0}], max_hold_s=6.5)
        self.assertEqual(len(warns), 1)


if __name__ == "__main__":
    unittest.main()
