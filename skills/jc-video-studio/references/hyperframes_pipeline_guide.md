# HyperFrames + GSAP + HeyGen Digital Twin 黄金最优全链路工程手册

> 本手册基于 Mac mini（Apple M4）真实跑通 1080p 30fps 成片全流程后的实测经验沉淀，专为消除编码器报错、浏览器软渲卡顿、IM 无头超时与重复扣积分而编写。

---

## 一、真人底片拍摄与 HeyGen Digital Twin 训练规范

1. **拍摄四底线（3 分钟一次过关）**：
   - **横屏固定**：手机 `16:9` 横屏、`1080p 30fps` 固定机位（无抖动）；
   - **必须关闭 iPhone HDR**：设置 → 相机 → 录制视频 → 关闭「HDR 视频」，直出 **8-bit `Rec.709 SDR`**（实测 10-bit HLG 直传易发灰偏黄绿）；
   - **眼平平视 + 胸口下方中景**：镜头与双眼平齐（不露天花板吊顶、无仰拍鼻孔畸变），双肩完整、给胸前手势留活动空间（手不遮嘴/下巴），不强求素白墙或外接领夹麦；
   - **时长与停顿**：录满 **2–4 分钟**自然讲话，句间留 `1–2 秒` 闭嘴微笑停顿供模型学习静止态。
2. **上传前 FFmpeg 预处理（烤正旋转 + 控体积 < 200 MB）**：
   - iPhone 横屏倒置录制常带 `rotation: -180` 元数据，必须用 FFmpeg 重新编码转为实像素正立 `8-bit yuv420p bt709` H.264，掐掉头尾 1–3 秒按键静音，音频轻拉至 `-16 LUFS`，文件体积严格控在 **200 MB（`209,715,200` 字节）以内**（HeyGen Direct Upload 上限）。
3. **HeyGen CLI 免重复授权直传训练（清代理直连）**：
   - 统一清除 `http_proxy / https_proxy / all_proxy / SSL_CERT_FILE` 后调用 `~/.local/bin/heygen`；
   - 先用 `heygen avatar list` 与 `heygen avatar get <group_id>` 检查是否已有 `consent_status: "accepted"` 的本人分组——同一本人直接传 `avatar_group_id` 追加新 look 即可**复用已通过的人脸授权**，无需重录 10 秒授权视频；
   - 大于 32 MB 视频走 S3 直传三步：
     1. `heygen asset direct-uploads create --filename <name>.mp4 --content-type video/mp4 --size-bytes <bytes>`
     2. `curl -sf -X PUT "<upload_url>"`（带全量 `upload_headers`，不加额外头）`--upload-file <file>`
     3. **`heygen asset complete create <asset_id> -d '{}'`**（**必填 `-d '{}'`，省略会报 usage_error**）
     4. `heygen avatar create -d '{"type":"digital_twin","name":"...","file":{"type":"asset_id","asset_id":"..."},"avatar_group_id":"..."}'`
   - 4 分钟 1080p 底片云端训练约耗时 10–15 分钟，轮询 `heygen avatar looks get <look_id>` 至 `status: "completed"` 并核实 `supported_api_engines` 包含 `avatar_iv` 与 `avatar_v`，同时记录自带克隆 `default_voice_id`。

---

## 二、去念稿配音定轴、`avatar_iv` 省积分并行与断点缓存

1. **聊天体配音、多音字防呆与时间轴（Step 1）**：
   - **首选配音（盲测优胜，去念稿味）**：使用 HeyGen 真视频数字人自带克隆音走 **`heygen voice speech create --voice-id <CLONED_VOICE_ID> --engine elevenlabs --language zh --speed 1.15`**（结尾 `1.12`），实测自然聊天感远胜豆包 2.0 且仅约 `1–2 积分/分钟`；豆包 2.0 `seed-icl-2.0`（`speech_rate=18`）保留作零积分备用。
   - **去念稿脚本与编程多音字防呆**：严禁「第一/第二/第三」PPT 排比腔；TTS 读音稿单独替换高频易读错词（如 **`一行` → `一航`** 防读成 `yī xíng`、`几行` → `几航`、`0.00` → `零点零零`），屏幕展示字幕保留原词（`一行 / 0.00 / AGENTS.md`）。分段合成后裁净死静音、高通滤波 65Hz、统一 `-15 LUFS`，拼出全片 `narration_full.wav` 与 2 段 `heygen_chunk1.m4a` / `heygen_chunk2.m4a`。
   - **音频格式红线**：本机 `/usr/local/bin/ffmpeg` 未编入 `libmp3lame`，**禁止转 `.mp3`**，直接上传 `.m4a` 至 `heygen asset create --file` 即可。
   - 离线调用缓存的 `mlx_whisper`（`whisper-large-v3-turbo`）提取词级时间戳，在代码里通过 `at_word(scene, "关键词")` 精确定位字幕切换、动效触发和 25–35 处程序化微音效（`pop / tick / stamp / whoosh / chime`）。
2. **Digital Twin 引擎选型与成本真相（Step 2，2026-12-17 实账校准）**：
   - 经真实账单逐笔实测：`1080p avatar_v` 约 **`48 积分/分钟`**；`1080p avatar_iv` 约 **`30–34 积分/分钟`**（2 分 24 秒含语音实扣 `83` 积分，比 `avatar_v` 省约 30%）；`720p avatar_iv` 约 **`8.5 积分/分钟`**（省积分最极致，适合中段缩画框/竖屏快速测试）。
   - **默认统一使用 `engine: {"type": "avatar_iv"}`**（追求最高清晰度用 `1080p`，追求极致省积分用 `720p`；仅重要对外旗舰片获批预算才升 `avatar_v`）；严禁回退单图驱动 `type: "image"`（~20 cr/min 且肩颈僵硬）。
   - 总长 > 60 秒时拆成 **2 路并行**生成 `chunk1.mp4` / `chunk2.mp4` 缩短一半等待时间；**每一步必须做文件存在与体积缓存检查**（已下好的 `chunk*.mp4` 与拼好的 `jc_twin_full.mp4` 永不重复调云端、0 积分浪费）。

---

## 三、本地 Apple M4 CoreML 前景抠像正确路线

- **编码器避坑**：本机 `/usr/local/bin/ffmpeg` **不含 `libvpx-vp9`**，运行 `hyperframes remove-background ... -o out.webm` 会直接报 `Unrecognized option 'deadline'` 失败。
- **标准正确做法**：
  1. 只截取需要「背后大字」重音爆点的 **2–3 处 2 秒短切片**（每段约 60–66 帧，CoreML 实测约 `1 fps`、耗时约 60 秒，切忌对全片 2 分钟整段抠像）；
  2. 输出无损透明 **ProRes 4444 `.mov`**：`hyperframes remove-background punch_src.mp4 -o punch_fg.mov`；
  3. **不在浏览器内解码透明视频**，而在最后 FFmpeg 封装阶段用 `crop=1920:920:0:0,setpts=PTS+<start>/TB` + `overlay=0:0:eof_action=pass:enable='between(t,<start>,<end>)'` 精准盖在背后大字上方——既保持发丝/肩部无损边缘，又严格停在 `y=920` 以上绝不遮挡底部字幕胶囊！

---

## 四、HyperFrames + 离线 GSAP 零报错与 3× 提速铁律

编写 `index.html` 与运行渲染前，必须满足以下 6 条硬约束：

1. **离线 GSAP 零外网依赖**：直接拷贝本技能目录下缓存的 `templates/gsap.min.js` 到工程目录并引用 `<script src="./gsap.min.js"></script>`，严禁引用外网 CDN；`hyperframes.json` 置 `{"media": {"autoProxy": false}}`。
2. **`<video>` 绝不嵌套在带 `data-start` 的容器内**：外层舞台用普通 `<div class="stage-wrap">`，让 `<video class="clip" data-start="0" data-duration="...">` 独立持有时间窗，否则 `hyperframes lint` 直接报 `video_nested_in_timed_element` 且帧对齐错位。
3. **零 CSS `transform` 与 GSAP 冲突**：凡被 GSAP 动画驱动的元素，**CSS 中严禁写初始 `transform:`**，统一在 `<script>` 开头用 `gsap.set(...)` 初始化；视频在卡片内居中用 Flex（`display:flex; align-items:center; justify-content:center;` + `flex-shrink:0`）替代 `translate(-50%,-50%)`。
4. **纯 GPU `x/y` 动画，禁动画 `left/top`**：人像画框从全屏切换到右侧/左侧竖屏卡片时，CSS 固定 `left:0; top:0;`，GSAP 只动画 `x / y / width / height / borderRadius`，消除 `gsap_non_transform_motion` 报错与像素抖动。
5. **严禁对 1080p `<video>` 上方叠加 `backdrop-filter: blur()`**：实测大面积实时高斯模糊会迫使 Chromium 退化软渲，2 分钟 3768 帧可慢到 20 分钟并撞上 IM 无头单轮超时；统一改用高对比不透明半透底色 `rgba(17, 21, 29, 0.93)` + 细微边框。
6. **字幕零错位硬规（禁用 `onUpdate` 单节点 + `sync_guard.py` 双门禁）**：
   - **严禁使用 `tl.eventCallback('onUpdate', ...)` 动态改写单个 `#sub-text.textContent`**（GSAP 3 `tl.seek(t)` 默认静默不触发 `onUpdate`）；所有字幕必须渲染为独立 `.sub-cue` DOM 节点，用纯声明式 `tl.set('#sub-i', { opacity: 1 }, s)` / `tl.set('#sub-i', { opacity: 0 }, e)` 驱动；
   - 单句 WAV 严控 `≤ 16` 字并过 `sync_guard.assert_verbatim_cues()`（100% 逐字一致，严禁把 25 字长句缩成 14 字意译摘要，严禁开场砸字提前剧透下一句）；单句预处理用 `sync_guard.trim_zero_latency_line()`（禁逐句 `loudnorm` 避免 10–160ms 延迟）；
   - 渲染完最终 MP4 后必跑 `sync_guard.verify_rendered_sync()`（校验音画时长差、头尾包络零漂移、Playwright `tl.seek(t)` 6 锚点 DOM 显隐 + `mlx_whisper` 回听实音 6 锚点全通过）才允许交付。
7. **强制 6 核渲染 + 硬件编码封装 + 程序化零抽帧体检**：
   - 渲染前跑 `hyperframes lint --json`（必须 `errorCount == 0`），首次新建模板可顺跑 `hyperframes check --json` 验证 `layout / contrast / runtime` 全 0 错，**不再跑耗时的多轮人工抽帧看图循环**；
   - 渲染命令固定加 **`--workers 6 -q standard`**（实测命中帧缓存后约 10 分钟内渲完 2 分钟 1080p 30fps，比默认 2 核快 2–3 倍）；
   - 最终 Step 4 叠加 ProRes 4444 前景 + 混音（`-16 LUFS`，BGM 音量 `0.09` + 踩词 SFX）+ 输出高清母片与 ≤15 MB 飞书版，视频编码**统一使用 Apple Silicon 硬件编码器 `-c:v h264_videotoolbox`**（母片 `-b:v 5000k`，飞书 720p 版 `-b:v 820k -maxrate 900k`），杜绝软件 `libx264` 拖垮收尾时间！

---

## 五、断点续跑与下一阶段精进方向

- **防超时断点架构与架构拍板（方案 A 定型）**：经 4 套渲染架构实测对比（全 30fps HyperFrames / 透明 `.mov` 分层 / 稀疏帧采样 / 53 帧硬切），拍板默认坚持 **方案 A（全 30fps HyperFrames + 离线 GSAP `--workers 8 -q standard` + CoreML 局部 ProRes 4444 + `h264_videotoolbox`）**，换取最高视觉动效质感；所有生产工程拆为 4 个独立幂等脚本（`step1_voice_c.py` → `step2_avatar_iv.py` → `step3_hyperframes.py` → `step4_deliver.py`）。**铁律：IM 桥接单轮硬超时为 20 分钟，严禁把 HeyGen 云端等待、CoreML 抠像（2 段冷启动合计 ~7 min）与 4000+ 帧 HyperFrames 渲染串在同一轮阻塞执行**——必须严格拆轮或脱离对话进程独立后台执行，且利用 HyperFrames 内容寻址帧缓存（`<tmpdir>/hyperframes-extract-cache-<uid>`）和中间产物落盘做到零浪费断点续跑。
