---
name: jc-video-studio
description: 为「JC聊AI」制作或微调多画幅（16:9 代码动效 / 4:3 杂志分章 / 9:16 竖屏）短视频成片与双尺寸封面，内置 HyperFrames + 离线 GSAP 全 30fps 代码动效、HeyGen Digital Twin（默认 avatar_iv 比 avatar_v 省约 30%–80% 积分）真视频数字人、Apple M4 CoreML 局部前景抠像、HeyGen ElevenLabs 去念稿聊天体克隆配音（含编程多音字防呆）与硬件加速出片标准。 Build or revise 16:9 / 4:3 / 9:16 narrated shorts, HyperFrames+GSAP kinetic motion videos, Digital Twin composites, and covers.
---

# JC聊AI 短视频工作台

> **强制前置门禁与时效约束（含已有工程增量重配与改画面）**：每次进入语音合成（Edge/火山/MiniMax/声音克隆）、视觉改版或 MP4 成片渲染前，**必须先读取并执行 `eval-prompt-loop` 技能**，在当前会话内 30 秒内完成精简 2 轮 Rubric 评分（钩子与节奏、视觉呈现与非 PPT 信息量、配音气口与音画同步、合规脱敏），低于 4/5 的维度先修订分镜或文案再渲染，并在交付时附 3 行评分摘要。同时严格控制产出耗时：返修仅重渲受影响的幕并做增量拼接（禁全量重复渲染），自动返修最多 1 轮且只修 P0 硬伤，直出体积控制在 15 MB 以内确保 IM 一次传通，单次产出控制在 3–5 分钟内。

适用于 Antigravity、Codex 和 Claude Code。命令从本技能目录执行，项目素材可以放在任意工作目录。需要 Python 3.11+、Playwright Chromium、含 libx264/AAC 的 FFmpeg 和 ffprobe。默认网络配音使用 uvx。缺 Playwright 时用当前 Python 环境运行 “python3 -m pip install playwright” 和 “python3 -m playwright install chromium”。

## 1. 定题，写给人听

- **默认联动 `eval-prompt-loop` 评测闭环（发配音与渲染前必过）**：每次生成口播短视频、配音/语音（TTS）或分镜方案时，先自动拉起 `eval-prompt-loop` 技能对口播稿、停顿气口、幕序约束（先锁口播与停顿、再配音定轴、最后对齐信息图/B-Roll 动效，严禁倒置导致音画错位）和平台合规做 Rubric 打分与提示词补齐，确认短板维度修正后再调用配音和视频渲染。

- **work ·《JC 的 AI 工作实录》**。讲一线真实跑通的 AI 工作法、节省的重复劳动和具体限制。用实际流程、公开数据或经过人工脱敏确认的材料支持结论。
- **family ·《JC 的 AI 养娃实录》**。讲家庭里哪一步费劲、家长做了什么、孩子怎么参与。孩子一律用大宝、二宝等代称。正脸、真名、校名、班级、住址、可定位背景以及作业上的身份信息都要排除。
- S0 密钥、口令、服务器真实地址一律禁读、禁写、禁传。S1 主业材料只有在本人确认脱敏后才可跨流使用。检查口播、字幕、卡片、素材、界面截屏和视频每个画面。将脱敏做在选择素材时，上传云端前再次检查。
- 钩子用一句真实发生的麻烦切入。接着给一个旧做法与新做法的对比、一组具体步骤、一条可证实的数字或结论。最后留一句可复述的话或一个今晚能做的小动作。用第一人称、短句和生活里的动词，读出声后删掉自我介绍式铺垫、营销腔和空泛结论。单幕只说一个意思。没有实测依据就不写省时比例或准确率。
- 面向平台的布置以模板安全区为准。数字人或真人素材提前把人脸放在中间偏上，留出左下角信息卡、底部字幕和右侧平台按钮的位置。

## 2. 选择制作档位与配音

| 档位 | 做法 |
|---|---|
| 零成本信息图 | 全程用动态信息图，选填本人授权的本地照片作为头像。缺头像时开场显示 JC 徽章。默认用免费 Edge 在线配音，也可直接提供本地录音。 |
| 数字人混剪 | 首尾分镜提供本地 MP4 的 “clipPath”，中间继续用信息图。视频会中心裁切或放大到竖屏，过长截断，过短以最后一帧补齐。透明包装保留角标、进度、左下信息卡和字幕。成片统一使用项目旁白，素材的原始声音可导出成 “audioPath” 配音以保留口型对齐。 |

配音通过根节点或每幕的 “tts.provider” 选择。密码和令牌通过当前进程环境注入，可从本地密钥管理器加载。脚本和项目 JSON 中只放配置名和素材路径。

| 服务 | 配置 |
|---|---|
| “edge” | 默认 “zh-CN-YunxiNeural”。“tts.voice” 可覆盖，“tts.rate” 如 “+5%” 或 “0%”。调用 “uvx --from edge-tts edge-tts”，将脱敏后的口播发送到 Edge。 |
| “volcengine” | 设置 “VOLC_TTS_APPID”、 “VOLC_TTS_TOKEN”、 “VOLC_TTS_CLUSTER”、 “VOLC_TTS_VOICE_TYPE”。使用开通对应集群的应用和已授权的声音复刻音色，走火山 TTS v1。 |
| “minimax” | 设置 “MINIMAX_API_KEY”、 “MINIMAX_GROUP_ID”、 “MINIMAX_VOICE_ID”。默认中国区，国际账户另设 “MINIMAX_REGION=global”。填入已授权的复刻音色 ID。 |
| “custom_audio” | 每幕填本地 “audioPath”。统一进行保守静音清理、去低频冲击、15 ms 淡入淡出、增益平滑与峰值限幅。对已对口型的素材，检查清理后的旁白和视频是否同步，必要时用 “clipStart” 微调。 |

已有数字人 MP4 时，填 “clipPath” 即可混剪。其他数字人连接器可调用 “scripts/digital_human_provider.py” 的 “generate_clip(ClipRequest, adapter=…)”，由适配器返回本地 MP4。

| 数字人服务 | 凭证变量 |
|---|---|
| 即梦 OmniHuman “omnihuman” | “VOLC_OMNIHUMAN_ACCESS_KEY”、 “VOLC_OMNIHUMAN_SECRET_KEY” |
| 可灵 “keling” | “KLING_ACCESS_KEY”、 “KLING_SECRET_KEY” |
| HeyGen “heygen” | “HEYGEN_API_KEY” |

即梦 OmniHuman 1.5 从 “~/.config/jc-video-studio/volc_omnihuman.env” 读取 “KEY=VALUE” 配置，进程环境变量优先。使用公网可读的 HTTPS 图片和音频，或设置 “VOLC_OMNIHUMAN_UPLOAD_CMD”（支持 “{path}”“{filename}”）。上传命令直接执行，把公网 URL 写到标准输出。若命令成功且标准输出为空，可用 “VOLC_OMNIHUMAN_PUBLIC_BASE_URL” 拼接文件名。

~~~sh
python3 scripts/omnihuman_cli.py --image-url https://media.example.com/avatar.png \
  --audio-url https://media.example.com/voice.wav --out /tmp/omnihuman.mp4 --dry-run
~~~

预检会输出脱敏配置和请求体预览。正式生成时移除 “--dry-run”，本地素材可用 “--image”“--audio”。构建分镜可设置 “clipProvider”: “omnihuman” 并选填 “clipImageUrl”“clipAudioUrl”“clipPrompt”。缺少素材 URL 时上传本幕或项目头像以及本幕生成的配音。成片仍使用项目旁白，指定 “clipAudioUrl” 时应与本幕旁白一致。构建器会复用 “work/clips/{scene_id}_omnihuman.mp4”。更新该幕的数字人素材或提示词后，删除对应缓存即可重新生成。

## 2.5 视听质感、配音与出片硬标准（去 PPT 感 & 去 AI 句尾重读）

1. **画面去 PPT 化与质感一致（1080×1920 @ 30fps）**：
   - **0 秒即高反差主体画面**：禁止静态文字卡片/PPT 风格开场；优先「真人/数字人首尾出镜建立获客 IP 信任 + 中段动态产品交互」；无出镜底片时，采用统一色调 35mm 纪实推拉运镜（Ken Burns）+ 30fps 高保真动态手机/界面交互演示替代文字要点卡。
   - **画面贴合事实与素材一致**：开场与关键证据画面必须与文案事实严丝合缝（如讲“抄满两大本错题”须呈现贴满索引贴、密密麻麻算式草图的厚本，禁空纸孤零零双红叉）；画质模糊或构图杂乱的低质随手拍不得硬塞进精修镜头拉低整体质感；AI 生成纪实图**严禁在角标中误标「实拍」**，并通过浅景深或数学算式/几何线框规避清晰 AI 乱码汉字。
   - **封面高点击率硬红线（小红书 3:4 / 微信图文 / 视频号 9:16 通用）**：封面必须通过 **「175px 手机双列缩略图 0.5 秒一眼读完」** 检验——**绝对禁止用深黑蓝科技 HUD 渐变、细网格、发光圆球、英文装饰眉标、复杂全景架构图或满屏小字/长页脚抬头当首图**（极易被判成 AI 卖课广告导致点击率跌破 4%）；只使用「真实场景/软件界面实拍 + 粗体大字中文痛点主标」「浅色/米白大字报」或「真人出镜」三种高点击形态，复杂架构图仅放内页拉收藏。
   - **字幕与安全区硬线**：顶部留白 ≥ 150px、右侧互动区留白 ≥ 125px、底部留白 ≥ 320px；字幕叠层必须用严格半开区间 `gte(t,st)*lt(t,en)` 杜绝切换瞬间叠字重影；浅色/白纸画面必须加高对比暗色半透明字幕胶囊（2 行内不劈词）。
2. **配音去 AI 句尾重读铁律**：
   - **引擎选型**：优先使用 **豆包 2.0 语义叙事引擎**（`seed-tts-2.0` 原生叙事男声如 `zh_male_m191_uranus_bigtts`，或基于带情绪底音训练的 `seed-icl-2.0` 整段连贯叙事）；**严禁使用 MegaTTS 1.0 + `emotion=excited` + 大量感叹号 `！` 拆碎短句硬拉情绪**（必产生“每句最后一个字重音强调”的机械 AI 腔）。
   - **顺序与声学规范**：严格遵循 `定稿裁字（60–75s）→ 锁配音精确时长并快速听审 → 按配音毫秒级对齐画面与字幕 → BGM 混音（-16 LUFS，配乐约 0.075，首尾淡入淡出）`。
3. **增量返修与双版本交付**：
   - 局部改稿或换图只重渲受影响的幕并直接流拷贝拼接，自动返修最多 1 轮且只拦 P0 硬伤（错字、严重穿帮、叠字重影、隐私泄露）；
   - 同步输出 **≤ 15 MB 飞书/IM 速览版**（`crf 23–24, maxrate 1650k, +faststart`，保证一次传通）与 **高码率平台发布母片**（`crf 18–20`，供抖音/视频号/小红书上传抗二次压缩）。
4. **真机外框、红框标注与滚屏防穿帮铁律**：
   - **杜绝“手机套手机”**：仅对长竖屏原始聊天长图（`height > width * 1.8`）套外层黑色手机框并做 30fps 滚屏；常规比例且自带设备框/背景的图严禁再套第二层手机框，直接用单层大圆角卡片铺满展示。
   - **防边框切字与浮卡露字**：滚屏手机底框与底部字幕须保持 `>= 50px` 间距，屏内底边必须叠约 `80–95px` 平滑底色淡出遮罩（`bot-fade`），浮卡区后方叠磨砂渐变遮罩（`screen-scrim`），杜绝半截文字贴边穿帮。
   - **红框坐标与卡片铺满**：未配置实测百分比坐标时严禁硬画兜底红框，卡片图片一律 `object-fit: cover` 铺满去白边；仅对已完成像素坐标校准的横向原图使用 `width: 100%; height: auto` 叠红框。
   - **豆包 2.0 路由、字幕中轴与宿主实渲分工**：`X-Api-Resource-Id: seed-tts-2.0` 仅传原生音色（如 `zh_male_m191_uranus_bigtts`），`S_*` 声音复刻 ID 须显式走 `seed-icl-2.0`；字幕外框与卡片/顶标/CTA 统一对齐安全区中轴（`x = 520px`）；Codex 沙盒禁 Chromium 实渲，编码完成后由宿主机直接实渲并做 `ffprobe` 校验直出（仅在用户明确要求或涉家庭实拍脱敏核验时才按需抽帧看图）。

## 2.6 多画幅代码动效标准、数字人真实感铁律与精简出片闭环（2026-12-16 升级定型）

彻底淘汰「9:16 顶对齐 40 字白卡 + 右上蓝灰环静态圆头 + 5 分钟拖沓念稿」旧范式，并升级支持 **HyperFrames + GSAP 代码动效管线**，统一执行以下五条硬标准：

1. **三类自适应画幅模式（按题材选用，不生搬硬套）**：
   - **路线 A（方法论深度精讲 · `1440×1080` 4:3 @ 30fps，2～3 分钟）**：报刊杂志骨架（顶部细黑线章标 `00→04` + 分章莫兰迪浅纸色 + 至少 1 帧纯炭黑 `#121418` 高反差金句 + 自绘高清 UI/统一画风角色 + 左下 `5.5%` 极简纯白细边全程真口型圆框 + 结尾 10–15 秒全屏收尾）。
   - **路线 B（强人格展示 / 观点钩子 / 工程实录 · `1920×1080` 16:9 @ 30fps，1.5～2 分钟）**：正文零“角落小圆头”，采用 **全屏实景 + 占画高 ~70% 大号竖屏人框（可左右换边防疲劳）+ 纯动效/实拍证据** 三态切换；内页可按题材选用暖浅纸感或深炭黑 `#0D0D0F` + 单一高饱和强调色 + 底部细进度条（封面仍严守小红书避暗黑科技红线）。
   - **路线 C（单点工具/技巧快打 · `1920×1080` 16:9 @ 30fps，45～75 秒）**：暖米白纸感画布 + 炭黑主字 + 单一暖橙强调色；人物不抠图，装入细白边微倾悬浮画框随语义换位，讲真实界面时人物退场做全屏推镜指读。
2. **四条泛化代码动效原则（HyperFrames + GSAP / Playwright 通用，不照搬他人固定动作）**：
   - **一屏一视觉隐喻（45%–60% 留白）**：严禁在一屏堆三段式文字卡；每镜只传达一个动作或对照，并优先使用真实工程资产（真实终端、代码 diff、表格、真实页面截图）替代装饰文字卡。
   - **景深分层重音（局部抠像、克制点缀）**：仅在 2–3 处重音爆点做 1.5–2.5 秒前景抠像（如 `hyperframes remove-background`）叠加背后大字或实拍拉幕，其余 95% 时间直接保留原实景底片，绝不换成假棚拍背景。
   - **踩词动态反馈 + 短促拟音**：用离线 `mlx_whisper` 字级时间戳反查关键词毫秒点（`at(keyword)`），将高亮、展开、推镜、划改、状态切换与微音效同时对齐到重音字帧，配合非线性缓动（如 GSAP `power3.out` / `back.out`）杜绝 PPT 僵硬淡入。
   - **数字全部动态化**：核心数据一律做动态变化（递增计数、进度扫过、对比增长、翻牌/删减归零），杜绝静态死数字。
3. **数字人真实感铁律与自然实景底片标准**：
   - **严禁使用 HeyGen 单图驱动（`type: "image"`）及中段静态照片假冒数字人**（实测肩颈焊死一眼假且贵 2.4 倍）。
   - **人物来源只认两种**：① **真人实拍原片**（0 积分天花板）；② **用 1–2 分钟真视频训练的 HeyGen `digital_twin`**（`type: "avatar"`，约 `8.5 积分/分钟` 全程真口型）。
   - **拍摄背景自然真实即可（不强求素白墙、不强求领夹麦）**：优先自然光有景深的真实书房/工位（无隐私杂物）、胸上中近景平视镜头、配活跃自然胸前手势与清晰收音；克隆/配音语速默认 **`1.15x ~ 1.25x`** 紧凑利落，消除慢朗诵腔。
4. **去念稿聊天体脚本 + 配音稿/字幕严格双轨分离 + 编程多音字防呆**：
   - **彻底去书面念稿味**：严禁「第一/第二/第三」书面排比 PPT 句式；口播统一写成像工位上跟同事聊天（自问自答、停顿反问、自然反应词「结果呢 / 你猜怎么着 / 这就跟…一样」）。
   - **默认首选配音引擎（盲测优胜）**：优先使用 HeyGen 真视频数字人自带克隆音走 **`--engine elevenlabs --language zh --speed 1.15`**（收尾 `1.12`），最自然、零播音腔且仅约 `1–2 积分/分钟`；豆包 2.0 `seed-icl-2.0`（`speech_rate=18`）作零积分备用。
   - **多音字防呆与双轨分离**：音频配音稿必须规避中文编程多音字与符号误读（如 **`一行` → 写 `一航`** 防读成 `yī xíng`、`几行` → `几航`、`0.00` → `零点零零`、`1.5` → `一点五`）；屏幕展示字幕必须精校为标准符号与字词（`一行`、`0.00`、`1.5`、`AGENTS.md`），严禁拿 TTS 读音稿直接上屏。
   - 用本机离线 `mlx_whisper` 对齐毫秒起止；字幕严守 **单行 4–14 字、彻底去标点、中英文加空格、高对比暗胶囊纯白字（可选单处关键词高亮）**。
5. **精简高效出片闭环（代码前置防撞，免强制多轮抽帧）**：
   - **① 脚本两轮门禁**：先过 `eval-prompt-loop` 精简 2 轮 Rubric 打分（全部维度 ≥ 4/5），压缩在 1.5–3 分钟。
   - **② 锁音定轴**：合成豆包 2.0 配音 + 离线 `mlx_whisper` 生成字级 `timeline.json`。
   - **③ 代码级防撞护栏 + 动效渲染**：在 HTML/CSS/GSAP 或渲染脚本中直接硬约束 4 条防撞红线（**叠层按时退场 / 严禁侵入底部字幕安全区 / 画面标语不整句重复字幕原文 / 卡片不遮挡核心图表**），优先使用本机已装好的 **`hyperframes`（v0.10.46）+ 离线 `templates/gsap.min.js`**（配合 `hyperframes check --json` 纯程序化自动校验布局重叠与对比度，0 额外看图耗时；局部 1.5–2.5s 背后大字用 `hyperframes remove-background` 走 CoreML 抠像）或 Playwright + FFmpeg 30fps 合成（静态遮罩 PNG 必加 `-loop 1 -framerate 30`）；按精确时长嵌入真人/真视频数字人（付费调用前确认口播与方案，不浪费积分）。
   - **④ 声学混音与轻校验直出**：混入 BGM 与微音效并归一化至 `-16 LUFS`，用 `ffprobe` 核实分辨率、帧率、总时长与音轨后，同步输出高清母片与 ≤15 MB 飞书版直接交付；**不再强制执行成片后多帧抽取与子代理看图循环**（仅在本人主动要求排查画面异常或涉家庭实拍隐私脱敏时按需抽帧检查）。

## 2.7 HyperFrames + GSAP + Digital Twin 黄金最优全链路铁律（2026-12-17 实测定型）

> 完整命令、参数与排错细节见本技能 [references/hyperframes_pipeline_guide.md](references/hyperframes_pipeline_guide.md)，每次启动 16:9 / 4:3 代码动效工程前必读。

1. **底片与 Digital Twin 训练**：拍底片务必 **16:9 横屏 1080p 30fps、关闭 iPhone HDR（直出 8-bit Rec.709 SDR）、眼平平视拍至胸口下方**；上传前 FFmpeg 烤正 `rotation=-180`、掐头去尾并控在 **< 200 MB**；清代理直连 `~/.local/bin/heygen`，复用已 `consent_status: "accepted"` 的本人分组直传 S3（`asset complete create <id> -d '{}'` 必填 `-d '{}'`），免重录授权视频。
2. **去念稿配音 + `avatar_iv` 省积分并行**：默认采用 **HeyGen 数字人克隆音 `--engine elevenlabs --language zh --speed 1.15`** 合成聊天体口播（含编程多音字替换如 `一行→一航`）；**音频直传 `.m4a` 严禁转 `.mp3`**（本机 FFmpeg 无 `libmp3lame`）。真视频 `digital_twin` **默认首选 `engine: {"type": "avatar_iv"}`**（实账校准：`720p` 约 `~8.5 积分/分钟`，`1080p` 约 `~30–34 积分/分钟`，仍比 `1080p avatar_v` 的 `~48 积分/分钟` 省约 30%；仅重要对外旗舰片获批预算才切 `avatar_v`），> 60 秒拆 2 路并行生成并严格落盘复用缓存（0 重复扣积分）。
3. **本地 CoreML 局部抠像路线**：本机 FFmpeg **无 `libvpx-vp9`**，`hyperframes remove-background` **严禁输出 `.webm`**，一律只对 2–3 处 2 秒「背后大字」短片输出无损透明 **ProRes 4444 `.mov`**（走 M4 CoreML），并在最终 FFmpeg 阶段按 `crop=1920:920:0:0`（避开底部字幕安全区）直接叠加。
4. **方案 A（全 30fps HyperFrames + GSAP）零报错与硬件封装硬规**：
   - 经 4 套渲染架构对比定型为 **方案 A（全 30fps HyperFrames + 离线 `templates/gsap.min.js`，拒绝牺牲动效丝滑度的低帧稀疏采样或硬切 PNG）**，`hyperframes.json` 置 `autoProxy: false`；
   - `<video class="clip" data-start=...>` **严禁嵌套在带 `data-start` 的外层容器内**；
   - 被 GSAP 驱动的元素 **CSS 禁写初始 `transform:`**（统一用 `gsap.set(...)` 初始化，视频居中用 Flex），位移只用 GPU `x/y` 禁动画 `left/top`；
   - **严禁在 1080p `<video>` 上叠 `backdrop-filter: blur()`**（防 Chromium 退化软渲导致超时），改用 `rgba(17,21,29,0.93)` 高对比实底卡；
   - 渲染前跑 `hyperframes lint --json` 确认为 `0 error`，渲染固定开 **`--workers 8 -q standard`**（Apple M4 10 核命中帧缓存约 10–13 分钟），最终封装与飞书压缩统一使用 Apple Silicon 硬件编码 **`-c:v h264_videotoolbox`**；工程拆为 4 个幂等脚本确保任意节点中断均可秒级断点续跑，**严禁在 IM 无头模式下把 CoreML 抠像（~7 min）或 HeyGen 云端等待与全片 HyperFrames 渲染串在同一轮**（防撞 20 分钟桥接硬超时）。

## 3. 准备项目配置

从 [EP01 样例](examples/sample_family_ep01.json) 复制项目。素材的相对路径以项目 JSON 所在目录为基准。根节点填写 “theme”、“episode”、“cover” 和 “scenes”。封面用 “cover.title” 和可选 “cover.subtitle”、“cover.avatarPath”，标题可用换行符安排节奏。“avatarPath” 也可写在根节点或某幕。

每幕至少填写唯一 “id”、“layout”、“title” 和口播 “text”。屏幕字幕默认等于 “text”，可用 “subtitle” 微调字词。字幕按标点切分，每行最多 14 字，每屏最多两行，按配音时长分配。选填 “subtitleLeadSec” 延后字幕出现，“qaFrac” 指定抽帧在幕内的比例。字幕时间是按文本权重估算的，精细对口型时应回看成片。可用 “gapSec” 和 “tailSec” 调整幕间停顿和收尾留白。

| “layout” | 必填和选填字段 |
|---|---|
| “hook” | “detail” 痛点副标题，选填 “avatarPath” |
| “compare” | “items” 两项，按旧做法、新做法排列 |
| “steps” | “items” 三至四项 |
| “stat” | “value” 核心短数字或结论，“items” 两至三项解释 |
| “checklist” | “items” 两至五项，选填 “tag” 短标签 |
| “cta” | “detail” 温和的收藏、关注或上手提示 |

“items” 每项包含短 “label” 和可选 “text”。混剪时可通过 “subtitleNote” 设置左下信息卡的短备注，通过 “clipStart” 从素材指定秒数开始。优先用短标题和短标签，卡片填入最能复述的信息。

## 4. 构建和修改

预检时在下面命令后加 “--dry-run”。它解析项目与路径，输出含数字人配置状态的 JSON 计划，且不写文件。正式构建会输出每幕配音与时间轴、H.264/AAC +faststart 成片、每幕一张成片抽帧和两张封面。

~~~sh
python3 scripts/build_short_video.py \
  --project-json examples/sample_family_ep01.json \
  --out-mp4 /tmp/jc-ep01/sample_ep01.mp4 \
  --work-dir /tmp/jc-ep01/work \
  --qa-dir /tmp/jc-ep01/qa \
  --cover-dir /tmp/jc-ep01/covers
~~~

“--rate” 可覆盖项目默认配音语速。“--fps” 默认 20，“--crf” 默认 21。“--bgm” 接收本地有授权的音乐，配合 “--bgm-volume” 使用，默认 0.08。配乐自动循环至旁白结束。可加 “--verify-asr”，通过 “uv run --with mlx-whisper” 使用已缓存的 “mlx-community/whisper-large-v3-turbo” 逐幕回听，输出 “work/asr_qa.json”。需事先缓存 Python 3.12、mlx-whisper 及模型。可按需设置 “JC_ASR_PYTHON” 或 “JC_ASR_MODEL”。ASR 报告列出识别差异，中文繁简、数字和专名差异由审稿人判断。

根据用户反馈修改项目 JSON，再执行同一条构建命令并加 “--reuse-audio-dir /tmp/jc-ep01/work/audio”。保留旧目录中生成的 WAV 与同名 JSON。更换标题、卡片、字幕、头像、封面或配乐会命中经过校验的配音缓存；修改口播、音色或本地录音只重做受影响的幕。检查输出 JSON 中的 “reusedAudio”。

## 5. 轻校验与交付（免强制抽帧循环）

1. 构建后用 `ffprobe` 核对分辨率、帧率、总时长、音轨响度（`-16 LUFS`）、编码与封面规格；**默认不再执行成片后强制抽帧与子代理看图循环**（改为在代码/模板层直接锁定安全区、退场时机与不重复字幕）。仅在用户明确要求视觉排查，或涉及家庭真实照片/作业隐私脱敏核验时，才按需抽帧检查。
2. 交付高清母片、≤15 MB 飞书速览版、双尺寸封面（按需）及构建摘要（时长、编码、码率与 3 行 Rubric 评分摘要），做过 ASR 对齐时另附时间轴路径。

