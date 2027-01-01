#!/usr/bin/env python3
"""Tier 1 Acceptance Tests: Skill Hygiene, Byte/Line/Bullet Budget, SSOT Isolation & Negative Triggers."""
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

SKILLS_ROOT = Path(os.environ.get("SKILLS_ROOT", Path(__file__).resolve().parents[2]))
PUBLIC_MEDIA_SKILLS = [
    "jc-video-studio",
    "short-video-script-director",
    "focus-explainer-video",
    "talking-head-smart-edit",
    "ai-dialogue-director",
]
GENERIC_LEAK_RE = re.compile(
    r"/Users/[A-Za-z0-9._-]+|sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|192\.168\.\d+\.\d+|100\.\d+\.\d+\.\d+"
)


def active_media_skills() -> list[str]:
    skills = list(PUBLIC_MEDIA_SKILLS)
    extra = os.environ.get("EXTRA_MEDIA_SKILLS", "")
    for item in extra.split(","):
        name = item.strip()
        if name and name not in skills:
            skills.append(name)
    return skills


class SkillHygieneTests(unittest.TestCase):
    def test_size_line_and_bullet_budgets(self):
        for name in active_media_skills():
            p = SKILLS_ROOT / name / "SKILL.md"
            self.assertTrue(p.is_file(), f"Missing {p}")
            raw = p.read_bytes()
            txt = raw.decode("utf-8")
            lines = txt.splitlines()
            self.assertLessEqual(len(raw), 6200, f"{name}/SKILL.md exceeds 6.2KB ({len(raw)} bytes)")
            self.assertLessEqual(len(lines), 120, f"{name}/SKILL.md exceeds 120 lines ({len(lines)} lines)")
            for li, ln in enumerate(lines, 1):
                if ln.lstrip().startswith(("-", "*")) or re.match(r"^\s*\d+\.", ln):
                    self.assertLessEqual(len(ln), 320, f"{name}/SKILL.md L{li} bullet too long ({len(ln)} chars)")

    def test_explicit_negative_routing_triggers(self):
        for name in active_media_skills():
            txt = (SKILLS_ROOT / name / "SKILL.md").read_text(encoding="utf-8")
            fm = txt.split("---", 2)[1]
            self.assertIn("Use when", fm, f"{name} missing positive 'Use when' trigger")
            self.assertIn("Do NOT use for", fm, f"{name} missing negative 'Do NOT use for' boundary")

    def test_ssot_no_video_tool_leakage_in_eval_prompt_loop(self):
        p = SKILLS_ROOT / "eval-prompt-loop/SKILL.md"
        if not p.is_file():
            self.skipTest("eval-prompt-loop not present in SKILLS_ROOT")
        txt = p.read_text(encoding="utf-8")
        banned = r"avatar_iv|avatar_v|HyperFrames|ProRes|backdrop-filter|CoreML|75[–-]100s|story_contrast|product_direct|iPhone HDR"
        hits = re.findall(banned, txt, re.I)
        self.assertEqual(hits, [], f"eval-prompt-loop still leaks video-tool details: {hits}")

    def test_public_skills_no_private_identity_leaks(self):
        targets = list(PUBLIC_MEDIA_SKILLS)
        if (SKILLS_ROOT / "video-transcribe/SKILL.md").is_file():
            targets.append("video-transcribe")
        extra_pat = os.environ.get("PRIVATE_LEAK_PATTERNS", "").strip()
        extra_re = re.compile(extra_pat, re.I) if extra_pat else None
        for name in targets:
            txt = (SKILLS_ROOT / name / "SKILL.md").read_text(encoding="utf-8")
            hits = GENERIC_LEAK_RE.findall(txt)
            self.assertEqual(hits, [], f"Public skill {name} leaks generic sensitive data: {hits}")
            if extra_re is not None:
                extra_hits = extra_re.findall(txt)
                self.assertEqual(extra_hits, [], f"Public skill {name} matches PRIVATE_LEAK_PATTERNS")

    def test_deprecated_skill_removed(self):
        self.assertFalse((SKILLS_ROOT / "ai-video-growth-pipeline").exists())


if __name__ == "__main__":
    unittest.main()
