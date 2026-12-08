---
name: jc-video-studio
description: 为「JC聊AI」制作或微调 9:16 短视频成片与双尺寸封面（适用抖音、视频号、小红书），内置获客型短视频 30fps 纪实动态交互、去 PPT 化视听标准、豆包 2.0 去 AI 腔叙事配音规范、安全区与双码率增量出片标准。 Build or revise vertical narrated shorts, documentary/UI composites, talking-head composites, and covers.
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
   - **豆包 2.0 路由、字幕中轴与宿主实渲分工**：`X-Api-Resource-Id: seed-tts-2.0` 仅传原生音色（如 `zh_male_m191_uranus_bigtts`），`S_*` 声音复刻 ID 须显式走 `seed-icl-2.0`；字幕外框与卡片/顶标/CTA 统一对齐安全区中轴（`x = 520px`）；Codex 沙盒禁 Chromium 实渲，编码与单测由 Codex 完成后，必须由宿主机跑真实渲染并委派只读子代理看图复检。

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

## 5. 独立看图与交付

1. 构建后核对尺寸、时长、编码、QA 文件数量和封面规格。必须委派一个有看图能力的只读子 Agent 打开每张 “qa_<scene_id>.jpg” 和两张封面，按帧和具体区域报告问题。给它绝对路径和验收条件，禁止它改文件或重新渲染。当前 Agent 平台缺少独立看图子 Agent 时，由主协调者委派，状态标记为“待独立视觉验收”。
2. 逐张检查字是否可读、字幕是否完整且不压卡片、顶部至少空 150px、右侧至少空 125px、底部至少空 320px、对比强度、双封面裁切（且两张封面均满足 175px 小图 0.5 秒可读、无暗黑 SaaS 模板广告味与小字堆砌）、混剪里的脸和信息卡是否相互遮挡，以及是否出现敏感信息。听首字、幕间、尾字、配乐音量和混剪口型。验收有问题时，按反馈修改并重新提交受影响的 QA 帧和封面。
3. 交付 MP4、每张 QA 帧、9:16 封面（1080×1920）、3:4 封面（1080×1440）和构建摘要。附上时长、编码、实际视觉验收状态，做过 ASR 时另附报告路径。

