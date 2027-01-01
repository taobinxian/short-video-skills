import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import smart_edit as smart


def speech(text, start=0):
    return {"start": start, "end": start + 1, "type": "speech", "cut": False,
            "reason": "", "text": text, "card": None}


class SmartEditTests(unittest.TestCase):
    def test_duplicate_takes_keep_last_across_silence(self):
        segments = [
            speech("先打开项目面板，再点设置。"),
            {"type": "silence", "cut": True, "text": ""},
            speech("先打开项目面板再点设置", 2),
            speech("先打开项目面板再点配置！", 3),
            speech("最后检查页面显示的状态。", 4),
        ]

        smart.mark_ng_takes(segments)

        self.assertEqual([segment["cut"] for segment in segments], [True, True, True, False, False])
        self.assertEqual(segments[0]["reason"], "下一句重拍了这段话")

    def test_correction_marker_discards_bad_take_and_standalone_marker(self):
        for cue in ("重来", "说错了", "重说一遍", "刚才那句"):
            with self.subTest(cue=cue):
                segments = [speech("打开首页。"), speech(cue + "。", 1), speech("检查系统设置。", 2)]
                smart.mark_ng_takes(segments)
                self.assertEqual([segment["cut"] for segment in segments], [True, True, False])

    def test_correction_at_end_only_discards_its_own_failed_take(self):
        segments = [speech("先看右侧面板。"), speech("打开首页，呃，说错了。", 1),
                    speech("检查系统设置。", 2)]

        smart.mark_ng_takes(segments)

        self.assertEqual([segment["cut"] for segment in segments], [False, True, False])

    def test_card_suggestions_cover_steps_and_comparisons_with_a_cap(self):
        segments = [speech(text, i) for i, text in enumerate([
            "先打开工具。", "第一步，打开项目。", "以前要手工逐条核对，现在可以集中查看。",
            "第二步，保存并核对结果。", "第三步，关闭页面。", "第四步，刷新缓存。"
        ])]
        segments[-1]["cut"] = True

        smart.suggest_focus_cards(segments)

        self.assertEqual([bool(segment["card"]) for segment in segments], [False, True, True, True, False, False])
        for segment in segments[1:4]:
            self.assertEqual(segment["card"]["type"], "callout")
            self.assertLessEqual(len(segment["card"]["text"]), 18)

    def test_word_timestamps_split_sentences_inside_speech_and_skip_detected_silence(self):
        segments = smart.build_segments(4, [(1.5, 2.5)], 0.45, 0.08, [
            (0.2, 0.5, "打开"), (0.5, 0.6, "设置。"), (0.8, 1.2, "检查状态。"),
            (1.8, 2.1, "静音中的误识别。"), (2.7, 3.0, "再保存。"),
        ])

        self.assertEqual([segment["text"] for segment in segments],
                         ["打开设置。", "检查状态。", "", "再保存。"])
        self.assertEqual(segments[0]["end"], segments[1]["start"])
        self.assertEqual((segments[2]["start"], segments[2]["end"], segments[2]["cut"]), (1.58, 2.42, True))
        self.assertEqual(segments[-1]["end"], 4)

    def test_subtitle_filter_detection_prefers_ass_and_accepts_subtitles(self):
        for listing, expected in ((" ... ass V->V\n ... subtitles V->V", "ass"),
                                  (" ... subtitles V->V\n ... amovie |->N", "subtitles"),
                                  (" ... amovie |->N", None)):
            with self.subTest(expected=expected), patch.object(smart.editor, "run_media", return_value=listing):
                self.assertEqual(smart.editor.detect_subtitle_filter(), expected)

    def test_filter_complex_file_option_falls_back_only_on_legacy_ffmpeg(self):
        legacy_help = "-filter_complex_script filename  read complex filtergraph from file"
        for version, listing, expected in (
            ("9.1", "-filter_complex <graph_description>", "-/filter_complex"),
            ("8.0", legacy_help, "-/filter_complex"),
            ("7.1", legacy_help, "-/filter_complex"),
            ("6.1", legacy_help, "-filter_complex_script"),
            ("6.1", "-filter_complex graph_description", "-/filter_complex"),
        ):
            with self.subTest(version=version, listing=listing), patch.object(
                smart.editor, "run_media", side_effect=[f"ffmpeg version {version}", listing]
            ):
                self.assertEqual(smart.editor.detect_filter_complex_file_option(), expected)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe required")
class FFmpegIntegrationTests(unittest.TestCase):
    def test_analyze_review_and_render_real_clip(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            source = work / "input clip.mp4"
            out = work / "final edit"
            audio = ("aevalsrc='if(between(t,0.2,0.75)+between(t,1.4,1.95)+between(t,2.6,3.15),"
                     "0.2*sin(2*PI*440*t),0)':s=48000:d=3.9")
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=30:duration=3.9",
                "-f", "lavfi", "-i", audio, "-c:v", "libx264", "-c:a", "aac", str(source),
            ], check=True, capture_output=True, text=True, timeout=30)
            original_hash = hashlib.sha256(source.read_bytes()).digest()

            def cli(*args):
                result = subprocess.run([str(SCRIPTS / "smart_edit.py"), *map(str, args)], cwd=work,
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)

            summary = cli("analyze", "--input", source.name, "--out", "review")
            segments_path = work / summary["segments"]
            review = json.loads(segments_path.read_text(encoding="utf-8"))
            self.assertEqual(review["silence_sec"], 0.45)
            self.assertEqual([segment["type"] for segment in review["segments"]],
                             ["speech", "silence", "speech", "silence", "speech", "silence"])
            first, second, third = [segment for segment in review["segments"] if not segment["cut"]]
            self.assertTrue(all(not segment["text"] for segment in review["segments"]))
            first.update(text="第一步，打开项目，", card={"type": "callout", "text": "打开项目"})
            second.update(cut=True, reason="手动去重", text="删掉这句。",
                          card={"type": "callout", "text": "删去卡片"})
            third["text"] = "执行完成了吗？"
            segments_path.write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")

            summary = cli("render", "--input", source.name, "--segments", segments_path, "--out", out.name,
                          "--title", "项目检查", "--aspect", "9:16", "--zoom", "--loudnorm", "--export-article")
            for key, name in (("video", "edited.mp4"), ("edl", "edl.json"),
                              ("subtitles", "subtitles.ass"), ("article", "article.md")):
                self.assertEqual((work / summary[key]).resolve(), (out / name).resolve())
                self.assertGreater((out / name).stat().st_size, 0)
            self.assertEqual(summary["subtitles_burned"], smart.editor.detect_subtitle_filter() is not None)
            edl = json.loads((out / "edl.json").read_text(encoding="utf-8"))
            self.assertEqual(len(edl["keep_segments"]), 2)
            self.assertEqual(edl["subtitles"][1]["start"], edl["keep_segments"][0]["edited_end"])
            self.assertEqual(edl["overlays"], [{
                "type": "callout", "text": "打开项目", "start": 0, "end": edl["keep_segments"][0]["edited_end"]
            }])
            ass = (out / "subtitles.ass").read_text(encoding="utf-8")
            self.assertIn("PlayResX: 1080\nPlayResY: 1920", ass)
            self.assertGreaterEqual(int(next(line for line in ass.splitlines()
                                             if line.startswith("Style: Subtitle,")).split(",")[-2]), 461)
            subtitle_lines = [line.split(",", 9)[-1] for line in ass.splitlines() if ",Subtitle,," in line]
            self.assertEqual(subtitle_lines, ["第一步，打开项目", "执行完成了吗？"])
            self.assertIn(",Callout,,", ass)
            self.assertNotIn("删去卡片", ass)
            article = (out / "article.md").read_text(encoding="utf-8")
            self.assertIn("# 项目检查", article)
            self.assertIn("打开项目", article)
            self.assertIn("执行完成了吗", article)
            self.assertNotIn("删掉这句", article)
            duration, has_audio = smart.editor.probe_media(out / "edited.mp4")
            self.assertAlmostEqual(duration, edl["edited_duration"], delta=0.1)
            self.assertTrue(has_audio)
            self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), original_hash)


if __name__ == "__main__":
    unittest.main()
