from contextlib import redirect_stdout
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import longform_studio as longform
import talking_head_editor as talking


def project(style="lecture_ppt"):
    return {
        "title": "接口实录",
        "style": style,
        "scenes": [
            {"id": "request", "title": "输入 <API>", "text": "调用接\n口。🚀再核对响应。", "duration": 31,
             "bullets": ["读取请求", "核对响应"],
             "nodes": [{"id": "api", "label": "API"}, {"id": "db", "label": "数据库"}],
             "edges": [{"from": "api", "to": "db"}], "steps": ["api", "db"], "callout": "记录耗时"},
            {"id": "review", "title": "回放", "text": "回放请求，核对状态码。", "duration": 32,
             "nodes": [{"id": "trace", "label": "Trace"}], "edges": []},
        ],
    }


class LongformTests(unittest.TestCase):
    def test_landscape_diagram_balances_rows_for_routed_edges(self):
        with tempfile.TemporaryDirectory() as directory:
            for count, expected in ((5, [5]), (6, [3, 3]), (7, [4, 3]), (8, [4, 4]), (12, [6, 6])):
                with self.subTest(count=count):
                    config = project("arch_diagram")
                    config["scenes"][0].update(
                        nodes=[{"id": f"n{i}"} for i in range(count)],
                        edges=[{"from": "n0", "to": f"n{count - 1}"}], steps=["n0"],
                    )
                    plan = longform.build_plan(config, "16:9", "silent")
                    markup = longform.write_slides(plan, Path(directory))[0].read_text(encoding="utf-8")
                    rows = markup.split('class="diagram-row"')[1:]
                    self.assertEqual([row.count('data-node="') for row in rows], expected)
                    self.assertIn('<svg class="diagram-edges" aria-hidden="true">'
                                  f'<polyline class="edge" data-from="n0" data-to="n{count - 1}"/>', markup)
                    for marker in ("arrow", "arrow-active"):
                        self.assertIn(f'<marker id="{marker}"', markup)
                        self.assertIn(f'marker-end: url(#{marker})', markup)

    def test_display_subtitles_trim_screen_end_and_balance_short_tail(self):
        for mark in "，、；。.,;":
            with self.subTest(mark=mark):
                config = project()
                # A long uninterrupted clause normally wraps to 14 characters plus a two-character tail.
                phrase = "接口完成数据校验记录响应结果状态"
                config["scenes"][0]["subtitle"] = phrase + mark
                scene = longform.build_plan(config, "9:16", "silent")["scenes"][0]
                lines = scene["states"][0]["lines"]
                self.assertEqual(lines, [phrase[:8], phrase[8:]])
                authored_mark = {",": "，", ";": "；"}.get(mark, mark)
                self.assertEqual(scene["subtitles"][0]["lines"], [phrase[:14], phrase[14:] + authored_mark])

        config = project()
        config["scenes"][0]["subtitle"] = "要发请求吗？再核对一次！"
        scene = longform.build_plan(config, "9:16", "silent")["scenes"][0]
        self.assertEqual(scene["states"][0]["lines"], ["要发请求吗？", "再核对一次！"])

    def test_dry_run_uses_offline_cleaned_scenes_and_exports_article(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "project.json", root / "out"
            source.write_text(json.dumps(project()), encoding="utf-8")
            stdout = io.StringIO()
            with redirect_stdout(stdout), patch.object(longform.tts, "synthesize_raw",
                                                        side_effect=AssertionError("unexpected TTS")):
                self.assertEqual(longform.main(["--project", str(source), "--out", str(output), "--tts",
                                                "edge", "--dry-run", "--export-article"]), 0)
            plan = json.loads((output / "plan.json").read_text())
            self.assertEqual(json.loads(stdout.getvalue()), plan)
            self.assertEqual((plan["width"], plan["height"], plan["duration"]), (1080, 1920, 63))
            first, second = plan["scenes"]
            self.assertEqual(first["narration"], "调用接口。再核对响应。")
            self.assertEqual(first["end"], second["start"])
            self.assertEqual(first["subtitles"][0]["lines"], ["调用接口。", "再核对响应。"])
            self.assertIn("## 输入 <API>", (output / "article.md").read_text())
            self.assertFalse(list(output.rglob("*.mp4")))

    def test_standalone_html_covers_both_styles_and_aspects(self):
        with tempfile.TemporaryDirectory() as directory:
            for style in ("lecture_ppt", "arch_diagram"):
                for aspect, width, height in (("16:9", 1920, 1080), ("9:16", 1080, 1920)):
                    with self.subTest(style=style, aspect=aspect):
                        plan = longform.build_plan(project(style), aspect, "silent")
                        paths = longform.write_slides(plan, Path(directory))
                        self.assertEqual(len(paths), 2)
                        html = paths[0].read_text(encoding="utf-8")
                        for required in (f'width={width}', f'height={height}', "输入 &lt;API&gt;",
                                         "chapter-progress", "subtitle", "window.renderAt"):
                            self.assertIn(required, html)
                        if style == "lecture_ppt":
                            self.assertIn("<li>读取请求</li>", html)
                        else:
                            for required in ('data-node="api"', 'data-from="api"', 'data-to="db"',
                                             "记录耗时", '"active":"db"'):
                                self.assertIn(required, html)

    def test_slide_escapes_untrusted_content_and_embeds_optional_avatar(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "portrait.png").write_bytes(b"portrait bytes")
            config = project()
            config.update(theme="dark-slate", avatarPath="portrait.png")
            config["scenes"][0]["text"] = "原样展示 <script> 内容。"
            html = longform.write_slides(longform.build_plan(config, "16:9", "silent", base=root), root)[0].read_text()
            self.assertIn("dark-slate", html)
            self.assertIn("data:image/png;base64,", html)
            self.assertNotIn("原样展示 <script>", html)

    def test_resume_keys_isolate_changes_to_affected_scenes(self):
        config = project()
        def keys(value=config, aspect="9:16", tts="silent"):
            return [item["cache_key"] for item in longform.build_plan(value, aspect, tts)["scenes"]]

        original = keys()
        self.assertEqual(original, keys(copy.deepcopy(config)))
        changed = copy.deepcopy(config)
        changed["scenes"][1]["text"] = "换一段口播。"
        self.assertEqual(original[0], keys(changed)[0])
        self.assertNotEqual(original[1], keys(changed)[1])
        self.assertNotEqual(original, keys(aspect="16:9"))
        self.assertNotEqual(original, keys(tts="edge"))

    def test_diagram_highlights_follow_scene_time_after_audio_duration_changes(self):
        plan = longform.build_plan(project("arch_diagram"), "9:16", "auto", durations={"request": 12, "review": 7})
        first, second = plan["scenes"]
        self.assertEqual(first["duration"], 12)
        self.assertEqual(first["states"][0]["active"], "api")
        self.assertEqual(next(state["start"] for state in first["states"] if state["active"] == "db"), 6)
        self.assertEqual(second["start"], 12)
        self.assertEqual(second["subtitles"][-1]["end"], 19)

    def test_rejects_dangling_edges_and_unsafe_or_duplicate_ids(self):
        config = project("arch_diagram")
        for changes in ({"edges": [{"from": "api", "to": "missing"}]}, {"id": "../outside"}, {"id": "review"}):
            modified = copy.deepcopy(config)
            modified["scenes"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                longform.build_plan(modified, "9:16", "silent")


class TalkingHeadTests(unittest.TestCase):
    def test_parse_initial_and_trailing_silence_and_ignore_unpaired_end(self):
        log = """frame=10 time=00:00:01.00
[silencedetect @ a] silence_end: 0.3
[silencedetect @ a] silence_start: -0.02
[silencedetect @ a] silence_end: 1.2 | silence_duration: 1.2
[silencedetect @ a] silence_start: 4.4e0
[silencedetect @ a] silence_end: 5.5
[silencedetect @ a] silence_start: 9.5
"""
        self.assertEqual(talking.parse_silencedetect(log, 10), [(0, 1.2), (4.4, 5.5), (9.5, 10)])

    def test_keep_ranges_pad_speech_and_merge_overlapping_bad_take_cuts(self):
        keep = talking.compute_keep_segments(10, [(0, 1), (2, 2.2), (3, 4), (9, 10)],
                                             cut_ranges=[(6, 7), (4.5, 6.2)])
        self.assertEqual(keep, [
            {"start": 0.9, "end": 3.12, "edited_start": 0, "edited_end": 2.22},
            {"start": 3.9, "end": 4.5, "edited_start": 2.22, "edited_end": 2.82},
            {"start": 7, "end": 9.12, "edited_start": 2.82, "edited_end": 4.94},
        ])

    def test_keep_ranges_merge_silence_before_minimum_and_handle_full_cut(self):
        self.assertEqual(talking.compute_keep_segments(3, [(1, 1.3), (1.3, 1.6)], pad_pre=0, pad_post=0),
                         [{"start": 0, "end": 1, "edited_start": 0, "edited_end": 1},
                          {"start": 1.6, "end": 3, "edited_start": 1, "edited_end": 2.4}])
        self.assertEqual(talking.compute_keep_segments(3, [(0, 3)]), [])
        self.assertEqual(talking.compute_keep_segments(3, [], cut_ranges=[(-1, 5)]), [])

    def test_overlay_intersections_preserve_broll_playhead_and_drop_cut_only_items(self):
        keep = talking.compute_keep_segments(10, [], cut_ranges=[(3, 5)])
        overlays = [
            {"type": "broll", "start": 2, "end": 7, "path": "cutaway.mp4", "source_start": 1},
            {"type": "callout", "start": 3, "end": 5, "text": "Removed"},
            {"type": "diagram", "start": 8, "end": 12, "path": "diagram.png"},
        ]
        mapped = talking.map_overlays_to_edited_timeline(overlays, keep)
        self.assertEqual([(span["start"], span["end"], span["type"]) for span in mapped],
                         [(2, 3, "broll"), (3, 5, "broll"), (6, 8, "diagram")])
        self.assertEqual([span["source_start"] for span in mapped[:2]], [1, 4])
        self.assertEqual(overlays[0]["start"], 2)

    def test_ass_wraps_subtitles_and_reserves_platform_safe_area(self):
        segments = [{"start": 0.1, "end": 2.2, "text": "甲" * 29 + "。"}]
        for aspect, width, height, margin in (("9:16", 1080, 1920, 320), ("16:9", 1920, 1080, 120)):
            with self.subTest(aspect=aspect):
                ass = talking.generate_ass_subtitles(segments, aspect)
                self.assertIn(f"PlayResX: {width}\nPlayResY: {height}", ass)
                self.assertTrue(any(line.startswith("Style: Subtitle,") and line.endswith(f",{margin},1")
                                    for line in ass.splitlines()))
                lines = [line.split(",", 9)[-1].split(r"\N") for line in ass.splitlines()
                         if line.startswith("Dialogue:")]
                self.assertEqual("".join(text for cue in lines for text in cue), segments[0]["text"])
                self.assertTrue(all(len(cue) <= 2 and all(len(text) <= 14 for text in cue) for cue in lines))
                self.assertIn("0:00:00.10", ass)
                self.assertIn("0:00:02.20", ass)

    def test_ass_treats_user_text_as_literal_and_keeps_rounded_cues_adjacent(self):
        ass = talking.generate_ass_subtitles([
            {"start": 0, "end": 1.235, "text": r"{\b1}"},
            {"start": 1.235, "end": 2, "text": "继续。"},
        ])
        self.assertNotIn(r"{\b1}", ass)
        lines = [line.split(",") for line in ass.splitlines() if line.startswith("Dialogue:")]
        self.assertEqual(lines[0][2], lines[1][1])

    def test_dry_run_writes_edl_and_mapped_subtitles_without_media(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            config = out / "config.json"
            config.write_text(json.dumps({"cut_ranges": [[3, 5]], "subtitles": [{"start": 5, "end": 7,
                                                                                 "text": "保留。"}]}))
            with redirect_stdout(io.StringIO()), patch.object(talking, "probe_media",
                                                              side_effect=AssertionError("unexpected probe")):
                self.assertEqual(talking.main(["--out", str(out), "--dry-run", "--duration", "8",
                                               "--silences-json", "[[1,2]]", "--config", str(config)]), 0)
            edl = json.loads((out / "edl.json").read_text())
            self.assertAlmostEqual(edl["edited_duration"], 5.22)
            self.assertEqual(edl["subtitles"][0]["start"], 2.22)
            self.assertIn("0:00:02.22", (out / "subtitles.ass").read_text())
            self.assertFalse(list(out.glob("*.mp4")))


if __name__ == "__main__":
    unittest.main()
