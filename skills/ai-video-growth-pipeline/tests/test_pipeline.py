import contextlib
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from pipeline import cli, local_studio, report_renderer, strategy_engine, video_backends
from pipeline.models import HOOKS, TEMPLATES, TIMELINES, VISUAL_ROLES, Beat, ModularVideoPrompt, ProductBrief, StrategyReport
from pipeline.rubric_gate import evaluate
from pipeline.publish_pack import build_publish_meta, validate_publish_meta

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/xueba_mistake_book.json"
STORY_EXAMPLE = ROOT / "examples/xueba_story_contrast.json"


def test_brief():
    return ProductBrief("试用产品", "厨房调味", "到手价 19 元", ["老抽给卤味上色"], "家庭掌勺人")


class PipelineTest(unittest.TestCase):
    def test_video_mode_ask_stops_before_reading_input_or_writing_output(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()) as stdout, \
             patch.object(cli, "build_strategy") as strategy, patch.object(cli, "run_backend") as backend:
            out = Path(directory) / "unwritten"
            status = cli.main(["run", "--brief", str(out / "missing.json"), "--out-dir", str(out),
                               "--video-mode", "ask", "--backend", "local_jc_studio", "--export-pdf"])
            self.assertEqual(status, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["status"], "needs_mode_confirmation")
            self.assertEqual(set(payload["available_video_modes"]), {"story_contrast", "product_direct"})
            self.assertIn("--video-mode story_contrast", payload["next_step"])
            self.assertFalse(out.exists())
            strategy.assert_not_called()
            backend.assert_not_called()

    def test_story_cli_resolves_mode_and_delivers_the_offline_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "story"
            args = ["run", "--brief", str(STORY_EXAMPLE), "--out-dir", str(out)]
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli.main([*args, "--dry-run"]), 0)
            preview = json.loads(stdout.getvalue())
            self.assertEqual(preview["video_mode"], "story_contrast")
            self.assertFalse(out.exists())
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli.main([*args, "--dry-run", "--video-mode", "product_direct"]), 0)
            self.assertEqual(json.loads(stdout.getvalue())["video_mode"], "product_direct")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(args), 0)
            summary = json.loads((out / "run_summary.json").read_text())
            self.assertEqual(summary["video_mode"], "story_contrast")
            self.assertEqual(summary["available_video_modes"], preview["available_video_modes"])
            self.assertEqual(len(json.loads((out / "strategy_report.json").read_text())), 6)
            manifest = json.loads((out / "prompts/manifest.json").read_text())
            self.assertEqual([(clip["start"], clip["end"]) for clip in manifest["scripts"][0]["clips"]],
                             [(0, 15), (15, 30), (30, 45), (45, 60), (60, 75), (75, 80)])
            self.assertIn("脱敏聊天或操作记录", {asset["role"] for asset in manifest["reference_images"]})
            publish = (out / "publish_meta.md").read_text()
            for platform in ("小红书", "视频号", "抖音"):
                self.assertIn(f"## {platform}", publish)

    def test_story_example_and_generic_brief_pass_the_eight_beat_gate(self):
        story = ProductBrief.from_json(STORY_EXAMPLE.read_text()).resolve_images(STORY_EXAMPLE.parent)
        generic = replace(test_brief(), video_mode="story_contrast")
        for brief in (story, generic):
            with self.subTest(product=brief.product_name):
                draft, _, _ = strategy_engine.build_strategy(brief)
                report, score = evaluate(brief, draft)
                self.assertTrue(score.passed, score.to_dict())
                self.assertEqual((score.round1_score, score.round2_score), (100, 100))
                self.assertEqual([script.duration_seconds for script in report.scripts], [80, 15, 15])
                script = report.scripts[0]
                self.assertTrue(script.uses_story_contrast_timeline)
                self.assertEqual(script.timeline, TIMELINES[80])
                self.assertEqual(tuple(beat.visual_role for beat in script.beats), VISUAL_ROLES[5:])
                self.assertNotRegex(script.to_json(), r"最|第一|彻底|100\s*[%％]")
                for beat in script.beats:
                    text = re.sub(r"\s+", "", beat.dialogue)
                    clauses = re.findall(r"[^，。？！；、：]+[，。？！；、：]?", text)
                    self.assertTrue(all(len(clause) <= 15 for clause in clauses), clauses)
                    lines = [line for event in local_studio.subtitle_events(beat.dialogue, beat.start, beat.end)
                             for line in event.lines]
                    self.assertEqual("".join(lines), text)
                    self.assertTrue(set(lines) <= {"".join(clauses[i:j]) for i in range(len(clauses))
                                                   for j in range(i + 1, len(clauses) + 1)})
        self.assertTrue(Path(story.story_hook_image).is_file())
        self.assertTrue(Path(story.real_chat_image).is_file())
        self.assertEqual(ProductBrief.from_dict({**story.to_dict(), "real_proof_highlight_box": [10, 15, 35, 20]})
                         .real_proof_highlight_box, [10.0, 15.0, 35.0, 20.0])
        with self.assertRaises(ValueError):
            replace(story, video_mode="ask")

    def test_story_rubric_repairs_a_long_inner_subtitle_clause_and_unsourced_speed(self):
        brief = replace(ProductBrief.from_json(EXAMPLE.read_text()), video_mode="story_contrast")
        report = strategy_engine.local_strategy(brief)
        script = report.scripts[0]
        for index, dialogue in ((1, "这一段是为了验证一整句台词过长会让字幕拆开。"),
                                (4, "一秒识别题干，系统自动建档。")):
            with self.subTest(index=index):
                beats = list(script.beats)
                beats[index] = replace(beats[index], dialogue=dialogue)
                prompt = replace(script.prompt, storyboard_and_dialogue=strategy_engine.storyboard_text(beats))
                bad = replace(script, beats=beats, prompt=prompt)
                fixed, score = evaluate(brief, replace(report, scripts=[bad, *report.scripts[1:]]))
                self.assertLess(score.round1_score, 100)
                self.assertEqual(score.round2_score, 100)
                self.assertEqual(fixed.scripts[0], script)

    def test_story_templates_keep_proof_cta_and_phone_inside_safe_areas(self):
        brief = replace(ProductBrief.from_json(STORY_EXAMPLE.read_text()), real_proof_highlight_box=[10, 20, 45, 24],
                        real_proof_closeup_box=[15, 12, 20, 30])
        script = strategy_engine.local_strategy(brief).scripts[0]
        proof = local_studio.story_scene_html(brief, script.beats[1], "proof.jpg", "detail.jpg")
        self.assertIn('src="proof.jpg"', proof)
        self.assertIn('src="detail.jpg"', proof)
        self.assertEqual(proof.count('class="proof-highlight"'), 2)
        self.assertIn("left:10%;top:20%;width:45%;height:24%", proof)
        self.assertIn('data-safe-right="125"', proof)
        self.assertIn('class="proof-image proof-calibrated"', proof)
        self.assertRegex(proof, r"\.proof-calibrated img\{[^}]*width:100%;height:auto;display:block")
        self.assertEqual(local_studio.story_scene_html(brief, script.beats[1], "proof.jpg").count('class="proof-image '), 1)
        chat = local_studio.story_scene_html(brief, script.beats[4], "chat.jpg", long_chat=True, animate=True)
        self.assertIn('data-bezel-bottom="1352"', chat)
        self.assertIn('data-subtitle-gap="78"', chat)
        self.assertIn('class="bot-fade"', chat)
        self.assertRegex(chat, r"\.bot-fade\{[^}]*top:1236px;[^}]*height:92px")
        self.assertIn("object-fit:contain", chat)
        diagnosis = local_studio.story_scene_html(brief, script.beats[5], "chat.jpg", long_chat=True)
        self.assertRegex(diagnosis, r"\.diagnosis-fade\{[^}]*top:820px;[^}]*height:508px")
        self.assertIn('class="diagnosis-card"', diagnosis)
        self.assertIn('class="ts-chip"', local_studio.story_scene_html(brief, script.beats[0], "story.jpg"))
        self.assertIn('class="story-cta"', local_studio.story_scene_html(brief, script.beats[-1], "story.jpg"))
        scroll = local_studio.chat_scroll_filter(740, 1481, 360)
        self.assertIn("crop=740:976:0:", scroll)
        self.assertGreaterEqual(scroll.count("cos("), 2)
        self.assertIn("pad=1080:1920:140:352", scroll)
        self.assertIsNone(local_studio.chat_scroll_filter(740, 1332, 360))

    def test_story_proof_and_comparison_fill_cards_without_uncalibrated_red_boxes(self):
        brief = ProductBrief.from_json(STORY_EXAMPLE.read_text())
        script = strategy_engine.local_strategy(brief).scripts[0]
        self.assertEqual(brief.real_proof_highlight_box, [])
        for index, after, pictures in ((1, "", 1), (6, "after.jpg", 2)):
            with self.subTest(index=index):
                html = local_studio.story_scene_html(brief, script.beats[index], "proof.jpg", after)
                self.assertEqual(html.count('class="proof-image"'), pictures)
                self.assertNotIn('class="proof-highlight"', html)
                self.assertRegex(html, r"\.proof-image img\{[^}]*width:100%;height:100%;object-fit:cover;object-position:50% 42%")

    def test_story_regular_chat_stages_fill_the_card_without_an_extra_phone_frame(self):
        brief = ProductBrief.from_json(STORY_EXAMPLE.read_text())
        script = strategy_engine.local_strategy(brief).scripts[0]
        for index in (4, 5):
            with self.subTest(index=index):
                html = local_studio.story_scene_html(brief, script.beats[index], "chat.jpg")
                self.assertNotRegex(html, r'class="phone-(?:bezel|screen)')
                self.assertIn('src="chat.jpg"', html)
                self.assertRegex(html, r"\.chat-stage\{[^}]*left:84px;[^}]*width:870px;[^}]*top:272px;[^}]*height:1070px")
                self.assertRegex(html, r"\.chat-stage img\{[^}]*object-fit:cover;object-position:50% 50%")
                if index == 5:
                    self.assertIn('class="chat-stage-fade"', html)
                    self.assertIn('class="diagnosis-card"', html)
                    self.assertRegex(html, r"\.chat-stage-diagnosis img\{[^}]*object-position:50% 60%")

    def test_story_payoff_header_shows_the_viewer_benefit(self):
        example = ProductBrief.from_json(STORY_EXAMPLE.read_text())
        generic = replace(test_brief(), video_mode="story_contrast")
        for brief, title in ((example, "省下抄题时间，妈妈安心刷剧"), (generic, "日常省心，轻松收尾")):
            with self.subTest(product=brief.product_name):
                beat = strategy_engine.local_strategy(brief).scripts[0].beats[-1]
                html = local_studio.story_scene_html(brief, beat, "story.jpg")
                self.assertIn(f"<strong>{title}</strong></header>", html)
                self.assertIn('class="story-cta">评论区留', html)
                self.assertNotIn("故事收尾", html)

    def test_story_stills_and_encoder_route_motion_and_40px_subtitles(self):
        brief = ProductBrief.from_json(STORY_EXAMPLE.read_text()).resolve_images(STORY_EXAMPLE.parent)
        script = strategy_engine.local_strategy(brief).scripts[0]
        assets = local_studio._photo_assets(brief)
        page = Mock()
        page.locator.return_value.bounding_box.return_value = {"width": 648, "height": 134}
        stills = [Path(f"shot_{i}.png") for i in range(8)]
        with tempfile.TemporaryDirectory() as directory, patch.object(local_studio, "_media") as media:
            story_motion = local_studio._story_still(page, replace(brief, story_hook_image=""), script.beats[0], assets, stills[0])
            self.assertEqual(story_motion.source, Path(brief.product_images[0]))
            self.assertTrue(page.screenshot.call_args.kwargs["omit_background"])
            media.return_value = '{"streams":[{"width":1080,"height":1440}]}'
            for index in (4, 5):
                self.assertIsNone(local_studio._story_still(page, brief, script.beats[index], assets, stills[index]))
                self.assertFalse(page.screenshot.call_args.kwargs["omit_background"])
                self.assertNotIn('class="phone-bezel', page.set_content.call_args.args[0])
            media.return_value = '{"streams":[{"width":1080,"height":2160}]}'
            chat_motion = local_studio._story_still(page, brief, script.beats[4], assets, stills[4])
            self.assertEqual(chat_motion.chat_size, (1080, 2160))
            self.assertTrue(page.screenshot.call_args.kwargs["omit_background"])
            self.assertIsNone(local_studio._story_still(page, brief, script.beats[5], assets, stills[5]))
            self.assertIn('class="phone-bezel', page.set_content.call_args.args[0])
            timeline = local_studio._audio_for_script(script, "silent", {}, Path(directory))
            subtitle = Path("subtitle.png")
            local_studio._subtitle(page, ("测试字幕", "第二行"), subtitle, story=True)
            self.assertIn("font-size:40px", page.set_content.call_args.args[0])
            local_studio._encode(script, stills, [(timeline.subtitles[0], subtitle)], timeline, "silent", None,
                                 Path("video.mp4"), story=True, motions={0: story_motion, 4: chat_motion})
            args = media.call_args.args
        filters = args[args.index("-filter_complex") + 1]
        self.assertIn("[8:v]scale=2160:3840", filters)
        self.assertIn("zoompan=z='1+0.06*on/299'", filters)
        self.assertIn("[9:v]scale=740:-2,loop=", filters)
        self.assertIn("[bg4][4:v]overlay=0:0", filters)
        self.assertIn("[cut7][10:v]overlay=x='85+(870-overlay_w)/2'", filters)
        self.assertIn("y='1564-overlay_h'", filters)
        self.assertIn("11:a:0", args)
        self.assertEqual(args[args.index("-maxrate") + 1], "1304k")
        self.assertEqual(timeline.duration_seconds, 80)

    @unittest.skipUnless(shutil.which("ffmpeg"), "需要 FFmpeg 验证滚屏像素")
    def test_chat_crop_filter_scrolls_from_top_message_to_bottom_receipt(self):
        frames = 30
        scroll = local_studio.chat_scroll_filter(500, 1000, frames)
        result = subprocess.run([
            "ffmpeg", "-v", "error", "-filter_threads", "1", "-f", "lavfi", "-i",
            "color=c=white:size=500x1000:rate=30,drawbox=x=0:y=500:w=500:h=500:color=black:t=fill,trim=end_frame=1",
            "-vf", f"{scroll},crop=2:2:142:1052,format=gray", "-frames:v", str(frames),
            "-f", "rawvideo", "pipe:1",
        ], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        pixels = result.stdout[::4]
        self.assertEqual(len(pixels), frames)
        self.assertGreater(min(pixels[:5]), 230)
        self.assertLess(max(pixels[-5:]), 25)

    def test_serialization_and_required_structure(self):
        brief = ProductBrief.from_json(EXAMPLE.read_text())
        self.assertEqual(brief, ProductBrief.from_json(brief.to_json()))
        with self.assertRaises(ValueError):
            ProductBrief.from_dict({"product_name": "X", "selling_points": "错用了字符串"})

        report, source, _ = strategy_engine.build_strategy(brief)
        self.assertEqual(source, "local_rules")
        self.assertEqual(report, StrategyReport.from_json(report.to_json()))
        self.assertEqual(list(report.to_dict()), [
            "01_selling_points_5d", "02_audience", "03_scenes", "04_sell_to_buy",
            "05_content_matrix", "06_scripts",
        ])
        self.assertEqual([(s.template, s.duration_seconds) for s in report.scripts],
                         [("痛点型", 30), ("机制促销型", 24), ("场景型", 24)])
        self.assertEqual([beat.timecode for beat in report.scripts[0].beats],
                         ["0-4s", "4-9s", "9-17s", "17-23s", "23-30s"])
        self.assertIn("打印", report.sell_to_buy[2].buy_point)
        points = report.selling_points_5d
        self.assertTrue(points.effect.endswith("。"))
        self.assertEqual(points.differentiation, "周末手机一点，打印空白题卷给孩子重做。")
        for script in report.scripts:
            self.assertIsInstance(script.prompt, ModularVideoPrompt)
            self.assertEqual(len(script.prompt.to_dict()), 7)

    def test_legacy_four_beat_report_loads_with_or_without_visual_roles(self):
        brief = test_brief()
        report = strategy_engine.local_strategy(brief)
        self.assertEqual(len(report.scripts[0].beats), 4)
        self.assertEqual(StrategyReport.from_json(report.to_json()), report)
        data = report.to_dict()
        for script in data["06_scripts"]:
            for beat in script["beats"]:
                del beat["visual_role"]
                beat.pop("value_capsule", None)
        legacy = StrategyReport.from_dict(data)
        self.assertTrue(all(not beat.visual_role for script in legacy.scripts for beat in script.beats))
        self.assertTrue(evaluate(brief, legacy)[1].passed)

    def test_legacy_15_and_30_second_plans_keep_their_original_timecodes(self):
        brief = test_brief()
        report = strategy_engine.local_strategy(brief)
        original = report.scripts[0]
        for windows in (((0, 3), (3, 8), (8, 15)), ((0, 3), (3, 8), (8, 15), (15, 22), (22, 30))):
            with self.subTest(duration=windows[-1][1]):
                beats = [Beat(start, end, "卡住了吗？" if index == 0 else "用这一步接着做。", original.beats[0].visual_action)
                         for index, (start, end) in enumerate(windows)]
                legacy = replace(original, duration_seconds=windows[-1][1], beats=beats)
                legacy.prompt = strategy_engine.make_prompt(legacy, strategy_engine.category_for(brief), brief)
                data = replace(report, scripts=[legacy, *report.scripts[1:]]).to_dict()
                for beat in data["06_scripts"][0]["beats"]:
                    beat.pop("value_capsule", None)
                    del beat["visual_role"]
                restored = StrategyReport.from_dict(data)
                checked, score = evaluate(brief, restored)
                self.assertEqual((score.round1_score, score.round2_score), (100, 100))
                self.assertEqual(checked.scripts[0], legacy)

    def test_other_multistep_workflows_get_a_dedicated_demo_in_the_pain_script(self):
        brief = ProductBrief("交接助手", "办公软件", selling_points=[
            "上传交接记录，补齐当班事项。", "确认后导出交接清单。",
        ])
        report, score = evaluate(brief, strategy_engine.local_strategy(brief))
        self.assertTrue(score.passed)
        self.assertEqual((score.round1_score, score.round2_score), (100, 100))
        pain = report.scripts[0]
        self.assertEqual((pain.duration_seconds, len(pain.beats)), (30, 5))
        self.assertIn("交接助手，直接解决", pain.beats[0].dialogue)
        self.assertIn("三个麻烦", pain.beats[0].dialogue)
        self.assertEqual(pain.beats[2].visual_role, "workflow_demo")
        self.assertRegex(pain.beats[2].dialogue, r"一解决[^；]+上传交接记录；二解决.+补齐当班事项")
        self.assertEqual(pain.beats[3].visual_role, "result_evidence")
        self.assertRegex(pain.beats[3].dialogue, r"三解决.+确认后导出交接清单")
        self.assertIn("解放", pain.beats[4].dialogue)
        for index, expected in ((0, "交接助手"), (2, "① 上传交接记录 · ② 补齐当班事项"),
                                (3, "③ 确认后导出交接清单"), (4, "解放")):
            self.assertIn(expected, local_studio.editorial_layers(brief.product_name, "", pain, index))
        self.assertIn("真正的坑", local_studio.comparison_mg_html(pain))

    def test_matrix_recommends_all_combinations_and_blocks_mismatch(self):
        brief = replace(test_brief(), competitor_references=["竞品开头套重生梗"])
        report, _, _ = strategy_engine.build_strategy(brief)
        matrix = report.content_matrix
        self.assertEqual({(item.template, item.hook) for item in matrix},
                         {(template, hook) for template in TEMPLATES for hook in HOOKS})
        self.assertEqual({item.template for item in matrix if item.priority == "主力跑量"},
                         {"痛点型", "机制促销型"})
        self.assertTrue(any("重生" in warning for warning in report.audience.mismatch_warnings))
        self.assertTrue(all("重生" not in item.opening_line for item in matrix))
        self.assertTrue(any(item.status == "素材待补" for item in matrix if item.hook == "背书承诺"))

    def test_rubric_rewrites_and_rechecks_redlines(self):
        brief = test_brief()
        report, _, _ = strategy_engine.build_strategy(brief)
        script = report.scripts[0]
        prompt = replace(script.prompt, character="高颜值美女", negative_constraints="")
        beat = replace(script.beats[0], dialogue="全网第一，提速 73%！电话 13800138000", visual_action="远景拍人")
        script = replace(script, product_in_center_0_3s=False, beats=[beat, *script.beats[1:]], prompt=prompt)
        repaired, score = evaluate(brief, replace(report, scripts=[script, *report.scripts[1:]]))
        self.assertGreater(score.round2_score, score.round1_score)
        self.assertTrue(score.passed)
        self.assertTrue(repaired.scripts[0].product_in_center_0_3s)
        for text in ("第一", "73%", "13800138000", "高颜值美女"):
            self.assertNotIn(text, repaired.to_json())
        self.assertTrue(any("合规" in log for log in score.repair_log))

    def test_llm_vision_wire_format_and_invalid_reply_uses_local(self):
        brief = test_brief()
        with tempfile.TemporaryDirectory() as directory:
            ref = Path(directory) / "ref.png"
            ref.write_bytes(b"\x89PNG\r\n\x1a\n test")
            brief = replace(brief, reference_character_image=str(ref))
            with patch.dict("os.environ", {"LLM_BASE_URL": "https://example.org/v1", "LLM_MODEL": "test"}, clear=True):
                with patch.object(strategy_engine, "request_json", return_value={
                    "choices": [{"message": {"content": '{"invalid":true}'}}]
                }) as request:
                    _, source, warnings = strategy_engine.build_strategy(brief, use_llm=True)
        url, _, payload = request.call_args.args
        self.assertEqual(url, "https://example.org/v1/chat/completions")
        self.assertEqual(payload["response_format"]["type"], "json_object")
        self.assertTrue(payload["messages"][-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertNotIn(str(ref), json.dumps(payload))
        self.assertEqual(source, "local_rules")
        self.assertTrue(warnings)

    def test_llm_valid_report_is_used(self):
        brief = test_brief()
        expected, _, _ = strategy_engine.build_strategy(brief)
        with patch.dict("os.environ", {"LLM_BASE_URL": "https://example.org/v1/chat/completions",
                                       "LLM_MODEL": "test", "LLM_API_KEY": "test"}, clear=True):
            with patch.object(strategy_engine, "request_json", return_value={
                "choices": [{"message": {"content": expected.to_json()}}]
            }) as request:
                actual, source, warnings = strategy_engine.build_strategy(brief, use_llm=True)
        self.assertEqual(actual, expected)
        self.assertEqual(source, "llm")
        self.assertEqual(warnings, [])
        self.assertEqual(request.call_args.args[1]["Authorization"], "Bearer test")

    def test_report_html_escapes_input_and_has_interactive_controls(self):
        brief = replace(test_brief(), product_name="<script>alert(1)</script>")
        report, _, _ = strategy_engine.build_strategy(brief)
        report, score = evaluate(brief, report)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            photos = [root / f"scene_{index}.png" for index in range(3)]
            for index, path in enumerate(photos):
                path.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes([index]))
            photo_uris = [report_renderer.image_data_uri(photo) for photo in photos]
            brief = replace(brief, product_images=list(map(str, photos)))
            files = report_renderer.render_report(brief, report, score, root)
            html = files[0].read_text()
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("window.print()", html)
        self.assertEqual(html.count("复制提示词"), 3)
        self.assertIn("data-report-page", html)
        scenes = html.split('<section id="section-03"', 1)[1].split("</section>", 1)[0]
        self.assertEqual(scenes.count("<img "), 3)
        offsets = [scenes.index(uri) for uri in photo_uris]
        self.assertEqual(offsets, sorted(offsets))

    def test_cli_dry_run_and_offline_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "run"
            cmd = ["run", "--brief", str(EXAMPLE), "--out-dir", str(out)]
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli.main([*cmd, "--dry-run", "--export-pdf"]), 0)
            self.assertEqual(json.loads(stdout.getvalue())["status"], "dry_run")
            self.assertFalse(out.exists())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(cmd), 0)
            summary = json.loads((out / "run_summary.json").read_text())
            self.assertEqual(summary["status"], "ok")
            self.assertTrue(summary["rubric"]["passed"])
            self.assertTrue(all(Path(path).is_file() for path in summary["artifacts"]))
            manifest = json.loads((out / "prompts/manifest.json").read_text())
            self.assertEqual(len(manifest["scripts"]), 3)
            self.assertEqual([image["file"] for image in manifest["reference_images"]], [
                "01_mistake_book_real_density.jpg", "02_phone_group_archive.jpg",
                "02_printer_blank_a4.jpg", "03_evening_relax_review.jpg",
            ])
            self.assertIn("参考图", (out / "prompts/reference_checklist.md").read_text())
            self.assertIn("07 负面约束", (out / manifest["scripts"][0]["prompt_file"]).read_text())

    def test_cloud_missing_credentials_and_real_request_shapes(self):
        brief = test_brief()
        report, _, _ = strategy_engine.build_strategy(brief)
        report, _ = evaluate(brief, report)
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {}, clear=True):
            with patch.object(video_backends, "request_json") as request:
                result = video_backends.run_backend("ark_seedance", brief, report, Path(directory))
                self.assertEqual(result.status, "needs_configuration")
                self.assertIn("ARK_API_KEY", result.message)
                request.assert_not_called()
            with patch.dict("os.environ", {"ARK_API_KEY": "test", "ARK_VIDEO_MODEL": "seedance-test"}):
                with patch.object(video_backends, "request_json", return_value={"id": "ark-task"}) as request:
                    result = video_backends.run_backend("ark_seedance", brief, report, Path(directory))
                self.assertEqual(result.status, "submitted")
                self.assertEqual(request.call_count, 6)
                url, headers, payload = request.call_args.args
                self.assertTrue(url.endswith("/contents/generations/tasks"))
                self.assertEqual(headers["Authorization"], "Bearer test")
                self.assertEqual(payload["ratio"], "9:16")
                self.assertEqual(payload["duration"], 15)
            with patch.dict("os.environ", {"KLING_ACCESS_KEY": "test", "KLING_SECRET_KEY": "secret"}):
                with patch.object(video_backends, "request_json", return_value={
                    "code": 0, "data": {"task_id": "kling-task"}
                }) as request:
                    result = video_backends.run_backend("kling", brief, report, Path(directory))
                self.assertEqual(result.status, "submitted")
                url, headers, payload = request.call_args.args
                self.assertTrue(url.endswith("/v1/videos/text2video"))
                self.assertTrue(headers["Authorization"].startswith("Bearer "))
                self.assertEqual(len(headers["Authorization"].removeprefix("Bearer ").split(".")), 3)
                self.assertIn(payload["duration"], ("5", "10"))

    def test_volc_defaults_to_native_voice_and_routes_explicit_clone(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "volc_speech.env"
            env_file.write_text("VOLC_SPEECH_API_KEY=test\nVOLC_SPEECH_SPEAKER_ID=S_saved\n")
            with patch.dict("os.environ", {"VOLC_SPEECH_ENV_FILE": str(env_file)}, clear=True):
                default = local_studio._config()
                with patch.dict("os.environ", {"VOLC_SPEECH_SPEAKER_ID": "S_requested"}):
                    explicit = local_studio._config()
        for config, speaker, resource in (
            (default, local_studio.SPEAKER, "seed-tts-2.0"),
            (explicit, "S_requested", "seed-icl-2.0"),
        ):
            with self.subTest(resource=resource), patch.object(local_studio, "urlopen") as request:
                request.return_value.__enter__.return_value = [b'{"data":"YXVkaW8="}']
                self.assertEqual(local_studio._volc_audio("测试。", config), b"audio")
                sent = request.call_args.args[0]
                self.assertEqual(sent.get_header("X-api-resource-id"), resource)
                self.assertEqual(json.loads(sent.data)["req_params"]["speaker"], speaker)

    def test_volc_keeps_long_narration_and_trims_only_silence(self):
        sample_rate = local_studio.SAMPLE_RATE
        script = strategy_engine.local_strategy(test_brief()).scripts[0]
        beat = script.beats[0]
        script = replace(script, beats=[beat])
        voice = b"\x00\x08" * (2 * sample_rate)
        silence = b"\x00\x00" * sample_rate

        def convert(_tool, *args):
            self.assertNotIn("atempo", args[args.index("-af") + 1])
            with wave.open(str(args[-1]), "wb") as output:
                output.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
                output.writeframes(silence + voice + silence + voice + silence)

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(local_studio, "_volc_audio", return_value=b"test audio") as synthesize, \
             patch.object(local_studio, "_media", side_effect=convert):
            timeline = local_studio._audio_for_script(script, "volc", {}, Path(directory))
            with wave.open(str(timeline.track), "rb") as audio:
                decoded = audio.readframes(audio.getnframes())
        synthesize.assert_called_once_with(beat.dialogue, {})
        self.assertEqual(decoded.count(b"\x00\x08"), 4 * sample_rate)
        self.assertAlmostEqual(timeline.duration_seconds, 4 + 0.02 + 0.25 + 0.35)
        self.assertAlmostEqual(timeline.max_gap_seconds, 0.36)

    def test_five_beat_scripts_explain_the_whole_mistake_review_loop(self):
        brief = ProductBrief.from_json(EXAMPLE.read_text())
        report, score = evaluate(brief, strategy_engine.local_strategy(brief))
        self.assertTrue(score.passed)
        self.assertEqual((score.round1_score, score.round2_score), (100, 100))
        pain = report.scripts[0]
        self.assertEqual([beat.dialogue for beat in pain.beats], [
            "每晚帮娃手抄错题，考试同一道题还是错？这个 AI 错题本，直接帮家长解决三个老大难。",
            "手抄本真正的坑，是题目和答案写在一起，娃看一眼以为会了，其实根本没独立重做。",
            "用 AI 错题本，一不用手抄，错题拍进群自动建档；二不用发火，卡住不直接报答案，只给家长提问话术和同类变式题。",
            "三不怕考前忘，周末手机一点，打印机直出空白A4重做卷，做对打勾，没过关自动滚进下周复测。",
            "AI 错题本不是替娃抄答案，是把家长从手抄排版里，直接解放出来。家有小学娃，评论区留年级+错题，领思路。",
        ])
        self.assertNotRegex("".join(beat.dialogue for beat in pain.beats), r"最|第一|彻底|100\s*[%％]")
        for script in report.scripts[1:]:
            with self.subTest(script=script.template):
                self.assertEqual([beat.visual_role for beat in script.beats],
                                 ["pain_scene", "comparison_mg", "workflow_demo", "result_evidence", "lifestyle_cta"])
                spoken = "".join(beat.dialogue for beat in script.beats)
                self.assertIn("错题管家", spoken)
                self.assertLessEqual(85, len(re.sub(r"[\W_]", "", spoken)))
                self.assertLessEqual(len(re.sub(r"[\W_]", "", spoken)), 120)
                for action in ("错题", "拍照", "发群", "自动建档", "提问话术", "不报答案", "同类变式题"):
                    self.assertIn(action, script.beats[2].dialogue)
                for action in ("周末", "手机", "打印", "空白", "A4", "下周", "复测"):
                    self.assertIn(action, script.beats[3].dialogue)
                self.assertIn("评论区留", script.beats[-1].dialogue)
                self.assertIn("年级+错题", script.beats[-1].dialogue)

    def test_direct_value_gate_repairs_a_missing_numbered_benefit_and_excess_narration(self):
        brief = ProductBrief.from_json(EXAMPLE.read_text())
        report = strategy_engine.local_strategy(brief)
        original = report.scripts[0]
        for index, replacement in ((2, "用 AI 错题本，一不用手抄，错题拍进群自动建档。"),
                                   (1, original.beats[1].dialogue * 4)):
            with self.subTest(index=index):
                beats = [replace(beat, dialogue=replacement) if i == index else beat
                         for i, beat in enumerate(original.beats)]
                prompt = replace(original.prompt, storyboard_and_dialogue=strategy_engine.storyboard_text(beats))
                draft = replace(report, scripts=[replace(original, beats=beats, prompt=prompt), *report.scripts[1:]])
                fixed, score = evaluate(brief, draft)
                self.assertLess(score.round1_score, 100)
                self.assertEqual(score.round2_score, 100)
                self.assertTrue(score.passed)
                self.assertEqual(fixed.scripts[0].beats, original.beats)

    def test_real_narration_controls_shots_and_subtitles(self):
        rate = local_studio.SAMPLE_RATE
        seconds = (1.7, 3.5, 3.5, 3.1, 2.2)
        script = strategy_engine.local_strategy(ProductBrief.from_json(EXAMPLE.read_text())).scripts[0]
        samples = [b"\x00\x08" * round(rate * duration) for duration in seconds]
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(local_studio, "_synthesize_voice", side_effect=samples):
            timeline = local_studio._audio_for_script(script, "volc", {}, Path(directory))
            with wave.open(str(timeline.track), "rb") as audio:
                self.assertAlmostEqual(audio.getnframes() / rate, sum(seconds) + 4 * 0.25 + 0.35)
        self.assertAlmostEqual(timeline.duration_seconds, sum(seconds) + 4 * 0.25 + 0.35)
        self.assertLessEqual(timeline.max_gap_seconds, 0.40)
        for shot, spoken in zip(timeline.shots, seconds, strict=True):
            self.assertAlmostEqual(shot.voice_end - shot.start, spoken)
            self.assertLessEqual(shot.end - shot.voice_end, 0.40)
        self.assertTrue(all(any(shot.start <= event.start < event.end <= shot.voice_end for shot in timeline.shots)
                            for event in timeline.subtitles))

    def test_visual_role_selects_the_exact_reference_slot(self):
        brief = ProductBrief.from_json(EXAMPLE.read_text()).resolve_images(EXAMPLE.parent)
        script = strategy_engine.local_strategy(brief).scripts[0]
        assets = [(Path(path).name, Path(path).name) for path in brief.product_images]
        expected = [assets[i][1] for i in (0, 2, 1, 2, 3)]
        for order in (assets, [assets[i] for i in (3, 2, 0, 1)]):
            self.assertEqual([local_studio._photo_for_beat(order, beat) for beat in script.beats], expected)
        unnamed = [(f"asset-{i}", uri) for i, (_, uri) in enumerate(assets)]
        self.assertEqual([local_studio._photo_for_beat(unnamed, beat) for beat in script.beats], expected)
        legacy = [unnamed[i] for i in (0, 2, 3)]
        self.assertEqual([local_studio._photo_for_beat(legacy, beat) for beat in script.beats],
                         [assets[0][1], assets[2][1], "", assets[2][1], assets[3][1]])
        legacy[1] = ("printer", "")
        self.assertEqual(local_studio._photo_for_beat(legacy, script.beats[3]), "")

    def test_mistake_book_opening_and_cta_use_direct_capsules(self):
        script = strategy_engine.local_strategy(ProductBrief.from_json(EXAMPLE.read_text())).scripts[0]
        opening = local_studio.editorial_layers("错题管家", "image-1", script, 0)
        self.assertIn('data-safe-top="168"', opening)
        self.assertIn("padding:168px 140px 340px 115px", opening)
        self.assertRegex(opening, r"\.editorial-value\{[^}]*background:rgba[^}]*border-radius")
        self.assertRegex(opening, r"\.editorial-pain \.editorial-value\{[^}]*padding:18px 34px[^}]*border-radius:24px")
        self.assertRegex(opening, r"\.editorial-value-main\{[^}]*color:#F6D27A")
        self.assertRegex(opening, r"\.editorial-value-sub\{[^}]*color:#fff")
        self.assertIn("别再帮娃手抄错题了", opening)
        self.assertIn("AI 错题本直接解决 3 个老大难", opening)
        self.assertIn(".editorial-pain .editorial-media{margin-top:30px}", opening)
        self.assertLess(opening.index('class="editorial-value"'), opening.index('class="editorial-media"'))
        close = local_studio.editorial_layers("错题管家", "image-3", script, 4)
        self.assertIn("省掉手抄 + 科学复测 = 解放家长", close)
        self.assertIn("评论区留【年级+错题】领思路", close)
        for html in (opening, close):
            self.assertNotIn('class="editorial-core"', html)
            self.assertNotIn("真实痛点", html)
            self.assertNotIn("找题", html)

    def test_workflow_and_evidence_leave_the_entire_photo_clear(self):
        script = strategy_engine.local_strategy(ProductBrief.from_json(EXAMPLE.read_text())).scripts[0]
        for index, asset, label in (
            (2, "02_phone_group_archive.jpg", "① 拍进群自动建档 · ② 不泄答案给话术"),
            (3, "02_printer_blank_a4.jpg", "③ 周末直出空白 A4 卷 · 没过关自动复测"),
        ):
            with self.subTest(asset=asset):
                html = local_studio.editorial_layers("错题管家", asset, script, index)
                self.assertIn(f'class="editorial-value">{label}</div>', html)
                self.assertNotIn('class="editorial-core"', html)
                self.assertIn('<main class="editorial editorial-evidence"', html)
                self.assertIn(f'<img src="{asset}"', html)
                self.assertIn("margin:8px -108px 0 -83px", html)
                self.assertIn("padding-bottom:529px", html)
                self.assertRegex(html, r"\.editorial-evidence \.editorial-media img[^\{]*\{[^}]*object-fit:contain")
                self.assertRegex(html, r"\.editorial-value\{[^}]*border-radius:999px")
                self.assertLess(html.index('class="editorial-value"'), html.index('class="editorial-media"'))

    def test_cover_title_keeps_the_phrase_after_the_comma_together(self):
        with patch.object(local_studio, "_set_page") as set_page:
            local_studio._cover(Mock(), "产品", "错题拍了，周末找得到吗？", "", Path("cover.png"), 1440)
        self.assertIn("<h1>错题拍了，<br>周末找得到吗？</h1>", set_page.call_args.args[1])

    def test_local_timeline_and_subtitle_ranges(self):
        from pipeline.local_studio import subtitle_events

        items = subtitle_events("手机拍下错题发到群里，把这道题留到周末再做。", 3, 4.721)
        self.assertEqual(items[0].start_frame, 90)
        self.assertEqual(items[-1].end_frame, 142)
        self.assertTrue(all(a.end_frame == b.start_frame for a, b in zip(items, items[1:])))
        self.assertTrue(all(len(line) <= 15 for item in items for line in item.lines))
        self.assertEqual(items[0].enable, "gte(t,3.000000000)*lt(t,4.721000000)")

    def test_subtitle_wrapping_avoids_orphaned_characters(self):
        items = local_studio.subtitle_events("先拍错题发群里，周末回来接着做。", 0, 1)
        self.assertEqual(items[0].lines, ("先拍错题发群里，", "周末回来接着做。"))

        dialogue = "这张空白复测卷是周末给孩子做的。"
        items = local_studio.subtitle_events(dialogue + "好。", 0, 2)
        self.assertEqual(len(items[0].lines), 2)
        self.assertTrue(all(3 <= len(line) <= 15 for line in items[0].lines))
        self.assertEqual("".join(items[0].lines), dialogue)
        self.assertEqual(items[1].lines, ("好。",))

    def test_subtitle_screens_keep_short_clauses_intact(self):
        dialogue = "错题拍照发群就归档。卡住先用问法，别报答案，再换道类似题。周末手机打印空白A4卷，没过关的下周自动复测。"
        items = local_studio.subtitle_events(dialogue, 6.5, 16.7)
        self.assertEqual([item.lines for item in items], [
            ("错题拍照发群就归档。",),
            ("卡住先用问法，别报答案，", "再换道类似题。"),
            ("周末手机打印空白A4卷，", "没过关的下周自动复测。"),
        ])
        full_line = "这张空白复测卷给孩子周末重做。"
        self.assertEqual(local_studio.subtitle_events(full_line + "好。", 0, 1)[0].lines, (full_line, "好。"))

        script = strategy_engine.local_strategy(ProductBrief.from_json(EXAMPLE.read_text())).scripts[0]
        closing_items = local_studio.subtitle_events(script.beats[-1].dialogue, 0, 3)
        self.assertIn("直接解放出来。", [line for item in closing_items for line in item.lines])

    def test_comparison_mg_has_direct_titles_fullscreen_cards_and_safe_area(self):
        script = strategy_engine.local_strategy(ProductBrief.from_json(EXAMPLE.read_text())).scripts[0]
        html = local_studio.comparison_mg_html(script)
        self.assertNotIn("mg-caption", html)
        self.assertNotIn(script.beats[1].dialogue, html)
        self.assertIn('data-safe-top="168"', html)
        self.assertIn('data-safe-right="145"', html)
        self.assertIn("padding:168px 145px 340px 125px", html)
        self.assertIn(".mg-icon,.mg-broll{height:300px;flex:none;margin-bottom:36px}", html)
        self.assertIn('data-safe-bottom="320"', html)
        self.assertEqual(html.count('<section class="mg-card'), 2)
        self.assertIn("background:#050505", html)
        self.assertIn("#F6D27A", html)
        self.assertIn("<svg", html)
        self.assertIn("<span>为什么手抄没用？</span><span>带答案看一眼，根本没重做</span>", html)
        for keyword, detail in (("手抄本", "费时间，娃扫一眼就忘"), ("AI 错题本", "3 秒建档，直出空白卷")):
            self.assertIn(f'<strong class="mg-keyword">{keyword}</strong><small class="mg-sub">{detail}</small>', html)

    def test_mg_encodes_at_original_scale_with_one_timed_subtitle(self):
        script = strategy_engine.local_strategy(ProductBrief.from_json(EXAMPLE.read_text())).scripts[0]
        stills = [Path(f"{index}.png") for index in range(len(script.beats))]
        beat = script.beats[1]
        event = local_studio.Subtitle(beat.start, beat.end, ("字幕",))
        with tempfile.TemporaryDirectory() as directory:
            timeline = local_studio._audio_for_script(script, "silent", {}, Path(directory))
            self.assertEqual(timeline.duration_seconds, script.duration_seconds)
            with patch.object(local_studio, "_media") as media:
                local_studio._encode(script, stills, [(event, Path("subtitle.png"))], timeline, "edge", None, Path("out.mp4"))
        args = media.call_args.args
        filters = args[args.index("-filter_complex") + 1].split(";")
        self.assertIn("zoompan=z='1':", filters[1])
        self.assertIn("zoompan=z='1+", filters[0])
        self.assertIn("y='(ih-ih/zoom)*168/1920'", filters[0])
        for index in (2, 3):
            self.assertNotRegex(filters[index], r"(?:scale|crop|zoompan)=")
            self.assertIn("setsar=1", filters[index])
            self.assertEqual(args[args.index(stills[index]) - 3:args.index(stills[index]) + 1],
                             ("-framerate", str(local_studio.FPS), "-i", stills[index]))
        fades = [line for line in filters if "xfade=transition=fade:duration=0.25" in line]
        self.assertEqual(len(fades), 4)
        self.assertIn("offset=3.733333333", fades[0])
        overlays = [line for line in filters if "overlay=" in line]
        self.assertEqual(len(overlays), 1)
        self.assertIn(f"enable='{event.enable}'", overlays[0])
        self.assertTrue(any("loudnorm=I=-16:TP=-1.5:LRA=11" in line for line in filters))
        self.assertTrue(any("volume=0.035" in line and "afade=t=in" in line and "afade=t=out" in line for line in filters))
        self.assertTrue(any(isinstance(arg, str) and arg.startswith("aevalsrc=") for arg in args))

    def test_render_manifest_and_mg_follow_voice_timing_and_visual_roles(self):
        brief = ProductBrief.from_json(EXAMPLE.read_text()).resolve_images(EXAMPLE.parent)
        report = strategy_engine.local_strategy(brief)
        script = report.scripts[0]
        # Move the comparison beat away from index 1 to catch positional routing.
        report.scripts[0] = replace(script, beats=[script.beats[i] for i in (0, 2, 1, 3, 4)])
        assets = local_studio._photo_assets(brief)
        pain, workflow, evidence, lifestyle = (uri for _, uri in assets)
        self.assertTrue(all((pain, workflow, evidence, lifestyle)))
        rate = local_studio.SAMPLE_RATE
        voice = b"\x00\x08" * round(rate * 1.2)
        playwright = MagicMock()
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict("sys.modules", {"playwright.sync_api": Mock(Error=RuntimeError, sync_playwright=playwright)}), \
             patch.dict("os.environ", {}, clear=True), \
             patch.object(local_studio.shutil, "which", return_value="tool"), \
             patch.object(local_studio, "_synthesize_voice", return_value=voice), \
             patch.object(local_studio, "_cover"), patch.object(local_studio, "_still") as still, \
             patch.object(local_studio, "_subtitle"), \
             patch.object(local_studio, "comparison_mg_html", wraps=local_studio.comparison_mg_html) as mg, \
             patch.object(local_studio, "_encode", side_effect=lambda *args: args[-1].touch()), \
             patch.object(local_studio, "_verify_video", side_effect=lambda _path, duration: (123, duration)), \
             patch.object(local_studio, "_media") as media:
            result = local_studio.render_videos(brief, report, Path(directory), tts="edge")
            self.assertEqual(result.status, "rendered", result.message)
            records = json.loads((Path(directory) / "videos/manifest.json").read_text())["videos"]
        self.assertTrue(mg.call_args_list)
        self.assertTrue(all(call.args[1] == evidence for call in mg.call_args_list))
        self.assertEqual([(call.args[5], call.args[2]) for call in still.call_args_list[:4]],
                         [(0, pain), (1, workflow), (3, evidence), (4, lifestyle)])
        self.assertAlmostEqual(float(media.call_args_list[1].args[5]), 2.05)
        for record in records:
            self.assertEqual(record["tts"], "edge")
            self.assertEqual(record["duration_seconds"], 7.35)
            self.assertEqual(record["max_gap_seconds"], 0.35)
            self.assertEqual(record["shot_durations"], [1.45, 1.45, 1.45, 1.45, 1.55])

    def test_editorial_still_uses_one_document_and_keeps_the_anchor_at_the_top(self):
        script = strategy_engine.local_strategy(test_brief()).scripts[0]
        page = Mock()
        local_studio._still(page, "产品", "", Path("still.png"), script)
        html = page.set_content.call_args.args[0]
        self.assertEqual(html, local_studio.editorial_layers("产品", "", script, 0))
        self.assertEqual(html.count("<!doctype html>"), 1)
        self.assertIn("padding:168px 140px 340px 115px", html)
        self.assertIn('class="editorial-value"', html)
        self.assertIn("用产品，", html)

    def test_v2_editorial_layers_and_fullwidth_cover_punctuation(self):
        script = strategy_engine.local_strategy(test_brief()).scripts[0]
        html = local_studio.editorial_layers("产品", "", script, 0)
        self.assertNotIn("writing-mode:vertical-rl", html)
        self.assertIn("data-safe-top=\"168\"", html)
        self.assertEqual(local_studio.normalize_fullwidth_punctuation("真的吗?!"), "真的吗？！")

    def test_v2_publish_meta_titles_tags_and_gate(self):
        brief = ProductBrief("学霸错题", "小学家庭学习工具", selling_points=["错题复测"], audience_hint="家长")
        report, _, _ = strategy_engine.build_strategy(brief)
        content = build_publish_meta(brief, report)
        titles = [line.split("：", 1)[1] for line in content.splitlines() if line.startswith(("主推标题：", "备选标题："))]
        self.assertTrue(all(len(title) <= 20 for title in titles))
        for tag in ("#AI提效", "#育儿", "#人工智能", "#个人成长"):
            self.assertNotIn(tag, content)
        validate_publish_meta(content, brief)

    def test_v2_portrait_depth_layer_order_and_missing_rembg_warning(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "portrait.png"
            image.write_bytes(b"\x89PNG\r\n\x1a\n")
            warnings = []
            with patch.object(local_studio, "_set_page") as set_page:
                page = Mock()
                local_studio._cover(page, "错题管家", "AI 错题？", "", Path(directory) / "cover.png", 1920,
                                    style="portrait_depth", portrait_image=str(image), warnings=warnings)
            html = set_page.call_args.args[1]
            self.assertLess(html.index("z-index:1"), html.index("z-index:2"))
            self.assertLess(html.index("z-index:2"), html.index("z-index:3"))
            self.assertLess(html.index("z-index:3"), html.index("z-index:4"))
            self.assertTrue(any("rembg" in warning for warning in warnings))
