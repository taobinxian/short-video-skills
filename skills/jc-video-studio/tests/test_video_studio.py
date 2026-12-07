import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_short_video as studio
import digital_human_provider as human
import tts_providers as tts

SAMPLE = ROOT / "examples" / "sample_family_ep01.json"


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.project = json.loads(SAMPLE.read_text(encoding="utf-8"))

    def test_sample_covers_every_layout(self):
        project = studio.validate_project(self.project, SAMPLE.parent)
        self.assertEqual({scene["layout"] for scene in project["scenes"]}, studio.LAYOUTS)
        self.assertEqual(project["theme"], "family")

    def test_rejects_path_traversal_duplicate_id_and_wrong_content(self):
        for key, value in [("id", "../escape"), ("id", self.project["scenes"][1]["id"]),
                           ("layout", "steps"), ("text", "")]:
            modified = copy.deepcopy(self.project)
            modified["scenes"][0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                studio.validate_project(modified, SAMPLE.parent)

    def test_relative_clip_and_audio_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            for name in ("clip.mp4", "voice.wav"):
                (base / name).touch()
            self.project["scenes"][0].update(
                clipPath="clip.mp4", audioPath="voice.wav", tts={"provider": "custom_audio"}
            )
            scene = studio.validate_project(self.project, base)["scenes"][0]
            self.assertEqual(scene["audioPath"], str(base / "voice.wav"))
            self.assertEqual(scene["clipPath"], str(base / "clip.mp4"))


class SubtitleAndTimelineTests(unittest.TestCase):
    def test_subtitles_keep_all_content_and_prefer_punctuation(self):
        phrase = "先拍错题，再核对。家庭错题本上的每条记录都会保留，重做之后记得标回来。"
        cues = studio.split_subtitles(phrase)
        lines = [line for cue in cues for line in cue]
        self.assertEqual("".join(lines), phrase)
        self.assertTrue(all(1 <= len(line) <= 14 for line in lines))
        self.assertTrue(all(1 <= len(cue) <= 2 for cue in cues))
        self.assertTrue(lines[0].endswith("。"))
        self.assertTrue(all(line[0] not in "，。！？" for line in lines))

    def test_subtitles_keep_clause_boundaries_without_midword_orphans(self):
        compare_text = "以前是翻相册找题，再把题干抄下来。现在错题拍完发群里，过两天想重做，直接让它把存下来的题排成卷。"
        compare_cues = studio.split_subtitles(compare_text)
        compare_lines = [line for cue in compare_cues for line in cue]
        self.assertEqual("".join(compare_lines), compare_text)
        self.assertIn("直接让它把存下来的题排成卷。", compare_lines)

        steps_text = "先拍清楚，再说是谁的错题。它把题存下来，图和数字我再扫一眼。要练的时候，按孩子分开打印。"
        steps_cues = studio.split_subtitles(steps_text)
        steps_lines = [line for cue in steps_cues for line in cue]
        self.assertEqual("".join(steps_lines), steps_text)
        self.assertIn("图和数字我再扫一眼。", steps_lines)
        self.assertIn("要练的时候，按孩子分开打印。", steps_lines)

    def test_continuous_long_line_and_combining_character(self):
        self.assertEqual(studio.split_subtitles("甲" * 29), [["甲" * 14, "甲" * 14], ["甲"]])
        self.assertEqual(studio.split_subtitles("a\u0301" * 14), [["a\u0301" * 14]])

    def test_timeline_quantizes_boundaries_and_preserves_speech(self):
        scenes = [{"id": "one", "text": "甲" * 29}, {"id": "two", "text": "乙"}]
        timeline = studio.make_timeline(scenes, [44101, 22050], fps=20, gap=0.2, tail=0.4)
        one, two = timeline["scenes"]
        self.assertEqual(one["endFrame"], 25)
        self.assertEqual(one["end"], two["start"])
        self.assertEqual(two["endFrame"], 43)
        self.assertAlmostEqual(timeline["totalDuration"], 2.15)
        self.assertAlmostEqual(one["speechEnd"], one["subtitles"][-1]["end"])
        self.assertAlmostEqual(one["subtitles"][0]["end"], one["subtitles"][1]["start"])
        self.assertEqual(timeline["totalSamples"], 94815)


class ProviderTests(unittest.TestCase):
    def test_edge_rate_default_and_custom_path(self):
        self.assertEqual(tts.validate_settings({})["voice"], "zh-CN-YunxiNeural")
        self.assertEqual(tts.validate_settings({"rate": "+5%"})["rate"], "+5%")
        with self.assertRaisesRegex(ValueError, "rate"):
            tts.validate_settings({"rate": "fast"})
        with self.assertRaisesRegex(ValueError, "audioPath"):
            tts.validate_settings({"provider": "custom_audio"})
        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / "narration.wav"
            audio.touch()
            self.assertEqual(tts.synthesize_raw({"provider": "custom_audio", "audioPath": str(audio)},
                                               "一句话", Path(directory)), audio)

    def test_cloud_tts_missing_keys_and_request_shapes(self):
        with self.assertRaisesRegex(ValueError, "VOLC_TTS_APPID"):
            tts.synthesize_raw({"provider": "volcengine"}, "一句话", Path("."), env={})
        with self.assertRaisesRegex(ValueError, "MINIMAX_API_KEY"):
            tts.synthesize_raw({"provider": "minimax"}, "一句话", Path("."), env={})
        with tempfile.TemporaryDirectory() as directory, patch.object(tts, "post_json") as post:
            post.return_value = {"data": "YWJj"}
            env = dict.fromkeys(tts.CLOUD_KEYS["volcengine"], "mock")
            self.assertEqual(tts.synthesize_raw({"provider": "volcengine", "rate": "+5%"},
                                               "一句话", Path(directory), env=env).read_bytes(), b"abc")
            self.assertEqual(post.call_args.args[2]["audio"]["speed_ratio"], 1.05)
            post.return_value = {"data": {"audio": "646566"}}
            env = dict.fromkeys(tts.CLOUD_KEYS["minimax"], "mock")
            self.assertEqual(tts.synthesize_raw({"provider": "minimax"}, "一句话",
                                               Path(directory), env=env).read_bytes(), b"def")
            self.assertEqual(post.call_args.args[2]["voice_setting"]["voice_id"], "mock")

    def test_digital_human_returns_actionable_setup_status(self):
        for provider, keys in human.PROVIDER_KEYS.items():
            request = human.ClipRequest(provider, "intro", 2.0)
            with self.subTest(provider=provider):
                result = human.generate_clip(request, env={})
                self.assertEqual(result.status, "missing_config")
                self.assertIn(keys[0], result.message)
                self.assertEqual(human.generate_clip(request, env=dict.fromkeys(keys, "mock")).status,
                                 "adapter_required")
        with self.assertRaisesRegex(ValueError, "clipStart"):
            human.validate_clip({"clipStart": -1}, Path("."))
        self.assertIn("tpad=stop_mode=clone", human.clip_filters(20, 2))

    def test_reuse_cache_verifies_narration_and_audio(self):
        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory)
            settings = tts.validate_settings({})
            with wave.open(str(audio / "intro.wav"), "wb") as wav:
                wav.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
                wav.writeframes(b"\x00\x00" * 4410)
            tag = tts.audio_fingerprint(settings, "甲")
            (audio / "intro.json").write_text(json.dumps({"fingerprint": tag, "audioSha256": tts.file_hash(audio / "intro.wav")}), encoding="utf-8")
            self.assertEqual(tts.reusable_audio(audio, "intro", tag), audio / "intro.wav")
            self.assertIsNone(tts.reusable_audio(audio, "intro", tts.audio_fingerprint(settings, "乙")))
            (audio / "intro.wav").write_bytes(b"invalid")
            self.assertIsNone(tts.reusable_audio(audio, "intro", tag))


class CLITests(unittest.TestCase):
    def test_dry_run_does_not_write_or_call_providers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "should-not-exist"
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "build_short_video.py"),
                 "--project-json", str(SAMPLE), "--out-mp4", str(root / "out.mp4"),
                 "--work-dir", str(root / "work"), "--qa-dir", str(root / "qa"),
                 "--cover-dir", str(root / "covers"), "--dry-run"],
                capture_output=True, text=True, check=True,
                env={"PATH": "/nonexistent"},
            )
            plan = json.loads(result.stdout)
            self.assertEqual(plan["status"], "dry-run")
            self.assertEqual(plan["resolution"], [1080, 1920])
            self.assertEqual(len(plan["qaFrames"]), 6)
            self.assertFalse(root.exists())


if __name__ == "__main__":
    unittest.main()

