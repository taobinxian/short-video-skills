# AI 高转化短视频自动化生产流水线 v2.4

输入一份产品简报，得到六板块策略报告、双轮 Rubric、三套分秒脚本和可直接投用的七模块视频提示词。默认使用本地规则和 Python 标准库。

## 快速上手

在项目根目录执行。示例素材路径相对简报文件。缺图时，文本与提示词流程照常完成，清单会标明需要补图。

### 生产前必选：确认视频模式

Agent 在定稿脚本、合成 TTS 或渲染之前，必须确认用户当轮选择的生产模式。用户当轮尚未指定时，先展示这两项选择，等用户确认后再生产。

| 模式 | 时长与用途 |
| --- | --- |
| `story_contrast` | 75–100 秒故事 + 实拍对比，内置 80 秒八幕主推稿，另有两条 15 秒快测稿。适合个人 IP 在视频号、小红书和抖音起号。 |
| `product_direct` | 45 秒直白功能拆解，适合批量快测与投流。旧简报沿用原有分镜计划，错题本示例为 30／24／24 秒。 |

```bash
python3 -m pipeline.cli run --video-mode ask
```

`ask` 返回 `needs_mode_confirmation`、`available_video_modes` 和 `next_step`，退出码为 0。确认后传入 `--video-mode story_contrast` 或 `--video-mode product_direct`。CLI 兼容已有自动化，选项省略时先读简报的 `video_mode`，再回退到 `product_direct`。`--dry-run` 和 `run_summary.json` 都记录生效模式及可选模式。

```bash
python3 -m pipeline.cli run \
  --brief examples/xueba_mistake_book.json \
  --video-mode product_direct \
  --out-dir output/xueba_jimeng \
  --backend jimeng_prompt_pack --export-pdf
```

只有产品名和卖点时也可以直接运行。

```bash
python3 -m pipeline.cli run \
  --product-name '家用老抽' --category '厨房调味' \
  --selling-points '老抽给卤味上色' '瓶身带防滴漏瓶口' \
  --audience-hint '平时在家掌勺的人' \
  --video-mode product_direct \
  --out-dir output/kitchen
```

加 `--dry-run` 可预览规则评分和执行计划。该模式不会写文件、启动浏览器、调用 LLM、配音或提交云端任务。

## 五步流程

1. **核对简报**。读取产品名、类目、确认过的价格或使用机制、卖点、受众提示以及参考素材。竞品链接作为文本线索使用。
2. **制定策略**。拆五维卖点，区分主攻人群和次级人群，发现题材错配后优先回到真实使用动作。把功能转成买点，再排出六种母版与十种开头的 60 个组合。
3. **定稿与复评**。按确认模式生成主推稿和两条快测稿。检查首镜构图、受众场景买点对应、七模块真实感和文本合规。缺陷经补写后按原规则复评。
4. **交付报告与提示词**。HTML 支持查看矩阵组合、复制全文和单条提示词，并可打印。开启 `--export-pdf` 同时输出 A4 PDF、首屏和逐页质检图。即梦长稿按清单附上不超过 15 秒的分段提示词。
5. **生成与质检**。按需选即梦手动生成、本机合成或云端异步提交。本机先锁定语音和字幕时轴，再渲染 30fps 画面、双尺寸封面及每幕抽帧。

## v2 视觉与发布包装

直白稿在本地 30fps 成片中使用黑底全屏双竖卡 MG 切镜、顶部价值标牌和底部字幕，封面问号与感叹号统一为中文全角标点。故事主推片使用生活镜头慢推、红框实证、群聊滚屏、诊断浮卡和上下实拍对比。故事模式的本地字幕字号为 40px，底边距为 356px，群聊手机框与双行字幕间保留 78px。

生产运行会在输出目录生成 `publish_meta.md`。文件包含小红书、视频号、抖音文案、精准标签和置顶首评，并沿用 Rubric 的极限词、虚数与隐私门禁。该文件会登记到 `run_summary.json` 的 `artifacts`。

v2 的默认 `editorial` 封面仅在 3:4 尺寸使用 `object-position: 50% 38%`，减少摄影图底部留白，为错题本页眉和第 1 题保留更多空间。

需要人像前景压字封面时使用 `--cover-style portrait_depth --portrait-image <path>`。也可以在 JSON 简报中提供 `portrait_image` 或已抠好的 `portrait_cutout_image`。未安装 `rembg` 时会使用普通人像图并在摘要警告，不影响其他产物生成。

常见文件包括 `strategy_report.html`、`strategy_report.json`、`rubric.json`、`run_summary.json`，以及所选后端的文件。摘要列出本次产物、状态、警告与下一步指引。Rubric 复评未通过、依赖缺失或后端失败时，可能保留已生成的策略报告，CLI 返回非零退出码。

### 故事模式素材

用合成素材跑一次离线预览。示例中的时间线与实证画面用于演示排版和流程。

```bash
python3 -m pipeline.cli run \
  --brief examples/xueba_story_contrast.json --video-mode story_contrast \
  --out-dir output/xueba_story --dry-run
```

`story_hook_image`、`story_pain_image`、`story_build_image`、`story_payoff_image` 对应四个生活镜头，缺图时使用 `product_images`。用 `real_proof_image` 放原图，可选 `real_proof_closeup_image` 加一张特写。红框坐标分别填入 `real_proof_highlight_box` 和 `real_proof_closeup_box`，按原图填写 `[left_pct, top_pct, width_pct, height_pct]`。`real_chat_image` 接收群聊截图或操作记录，高度超过宽度 1.8 倍时按 30fps 分段滚屏，常规图片居中完整展示。`story_timestamps` 可填开场、搭工具、收尾三条标签。

传入真实聊天截图或家庭实物照片前，先做像素级脱敏。抹去真实姓名和真人头像，换成角色称呼与图标。真实家庭照片不得提交到公共代码库。

## 报告和本地视频依赖

本地规则、HTML 和即梦提示词包只需 Python 3.11+。PDF 和本地视频另需 Playwright Chromium，中文排版建议准备苹方或 Noto Sans CJK SC。若当前 Python 已安装 Playwright，可直接使用。

```bash
python3 -m pip install playwright
python3 -m playwright install chromium
```

如果系统 Python 由包管理器维护，可在项目虚拟环境中安装。安装 Poppler 后，报告的逐页 PNG 会从实际打印 PDF 渲染。缺少 Poppler 时，以 Chromium 输出分组的打印版截图。

本机成片另需 `ffmpeg`（libx264、AAC）和 `ffprobe`，可以先做完全离线的静音 QA。

```bash
python3 -m pipeline.cli run \
  --brief examples/xueba_mistake_book.json \
  --out-dir output/xueba_local \
  --backend local_jc_studio --tts silent
```

```bash
python3 -m pipeline.cli run \
  --brief examples/xueba_mistake_book.json \
  --out-dir output/xueba_portrait \
  --backend local_jc_studio --tts silent \
  --cover-style portrait_depth --portrait-image ./portrait.png
```

本机后端把选定的参考图做成轻推镜头，在 1080×1920、30fps 成片上配高对比字幕。素材缺失时会出现预览底板。每条成片都验证尺寸、帧率、时长、音轨和 15 MB 体积上限。封面为 1080×1440 和 1080×1920。静音模式保留 AAC 音轨，可用于离线检查字幕、构图和切镜。默认 `--tts auto` 优先用本机豆包 Seed-TTS 2.0，配音不可用或超出自然语速可容纳的分段时会用静音，并在摘要注明。指定 `--tts edge` 会尝试在线 Edge 配音，需要 `edge-tts` 或 `uvx`。

## 可选配置

凭证只放进进程环境或既有本机配音配置。启用视觉 LLM 前，先核对简报和人物参考图已获授权且完成脱敏。文本门禁检查已知敏感格式，照片中的人脸、校名、群聊以及证据来源需要在导入和发布前人工检查。

| 用途 | 环境变量与边界 |
| --- | --- |
| `--use-llm` | 设置 `LLM_BASE_URL`、`LLM_MODEL`，认证需要时再设置 `LLM_API_KEY`。URL 既可填 API 根路径，也可填完整的 `/chat/completions` 路径。仅人物参考图作为视觉输入，发送前检查格式和体积。服务失败或 JSON 不合约时回退本地规则。 |
| 豆包配音 | 默认读取 `~/.config/jc-video-studio/volc_speech.env`。可用 `VOLC_SPEECH_ENV_FILE` 指定文件，也可直接设置 `VOLC_SPEECH_API_KEY` 和 `VOLC_SPEECH_HOST`。默认音色为 `zh_male_m191_uranus_bigtts`，使用 `seed-tts-2.0`。使用复刻音色时，在进程环境中显式设置 `VOLC_SPEECH_SPEAKER_ID=S_…`，请求自动切到 `seed-icl-2.0`。 |
| `ark_seedance` | 设置 `ARK_API_KEY` 与 `ARK_VIDEO_MODEL`，模型须支持 9:16、15 秒；可选 `ARK_BASE_URL`。向火山方舟生成任务接口提交文本提示词，30 秒稿拆两段。 |
| `kling` | 设置 `KLING_ACCESS_KEY` 与 `KLING_SECRET_KEY`；可选 `KLING_VIDEO_MODEL` 和 `KLING_BASE_URL`。以短期 HS256 JWT 调用文生视频接口，按 5/10 秒分段，后期按原稿配音。 |

显式选择云端后端并配置凭证后会提交可能计费的请求。云端凭本地任务清单中的任务 ID 到服务商后台查询和下载。使用相同目录重跑时，内容相同且已有任务 ID 的片段会复用。请求失败且未收到任务 ID 时，先检查服务商后台再重跑。即梦手工流程完全可离线生成所需的文本和素材清单。

## 定向测试

```bash
python3 -m unittest discover -s tests -v
```
