---
name: ai-video-growth-pipeline
description: 从产品简报生成中文短视频投放策略、分秒脚本、即梦 Seedance 七模块提示词、交互式 PDF 报告或本地竖屏预览。适用于卖点提炼、人群检查、黄金三秒选题组合和批量短视频生产。
---

# AI 高转化短视频流水线 v2.4

## 生产前必选：确认视频模式

每次触发本技能准备定稿短视频脚本、合成 TTS 配音或渲染成片时，先核对用户当轮是否已明确指定生产模式。若尚未指定，向用户展示以下两种模式并等待明确选择。收到选择后，将 `--video-mode` 显式传入 CLI，再进入定稿、配音或渲染。可先运行 `python3 -m pipeline.cli run --video-mode ask` 获取结构化选项。

1. **`story_contrast` · 75–100 秒故事 + 实拍对比模式 · 个人 IP 主力推荐**。用人物、时间戳和氛围慢推串起首尾，接真实作业或实物特写及红框标注，再用 30fps 滚屏展示脱敏群聊或操作记录。用上下实拍对比展示原卷与空白重做卷或成果卡，结尾回收情绪并给出低门槛评论口令。适合视频号、小红书和抖音起号与主推片。
2. **`product_direct` · 45 秒直白功能拆解模式 · 批量快测／投流**。用五幕高密度价值标牌、黑底双卡 MG、三步流程、成果证据和解放总结直讲用法。适合快速验证新选题与新卖点。

**故事模式素材脱敏红线。** 真实聊天截图或家庭实物照片填入 `real_chat_image`、`real_proof_image` 或 `real_proof_closeup_image` 前，先做像素级脱敏。抹去真实姓名和真人头像，并用角色称呼和图标替换。真实家庭照片不得提交到公共代码库。

在本项目根目录运行。准备一份产品简报，包含产品名、类目、确认过的价格或机制、原始卖点和目标人群。参考产品图和已授权的人物图可选，路径可相对简报文件。可从[直白模式示例](examples/xueba_mistake_book.json)或[故事模式示例](examples/xueba_story_contrast.json)开始。

1. 读取并核对简报，标记缺图和未确认的价格机制。
2. 生成六板块策略，拆五维卖点、人群、场景和口语化买点，为六种母版配十种黄金三秒开头。
3. 按已确认的模式生成主推稿和两条快测稿。`story_contrast` 使用 80 秒八幕主推稿和两条 15 秒快测稿。先做首镜、匹配、真实感、合规检查，再自动修订与复评。
4. 生成交互 HTML、结构化策略和评分；选用 Chromium 导出 A4 PDF 与 QA 截图。
5. 输出即梦提示词包，或用本机合成/云端生成。使用本机合成时，先锁语音及分段字幕，再渲染画面并抽帧。

直白稿本地成片使用黑底全屏双竖卡 MG 切镜、顶部价值标牌和底部字幕。封面支持 `portrait_depth` 人像前景压字模式，优先使用透明抠图，普通人像在本机有 `rembg` 时尝试抠图，缺少依赖会降级并写入中文警告。生产运行会生成通过同一 Rubric 文字门禁的 `publish_meta.md`，其中包含三平台文案、五个精准标签和低门槛置顶首评。

```bash
python3 -m pipeline.cli run \
  --brief examples/xueba_mistake_book.json \
  --video-mode product_direct --out-dir output/xueba_jimeng --backend jimeng_prompt_pack --export-pdf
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
