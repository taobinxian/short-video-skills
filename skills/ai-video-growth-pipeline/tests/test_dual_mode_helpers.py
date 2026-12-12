from pathlib import Path
import tempfile
import unittest

from pipeline.publish_pack import build_article_draft, write_article_draft
from pipeline.text_cleaner import clean_script_text


class ScriptCleanerTests(unittest.TestCase):
    def test_repairs_wrapped_chinese_and_technical_words(self):
        result = clean_script_text("这是一段架\r\n构说明。\n使用 Java\nScript 和 Open\nAI API。")
        self.assertEqual(result["cleaned"], "这是一段架构说明。\n使用 JavaScript 和 OpenAI API。")
        self.assertEqual(result["stats"]["merged_lines"], 3)
        self.assertEqual(result["stats"]["char_count"], len(result["cleaned"]))

    def test_strips_emoji_sequences_and_stray_controls(self):
        raw = "看 👩🏽\u200d💻🚀🇨🇳\x00\u200b \t接口，2️⃣ 次。"
        result = clean_script_text(raw)
        self.assertEqual(result["cleaned"], "看 接口，2 次。")
        self.assertEqual(result["stats"]["removed_chars"], 11)

    def test_normalizes_prose_without_rewriting_technical_syntax(self):
        raw = "用  C++ , GPT-4.1 和 Node.js , 再测 3.14、95%、HTTP/2、127.0.0.1:3000。\nSee docs: https://example.org/v1?a=3.14&b=x+y"
        self.assertEqual(
            clean_script_text(raw)["cleaned"],
            "用 C++，GPT-4.1 和 Node.js，再测 3.14、95%、HTTP/2、127.0.0.1:3000。\nSee docs: https://example.org/v1?a=3.14&b=x+y",
        )
        self.assertEqual(clean_script_text("English，like this！")["cleaned"], "English, like this!")
        token = "https://example.org/v1?q=a%20b,c"
        self.assertEqual(clean_script_text(f"接口 {token}，直接调用。")["cleaned"], f"接口 {token}，直接调用。")

    def test_preserves_paragraphs_and_explicit_word_boundaries(self):
        raw = "A useful \nexample.\n\n（二）操作\n- first\n- second"
        self.assertEqual(clean_script_text(raw)["cleaned"], "A useful example.\n\n（二）操作\n- first\n- second")
        self.assertEqual(clean_script_text("")["stats"], {"merged_lines": 0, "removed_chars": 0, "char_count": 0})


class ArticleDraftTests(unittest.TestCase):
    def test_keeps_authored_measurements_and_structural_ordinals(self):
        title = "第一节：10分钟调用实录"
        sections = [{"title": "第一层", "text": "第一节用第一步记录 CPU 使用率 30%。第一条日志记下耗时 10分钟。",
                     "takeaways": ["最后核对 2 条响应"]}]
        content = build_article_draft(title, sections)
        for expected in (title, sections[0]["text"], "第一层", "最后核对"):
            self.assertIn(expected, content)

    def test_rejects_rankings_privacy_and_quantified_promises_even_with_authored_numbers(self):
        for field in ("全网第一", "全网第一条", "全网 第一节", "最", "彻底修复", "绝对", "覆盖率 100%",
                      "13812345678", "31010119900101001X", "提升300%", "提升 30%", "10分钟见效"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "门禁"):
                build_article_draft("记录 30% CPU 使用率", [{"text": field}])
        with self.assertRaisesRegex(ValueError, "门禁"):
            build_article_draft("调用实录", ["核对耗时"], cta="领取 30 元")

    def test_formats_clean_narration_takeaways_and_cta(self):
        sections = [
            {"title": "接口流程", "narration": "先调\n用 API。🚀", "takeaways": ["记录响应状态", "检查重试条件"]},
            {"title": "发布检查", "text": "核对回调配置。回放一次测试请求。"},
        ]
        content = build_article_draft("调用链复盘", sections, audience="开发者", cta="试着画出自己的调用链")
        for expected in ("# 调用链复盘", "开发者", "## 接口流程", "先调用 API。", "- 记录响应状态",
                         "- 检查重试条件", "## 发布检查", "- 回放一次测试请求。", "试着画出自己的调用链"):
            self.assertIn(expected, content)
        self.assertNotIn("🚀", content)
        self.assertTrue(content.endswith("\n"))

    def test_rejects_forbidden_character_and_shared_redlines(self):
        for field, error in (("\u625b", r"U\+625B"), ("最\n好用", "门禁"),
                             ("手机号：13812345678", "门禁"), ("提升 30%", "门禁")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, error):
                build_article_draft("调用链", [{"title": "复盘", "text": "记录错误。", "takeaways": [field]}])
        with self.assertRaises(ValueError):
            build_article_draft("扛", [{"title": "复盘", "text": "记录错误。"}])

    def test_writer_validates_before_replacing_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "draft.md"
            sections = [{"title": "调用", "text": "记录状态。"}]
            self.assertEqual(write_article_draft(path, "API 实录", sections), path)
            content = path.read_text(encoding="utf-8")
            self.assertEqual(content, build_article_draft("API 实录", sections))
            with self.assertRaises(ValueError):
                write_article_draft(path, "扛", sections)
            self.assertEqual(path.read_text(encoding="utf-8"), content)
