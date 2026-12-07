---
name: ai-video-growth-pipeline
description: 从产品简报生成中文短视频投放策略、分秒脚本、即梦 Seedance 七模块提示词、交互式 PDF 报告或本地竖屏预览。适用于卖点提炼、人群检查、黄金三秒选题组合和批量短视频生产。
---

# AI 高转化短视频流水线

在本项目根目录运行。准备一份产品简报，包含产品名、类目、确认过的价格或机制、原始卖点和目标人群。参考产品图和已授权的人物图可选，路径可相对简报文件。参考 [示例简报](examples/xueba_mistake_book.json)。

1. 读取并核对简报，标记缺图和未确认的价格机制。
2. 生成六板块策略，拆五维卖点、人群、场景和口语化买点，为六种母版配十种黄金三秒开头。
3. 定稿 15、15、30 秒脚本和七模块生成提示词。先做首镜、匹配、真实感、合规检查，再自动修订与复评。
4. 生成交互 HTML、结构化策略和评分；选用 Chromium 导出 A4 PDF 与 QA 截图。
5. 输出即梦提示词包，或用本机合成/云端生成。使用本机合成时，先锁语音及分段字幕，再渲染画面并抽帧。

v2 本地成片在每条脚本的第二个关键转折段加入黑底全屏双竖卡 MG 切镜，常规镜头加入顶部章节锚标、左侧竖排核心词和底部字幕三层文字分层。封面支持 `portrait_depth` 人像前景压字模式，优先使用透明抠图，普通人像在本机有 `rembg` 时尝试抠图，缺少依赖会降级并写入中文警告。所有非 `--dry-run` 后端运行都会生成通过同一 Rubric 文字门禁的 `publish_meta.md`，其中包含三平台文案、五个精准标签和低门槛置顶首评。

```bash
python3 -m pipeline.cli run \
  --brief examples/xueba_mistake_book.json \
  --out-dir output/xueba_jimeng --backend jimeng_prompt_pack --export-pdf
```

`--product-name` 可与 `--selling-points '卖点一' '卖点二'` 一起代替 JSON。加 `--dry-run` 查看不写文件的离线计划。`--use-llm` 可启用兼容视觉接口，失败会回退本地规则。CLI 的结果见输出目录中的 `run_summary.json`。

`--cover-style` 可选 `editorial`（默认）或 `portrait_depth`。v2 仅对 3:4 的 `editorial` 封面摄影图设置 `object-position: 50% 38%`，为错题本页眉和第 1 题保留更多空间。`portrait_depth` 配合 `--portrait-image <path>` 使用。JSON 简报也支持 `portrait_image` 与 `portrait_cutout_image` 字段。

| 选择 | 配置 |
| --- | --- |
| `jimeng_prompt_pack` | 默认选项，Python 3.11+ 标准库即可。打开 `prompts/manifest.json` 与参考图清单交付。 |
| `--export-pdf` | 安装 Playwright Chromium。Poppler 可从实印 PDF 提取逐页 PNG。 |
| `--use-llm` | `LLM_BASE_URL`、`LLM_MODEL`，按需设置 `LLM_API_KEY`。发送前核对人物参考图授权与脱敏。 |
| `local_jc_studio` | 需要 Chromium、FFmpeg、ffprobe。优先读取 `~/.config/jc-video-studio/volc_speech.env`，或设置 `VOLC_SPEECH_API_KEY`、可选 `VOLC_SPEECH_HOST` 和 `VOLC_SPEECH_SPEAKER_ID`。可用 `--tts edge` 或 `--tts silent`。 |
| `ark_seedance` | `ARK_API_KEY` 与开通的 `ARK_VIDEO_MODEL`，按需设置 `ARK_BASE_URL`。 |
| `kling` | `KLING_ACCESS_KEY`、`KLING_SECRET_KEY`，按需设置 `KLING_VIDEO_MODEL` 和 `KLING_BASE_URL`。 |

发布前核对素材授权、可见隐私、数字或证据出处。云端受理后凭任务 ID 到服务商后台查看。安装、退出状态和定向测试见 [README](README.md)。
