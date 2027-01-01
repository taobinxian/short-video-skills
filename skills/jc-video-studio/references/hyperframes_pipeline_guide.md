# HyperFrames + GSAP + HeyGen Digital Twin 工程手册

> 仅在构建 HyperFrames 30fps 动效工程、调用 HeyGen 真视频数字人或做本地 CoreML 局部抠像时加载。

---

## 一、HyperFrames + 离线 GSAP 零报错铁律

1. **离线依赖与零自动代理**：拷贝 `templates/gsap.min.js` 至工程目录，`hyperframes.json` 置 `{"media": {"autoProxy": false}}`。
2. **媒体标签防错**：`<audio id="..." class="clip" data-start="0" data-duration="...">` 与 `<video>` 必须带唯一 `id`，且**严禁嵌套在带 `data-start` 的容器内**。
3. **声明式 DOM 零 `onUpdate`**：严禁在 `tl.eventCallback('onUpdate', ...)` 里修改字幕或大字；所有字幕与叠加卡均用独立 DOM 节点 + `tl.set` / `tl.fromTo` 驱动，确保任意 `tl.seek(t)` 确定性锁帧。
4. **GPU 动画与零边界闪烁**：被 GSAP 驱动的元素 CSS 禁写初始 `transform:`（改用 `gsap.set`）；位移只用 `x/y` 禁动画 `left/top`；**严禁在 1080p `<video>` 上叠 `backdrop-filter: blur()`**（防软渲超时，改用 `rgba(17,21,29,0.93)` 实底）；同一 `<img>` 连续切景别时使用连续关键帧，不在同一毫秒并发 `opacity: 0` 与 `opacity: 1`。
5. **渲染与硬件封装**：渲前必过 `hyperframes lint --json`（`0 error`）；渲染默认 `--workers 4 -q standard`（资源紧张时降 `--workers 2`）；母片用 `h264_videotoolbox`（`5000k–5500k`），飞书版按时长反算码率压在 `≤14 MB` 并加 `-movflags +faststart`。

---

## 二、真人底片与 HeyGen Digital Twin 规范

1. **底片要求**：16:9 横屏 1080p 30fps、**关闭 iPhone HDR**（直出 8-bit Rec.709 SDR）、眼平中景、录 2–4 分钟且句间留 1–2 秒闭嘴微笑停顿；上传前 FFmpeg 烤正旋转并控在 `< 200 MB`。
2. **免重复授权直传**：调用 `~/.local/bin/heygen` CLI（海外接口保留正常网络/代理出口，勿套用国内钉钉的 `env -u https_proxy`；若 OAuth 刷新报 `EOF` 则改用 `echo "<HEYGEN_API_KEY>" | ~/.local/bin/heygen auth login` 持久化 API Key 直连鉴权），复用已通过 `consent_status: "accepted"` 的本人 `avatar_group_id`；S3 三步上传的完成指令必须传 `-d '{}'`（`~/.local/bin/heygen asset complete create <id> -d '{}'`）。
3. **引擎与缓存**：严禁单图驱动（`type: "image"`）；真视频 `digital_twin` 默认首选 `engine: {"type": "avatar_iv"}`（省积分，>60s 拆 2 路并行），所有下载片段严格落盘复用缓存防重复扣费；本机无 `libmp3lame`，音轨直接传 `.m4a`。
4. **防 20 分钟桥接超时**：严禁将 HeyGen 云端等待、本地 CoreML 抠像与长片全量 HyperFrames 渲染串在同一轮阻塞执行，按阶段落盘断点续跑。

---

## 三、本地 Apple Silicon CoreML 局部抠像

- 本机 FFmpeg 无 `libvpx-vp9`，`hyperframes remove-background` **严禁输出 `.webm`**。
- 仅对 2–3 处 1.5–2.5 秒重音爆点输出透明 **ProRes 4444 `.mov`**，在最终 FFmpeg 阶段按 `crop=1920:920:0:0`（避开底部字幕区）叠放于背后大字上方。
