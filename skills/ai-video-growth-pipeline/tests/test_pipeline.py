import contextlib
import io
import json
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from pipeline import cli, local_studio, report_renderer, strategy_engine, video_backends
from pipeline.models import HOOKS, TEMPLATES, ModularVideoPrompt, ProductBrief, StrategyReport
from pipeline.rubric_gate import evaluate
from pipeline.publish_pack import build_publish_meta, validate_publish_meta

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/xueba_mistake_book.json"


def test_brief():
    return ProductBrief("试用产品", "厨房调味", "到手价 19 元", ["老抽给卤味上色"], "家庭掌勺人")


class PipelineTest(unittest.TestCase):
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
                         [("痛点型", 15), ("机制促销型", 15), ("场景型", 30)])
        self.assertEqual([beat.timecode for beat in report.scripts[0].beats], ["0-3s", "3-8s", "8-15s"])
        self.assertIn("打印", report.sell_to_buy[2].buy_point)
        points = report.selling_points_5d
        self.assertTrue(points.effect.endswith("。"))
        self.assertEqual(points.differentiation, "周末手机一点，打印空白题卷给孩子重做。")
        for script in report.scripts:
            self.assertIsInstance(script.prompt, ModularVideoPrompt)
            self.assertEqual(len(script.prompt.to_dict()), 7)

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
                "01_mistake_book_real_density.jpg", "02_printer_blank_a4.jpg", "03_evening_relax_review.jpg",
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
                self.assertEqual(request.call_count, 4)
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

    def test_volc_keeps_narration_when_a_beat_runs_long(self):
        sample_rate = local_studio.SAMPLE_RATE
        script = strategy_engine.local_strategy(test_brief()).scripts[0]
        beat = script.beats[0]
        script = replace(script, beats=[beat])
        slot = beat.end - beat.start
        for ratio, expected_rates in ((1.12, [0]), (1.25, [0, 8])):
            with self.subTest(ratio=ratio), tempfile.TemporaryDirectory() as directory:
                rates = []

                def synthesize(_line, _config, *, speech_rate=0):
                    rates.append(speech_rate)
                    return b"test audio"

                def convert(_tool, *args):
                    duration = slot * ratio / (1 + rates[-1] / 100)
                    audio_filter = args[args.index("-af") + 1]
                    if audio_filter.startswith("atempo="):
                        tempo = float(audio_filter.removeprefix("atempo="))
                        self.assertLessEqual(tempo, 1.18)
                        duration /= tempo
                    with wave.open(str(args[-1]), "wb") as output:
                        output.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
                        output.writeframes(b"\x01\x00" * round(duration * sample_rate))

                with patch.object(local_studio, "_volc_audio", side_effect=synthesize), \
                     patch.object(local_studio, "_media", side_effect=convert):
                    track, subtitles = local_studio._audio_for_script(script, "volc", {}, Path(directory))
                with wave.open(str(track), "rb") as audio:
                    self.assertEqual(audio.getnframes(), slot * sample_rate)
                    self.assertIn(1, audio.readframes(audio.getnframes()))
                self.assertEqual(rates, expected_rates)
                self.assertLessEqual(subtitles[-1].end_frame, beat.end * local_studio.FPS)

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
        self.assertTrue(all(len(line) <= 14 for item in items for line in item.lines))
        self.assertIn("gte(t,3.000000)*lt(t,", items[0].enable)

    def test_subtitle_wrapping_avoids_orphaned_characters(self):
        items = local_studio.subtitle_events("先拍错题发群里，周末回来接着做。", 0, 1)
        self.assertEqual(items[0].lines, ("先拍错题发群里，", "周末回来接着做。"))

        dialogue = "这张空白复测卷是周末给孩子做的。"
        items = local_studio.subtitle_events(dialogue + "好。", 0, 2)
        self.assertEqual(len(items[0].lines), 2)
        self.assertTrue(all(3 <= len(line) <= 14 for line in items[0].lines))
        self.assertEqual("".join(items[0].lines), dialogue)
        self.assertEqual(items[1].lines, ("好。",))

    def test_v2_comparison_mg_has_fullscreen_cards_and_safe_area(self):
        script = strategy_engine.local_strategy(ProductBrief("错题管家", "小学家庭学习工具",
                                                            selling_points=["错题复测"])).scripts[0]
        html = local_studio.comparison_mg_html(script)
        self.assertNotIn("mg-caption", html)
        self.assertNotIn(script.beats[1].dialogue, html)
        self.assertIn('data-safe-top="150"', html)
        self.assertIn('data-safe-right="145"', html)
        self.assertIn("padding:170px 145px 340px 125px", html)
        self.assertIn(".mg-icon,.mg-broll{height:300px;flex:none;margin-bottom:36px}", html)
        self.assertIn('data-safe-bottom="320"', html)
        self.assertEqual(html.count('<section class="mg-card'), 2)
        self.assertIn("background:#050505", html)
        self.assertIn("#F6D27A", html)
        self.assertIn("<svg", html)

    def test_mg_encodes_at_original_scale_with_one_timed_subtitle(self):
        script = strategy_engine.local_strategy(test_brief()).scripts[0]
        stills = [Path(f"{index}.png") for index in range(len(script.beats))]
        beat = script.beats[1]
        event = local_studio.Subtitle(beat.start * local_studio.FPS, beat.end * local_studio.FPS, ("字幕",))
        with patch.object(local_studio, "_media") as media:
            local_studio._encode(script, stills, [(event, Path("subtitle.png"))], Path("audio.wav"), Path("out.mp4"))
        args = media.call_args.args
        filters = args[args.index("-filter_complex") + 1].split(";")
        self.assertIn("zoompan=z='1':", filters[1])
        self.assertIn("zoompan=z='1+", filters[0])
        self.assertIn("y='(ih-ih/zoom)*165/1920'", filters[0])
        self.assertEqual([line for line in filters if "overlay=" in line], [filters[-1]])
        self.assertIn(f"enable='{event.enable}'", filters[-1])

    def test_video_mg_uses_the_next_reference_different_from_its_opening(self):
        brief = test_brief()
        report = strategy_engine.local_strategy(brief)
        assets = [("notebook", "image-1"), ("copy", "image-1"), ("printer", "image-2"), ("desk", "image-3")]
        playwright = MagicMock()
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict("sys.modules", {"playwright.sync_api": Mock(Error=RuntimeError, sync_playwright=playwright)}), \
             patch.object(local_studio.shutil, "which", return_value="tool"), \
             patch.object(local_studio, "_photo_assets", return_value=assets), \
             patch.object(local_studio, "_audio_for_script", return_value=(Path("audio.wav"), [])), \
             patch.object(local_studio, "_cover"), patch.object(local_studio, "_still"), \
             patch.object(local_studio, "comparison_mg_html", wraps=local_studio.comparison_mg_html) as mg, \
             patch.object(local_studio, "_encode", side_effect=lambda *args: args[-1].touch()), \
             patch.object(local_studio, "_verify_video", return_value=0), patch.object(local_studio, "_media"):
            result = local_studio.render_videos(brief, report, Path(directory), tts="silent")
        self.assertEqual(result.status, "rendered", result.message)
        self.assertEqual([call.args[1] for call in mg.call_args_list], ["image-2", "image-2", "image-3"])

    def test_editorial_still_uses_one_document_and_keeps_the_anchor_at_the_top(self):
        script = strategy_engine.local_strategy(test_brief()).scripts[0]
        page = Mock()
        local_studio._still(page, "产品", "", Path("still.png"), script)
        html = page.set_content.call_args.args[0]
        self.assertEqual(html, local_studio.editorial_layers("产品", "", script, 0))
        self.assertEqual(html.count("<!doctype html>"), 1)
        self.assertIn("padding:165px 140px 340px 115px", html)
        self.assertIn('class="editorial-anchor">家长真实痛点</div>', html)

    def test_v2_editorial_layers_and_fullwidth_cover_punctuation(self):
        script = strategy_engine.local_strategy(test_brief()).scripts[0]
        html = local_studio.editorial_layers("产品", "", script, 0)
        self.assertIn("writing-mode:vertical-rl", html)
        self.assertIn("data-safe-top=\"160\"", html)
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
