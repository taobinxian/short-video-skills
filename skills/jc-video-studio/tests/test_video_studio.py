import copy
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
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


class OmniHumanTests(unittest.TestCase):
    credentials = dict(zip(human.PROVIDER_KEYS["omnihuman"], ("test-access", "test-secret")))
    image_url = "https://media.example.com/avatar.png"
    audio_url = "https://media.example.com/audio.wav"
    video_url = "https://media.example.com/result.mp4"

    def request(self, **overrides):
        return human.ClipRequest("omnihuman", "intro", 2.0, **{
            "image_url": self.image_url, "audio_url": self.audio_url, "prompt": "轻微点头", **overrides,
        })

    @staticmethod
    def response(**data):
        return {"code": 10000, "data": data}

    def test_volc_v4_signs_canonical_query_body_and_headers(self):
        headers = human.sign_volc_v4(
            "post", "visual.volcengineapi.com", "/",
            {"Version": "2022-08-31", "Name": "雪 /", "Action": "CVSubmitTask"},
            b'{"req_key":"demo"}', "test-access", "test-secret",
            now=datetime(2026, 12, 8, 1, 2, 3, tzinfo=timezone.utc),
        )
        self.assertEqual(headers, {
            "Host": "visual.volcengineapi.com",
            "Content-Type": "application/json",
            "X-Date": "20261208T010203Z",
            "X-Content-Sha256": "a03a9322d6c9bbb257dff0e2f336b18c64521373b7817cbb502b2816f2e9eca4",
            "Authorization": "HMAC-SHA256 Credential=test-access/20261208/cn-north-1/cv/request, "
                             "SignedHeaders=content-type;host;x-content-sha256;x-date, "
                             "Signature=aebf431c77cb9ddc689912848c70e6f649420011da36abb574ca90ca430073b1",
        })

    def test_env_file_priority_and_cli_dry_run_redacts_credentials(self):
        import omnihuman_cli

        access, secret = human.PROVIDER_KEYS["omnihuman"]
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env_file = home / ".config" / "jc-video-studio" / "volc_omnihuman.env"
            env_file.parent.mkdir(parents=True)
            env_file.write_text(f"{access}=file-access\nexport {secret}='file-secret'\n"
                                "VOLC_OMNIHUMAN_HOST=visual.example.com\n"
                                "VOLC_OMNIHUMAN_UPLOAD_CMD=must-not-run {path}\n", encoding="utf-8")
            image = home / "local image.png"
            image.touch()
            out = home / "no-output" / "video.mp4"
            with (patch.dict(os.environ, {"HOME": directory, access: "process-access"}, clear=True),
                  patch.object(human.subprocess, "run") as upload,
                  patch.object(human, "urlopen") as http,
                  patch("sys.stdout", new_callable=io.StringIO) as stdout):
                config = human.load_omnihuman_env()
                self.assertEqual(config[access], "process-access")
                self.assertEqual(config[secret], "file-secret")
                self.assertNotIn(secret, os.environ)
                self.assertEqual(omnihuman_cli.main([
                    "--image", str(image), "--audio-url", self.audio_url + "?token=asset-token",
                    "--prompt", "试播 file-secret", "--out", str(out), "--dry-run",
                ]), 0)
                self.assertFalse(out.parent.exists())
                upload.assert_not_called()
                http.assert_not_called()
                report = stdout.getvalue()
                for sensitive in ("file-access", "process-access", "file-secret", "asset-token"):
                    self.assertNotIn(sensitive, report)
                preview = json.loads(report)
                self.assertTrue(preview["ready"])
                self.assertEqual(preview["endpoint"], "https://visual.example.com/?Action=CVSubmitTask&Version=2022-08-31")
                self.assertEqual(preview["body"]["req_key"], "jimeng_realman_avatar_picture_omni_v15")
                self.assertEqual(preview["body"]["output_resolution"], 1080)
                self.assertIn("上传", preview["body"]["image_url"])
                with patch.dict(os.environ, {secret: ""}):
                    self.assertEqual(human.load_omnihuman_env()[secret], "")

    def test_adapter_submits_polls_and_downloads_direct_or_nested_result(self):
        responses = [
            {"video_url": self.video_url},
            {"resp_data": json.dumps({"video_url": self.video_url})},
        ]
        for response in responses:
            with self.subTest(response=response), tempfile.TemporaryDirectory() as directory:
                post = Mock(side_effect=[
                    self.response(task_id="task-7"), self.response(status="in_queue"),
                    self.response(status="success", **response),
                ])
                sleep = Mock()

                def download(url, path, timeout):
                    self.assertEqual(url, self.video_url)
                    self.assertGreater(timeout, 0)
                    path.write_bytes(b"mock mp4")

                output = human.omnihuman_adapter(
                    self.request(output_dir=Path(directory)), self.credentials, env={},
                    http_post=post, http_download=download, sleep_fn=sleep,
                )
                self.assertEqual(output, Path(directory) / "intro_omnihuman.mp4")
                self.assertEqual(output.read_bytes(), b"mock mp4")
                submit, queued, done = [call.args for call in post.call_args_list]
                self.assertEqual(submit[0], "https://visual.volcengineapi.com/?Action=CVSubmitTask&Version=2022-08-31")
                self.assertIn("Credential=test-access/", submit[1]["Authorization"])
                self.assertEqual(json.loads(submit[2]), {
                    "req_key": "jimeng_realman_avatar_picture_omni_v15",
                    "image_url": self.image_url, "audio_url": self.audio_url,
                    "prompt": "轻微点头", "output_resolution": 1080,
                })
                self.assertEqual(queued[0], "https://visual.volcengineapi.com/?Action=CVGetResult&Version=2022-08-31")
                self.assertEqual(json.loads(queued[2]), {
                    "req_key": "jimeng_realman_avatar_picture_omni_v15", "task_id": "task-7",
                })
                self.assertEqual(queued[2], done[2])
                sleep.assert_called_once_with(4.0)

    def test_cli_generates_exact_out_path_using_urllib_transport(self):
        import omnihuman_cli

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output" / "sample.mp4"
            env = {
                **self.credentials, "HOME": directory,
                "VOLC_OMNIHUMAN_HOST": "visual.example.com",
                "VOLC_OMNIHUMAN_ACTION_SUBMIT": "SubmitOverride",
                "VOLC_OMNIHUMAN_ACTION_RESULT": "ResultOverride",
                "VOLC_OMNIHUMAN_REQ_KEY": "test-req-key",
                "VOLC_OMNIHUMAN_VERSION": "2022-01-01",
                "VOLC_OMNIHUMAN_REGION": "test-region",
                "VOLC_OMNIHUMAN_SERVICE": "test-service",
            }
            responses = [
                io.BytesIO(json.dumps(self.response(task_id="task")).encode()),
                io.BytesIO(json.dumps(self.response(status="done", video_url=self.video_url)).encode()),
                io.BytesIO(b"mock mp4"),
            ]
            with (patch.dict(os.environ, env, clear=True),
                  patch.object(human, "urlopen", side_effect=responses) as http,
                  patch("sys.stdout", new_callable=io.StringIO) as stdout):
                code = omnihuman_cli.main(["--image-url", self.image_url, "--audio-url", self.audio_url,
                                          "--resolution", "720", "--out", str(output)])
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(stdout.getvalue())["path"], str(output))
            self.assertEqual(output.read_bytes(), b"mock mp4")
            self.assertEqual(list(output.parent.iterdir()), [output])
            submit, result, download = [call.args[0] for call in http.call_args_list]
            self.assertEqual(submit.full_url, "https://visual.example.com/?Action=SubmitOverride&Version=2022-01-01")
            self.assertEqual(result.full_url, "https://visual.example.com/?Action=ResultOverride&Version=2022-01-01")
            self.assertEqual(submit.method, "POST")
            self.assertIn("/test-region/test-service/request", submit.get_header("Authorization"))
            self.assertEqual(json.loads(submit.data)["output_resolution"], 720)
            self.assertEqual(json.loads(result.data)["req_key"], "test-req-key")
            self.assertEqual(download, self.video_url)

    def test_adapter_reports_failures_rejected_submit_and_poll_timeout(self):
        for responses, message in [
            ([self.response(task_id="task-7"), self.response(status="failed")], "失败"),
            ([{"code": 123}], "提交.*123"),
            ([self.response(task_id="task-7"), self.response(status="done", resp_data="bad")], "resp_data"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(RuntimeError, message):
                human.omnihuman_adapter(self.request(), self.credentials, env={}, http_post=Mock(side_effect=responses),
                                       http_download=Mock(side_effect=AssertionError("应在下载前失败")), sleep_fn=Mock())
        clock = 0.0

        def sleep(seconds):
            nonlocal clock
            clock += seconds

        download = Mock()
        with (patch.object(human.time, "monotonic", side_effect=lambda: clock),
              self.assertRaisesRegex(RuntimeError, "超时")):
            human.omnihuman_adapter(self.request(), self.credentials, env={},
                                   http_post=Mock(side_effect=[self.response(task_id="task-7"),
                                                               self.response(status="in_queue")]),
                                   http_download=download, sleep_fn=sleep, timeout_sec=1)
        self.assertEqual(clock, 1.0)
        download.assert_not_called()

    def test_local_media_requires_uploader_and_passes_path_as_single_argument(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "avatar file.png"
            path.touch()
            request = self.request(image_url="", avatar_path=path, output_dir=path.parent)
            post = Mock(side_effect=[self.response(task_id="task"), self.response(status="done", video_url=self.video_url)])
            with self.assertRaisesRegex(RuntimeError, "公网.*VOLC_OMNIHUMAN_UPLOAD_CMD"):
                human.omnihuman_adapter(request, self.credentials, env={}, http_post=post)
            post.assert_not_called()
            env = {"VOLC_OMNIHUMAN_UPLOAD_CMD": "uploader --input={path} {filename}",
                   "VOLC_OMNIHUMAN_PUBLIC_BASE_URL": "https://media.example.com/public"}
            with patch.object(human.subprocess, "run", return_value=Mock(stdout="")) as upload:
                human.omnihuman_adapter(request, self.credentials, env=env, http_post=post,
                                       http_download=lambda url, path, timeout: path.write_bytes(b"mp4"))
            self.assertEqual(upload.call_args.args[0], ["uploader", f"--input={path.resolve()}", path.name])
            self.assertEqual(json.loads(post.call_args_list[0].args[2])["image_url"],
                             "https://media.example.com/public/avatar%20file.png")

    def test_builtin_is_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.mp4"
            with (patch.object(human, "omnihuman_adapter", return_value=path) as adapter,
                  patch.object(human, "probe_clip") as probe):
                result = human.generate_clip(self.request(), env=self.credentials, use_builtin=True)
            adapter.assert_called_once()
            probe.assert_called_once_with(path.resolve(), 0)
            self.assertEqual(result.path, path.resolve())

    def test_build_dry_run_plans_generation_and_local_cache_reaches_overlay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = json.loads(SAMPLE.read_text(encoding="utf-8"))
            scene = project["scenes"][0]
            scene.update(clipProvider="omnihuman", clipImageUrl=self.image_url,
                         clipAudioUrl=self.audio_url, clipPrompt="点头", clipStart=0.1)
            project["scenes"] = [scene]
            source = root / "project.json"
            source.write_text(json.dumps(project), encoding="utf-8")
            args = studio.parse_args(["--project-json", str(source), "--out-mp4", str(root / "result.mp4"),
                                      "--work-dir", str(root / "work"), "--dry-run"])
            clip = root / "work" / "clips" / f"{scene['id']}_omnihuman.mp4"

            def generate(request, credentials, **kwargs):
                self.assertEqual((request.image_url, request.audio_url, request.prompt),
                                 (self.image_url, self.audio_url, "点头"))
                self.assertEqual(request.output_dir, clip.parent)
                clip.parent.mkdir(parents=True)
                clip.write_bytes(b"mock mp4")
                return clip

            def render(project, timeline, run, fps, crf):
                self.assertEqual(project["scenes"][0]["clipPath"], str(clip))
                self.assertEqual(project["scenes"][0]["clipStart"], 0.1)
                raise RuntimeError("遇到渲染入口")

            audio_result = (None, {"scenes": [{"audioSamples": tts.SAMPLE_RATE}]}, [root / "a.wav"], [])
            with (patch.dict(os.environ, {**self.credentials, "HOME": directory}, clear=True),
                  patch.object(human, "omnihuman_adapter", side_effect=generate) as adapter,
                  patch.object(human, "probe_clip") as probe,
                  patch.object(studio, "prepare_audio", return_value=audio_result),
                  patch.object(studio, "render_assets", side_effect=render)):
                plan = studio.build(args)["scenes"][0]
                self.assertTrue(plan["overlayOnly"])
                self.assertTrue(plan["clipGeneration"]["configReady"])
                self.assertEqual(plan["clipGeneration"]["status"], "will_generate")
                self.assertFalse(clip.parent.exists())
                adapter.assert_not_called()
                probe.assert_not_called()
                original_out = args.out_mp4
                args.out_mp4 = clip
                with self.assertRaisesRegex(ValueError, "覆盖 OmniHuman 分镜缓存"):
                    studio.build(args)
                args.out_mp4 = original_out
                args.dry_run = False
                for _ in range(2):
                    with self.assertRaisesRegex(RuntimeError, "遇到渲染入口"):
                        studio.build(args)
                adapter.assert_called_once()
                self.assertEqual(probe.call_count, 2)


if __name__ == "__main__":
    unittest.main()

