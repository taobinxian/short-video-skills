---
name: jc-video-studio
description: 通用多画幅（16:9 / 9:16 / 4:3）叙事短视频与中视频合成引擎（自然段落配音 + 拼音单调 DP 强制对齐 + HyperFrames/GSAP 30fps 动效 + 双图质检与成片音画验尸）。Use when 把定稿脚本合成配音、制作动效/漫画/数字人成片与封面时触发。Do NOT use for 纯写口播稿（用 short-video-script-director）、真人直拍精剪（用 talking-head-smart-edit）、网页产品 Demo 演示（用 focus-explainer-video）、AI 双人对白分段提示词（用 ai-dialogue-director）、点名小源动效库编号动效（用 xiaoyuan-motion-library）或双娃家庭讲题（用 kids-mistake-video）。
---

# 通用视频制片引擎 (`jc-video-studio`)

本技能是音视频合成、对齐、动效渲染与成片质检的**唯一真相源（SSOT）**，不绑定单一画风或题材。

- 按需视觉画风预设（美漫映画、双人卡通、4:3 杂志、16:9 快打、中视频分段）：见 [references/style-presets.md](references/style-presets.md)
- HyperFrames + GSAP + HeyGen Digital Twin 底层工程手册：见 [references/hyperframes_pipeline_guide.md](references/hyperframes_pipeline_guide.md)

## 1. 动工前 1 句话轻量确认

若用户未指定画幅或风格，动工前仅用 1 句话给默认推荐确认：**画风预设、画幅（16:9 / 9:16 / 4:3）与配音档位（0 积分豆包 2.0 vs HeyGen 克隆音）**，禁止罗列历史过时选项。

## 2. 通用 5 步制片闭环（顺序严禁倒置）

1. **脚本逻辑与硬伤门禁**：对外口播先走 `eval-prompt-loop`（确定性红线 + 独立只读 subagent 挑刺，禁同会话表演性自评；确认无缩略别扭词与术语飘移，首稿零硬伤直接放行，不强改自然语感）。
2. **自然段落配音 + 强制字级对齐（`scripts/voice_align.py`）**：
   - 将脚本按自然意群分为 **45–95 字（2–4 句、约 8–15 秒，硬上限 110 字）** 的段落节拍，内部预拆 `≤16` 可见字语义短句 `(sub, tts)`；**遇逗号/分号等内部气口停顿自动拆成单气口短字幕**（绝不把两半句合屏，杜绝后半句提前 1 秒亮屏）。
   - 段落内用真实中文标点（`，。？`，每段 `！` ≤1 个）一口气合成，保留完整人声语流与呼吸（豆包 2.0 快打 `speech_rate=10–13` / 精讲 `5–8`，HeyGen ElevenLabs `speed=1.12–1.18`）；段间按同题 `0.15–0.22s`、换幕 `0.30–0.45s` 留气口。
   - 用语音门控响度 + 擦音安全裁剪（`-45 dBFS`，前 `40ms` / 后 `80ms`）+ 整数 PCM 帧拼接（0 漂移），再以离线 Whisper + 拼音单调 DP + 声学能量谷吸附（`±80ms`）生成三层 `timeline.json`（`beats/cues/words`）和 `-16 LUFS` 零延迟混音 `narration.wav`。
3. **按词生图 + 渲前素材双校验（`scripts/visual_qa.py` Sheet 1）**：
   - **严格先定逐字字幕再按词生图**：每张分镜必须直接画出对应口播段落里的具体场景、物件或反差，**严禁套用万金油人物肖像/抽象发光方块/跨画风旧图凑数**，且单张静图不可跨语义硬撑 `>14s`。
   - 将全部生成分镜图 + **175px 宽缩略封面**拼成 1 张图，交只读视觉子代理在 ~10 秒内检查 5 项硬伤：画内 AI 乱码、满画幅无边框、画风统一、封面 0.5 秒可读，以及**画面内容与对应口播字幕逐段语义对口**。
4. **声明式 30fps 渲染（HyperFrames + 离线 `templates/gsap.min.js`）**：
   - **禁用 `onUpdate` 改字幕**：每条字幕独立 `<div class="sub-cue" id="sub-i">`，纯声明式 `tl.set(..., { opacity: 1/0 }, t)` 驱动。
   - **视觉节拍绑定 `cue_id / word`**：单镜静止 ≤6 秒，多行大字砸字逐句分步出场且期间自动隐藏底部字幕，同图切换景别用连续关键帧消除 `opacity` 闪烁；`hyperframes lint --json` 须 0 error。
   - 硬件编码导出高清母片 + 动态码率压制 **≤15 MB 飞书直看版**（`+faststart`）。
5. **成片双门禁验收（不达标禁止交付）**：
   - **音画验尸（`scripts/sync_guard.py`）**：自动校验 0 句间重叠、`|video-audio| ≤ 0.16s`、头尾归一化包络延迟 `≤ 40ms`、Playwright 默认 `tl.seek(t)` 6 锚点 DOM 命中、以及离线 Whisper 实音 6 锚点文字与起音同步。
   - **视觉 6 风险帧抽检（`scripts/visual_qa.py` Sheet 2）**：只抽 6 个高风险时刻（开场、首切、爆点、最密中段、CTA、收尾）拼 1 张图，由只读视觉子代理返回纯文字 `PASS/FAIL`（≤15 秒，主会话零读图）。

## 3. 通用安全区、合规与成本底线

- **三画幅安全区**：`16:9` 底部留白 ≥85px；`4:3` 底部留白 ≥95px；`9:16` 顶部 ≥150px、右侧 ≥125px、底部 ≥320px，横图进 9:16 用完整圆角画框不盲裁人脸。
- **双轨逐字锁定**：`assert_verbatim_cues()` 仅允许纯多音字/数字等价映射（如 `五航↔5 行`），严禁意译缩写或把未念出的英文词写进字幕。
- **封面与隐私红线**：封面禁暗黑科技网课风；真实家庭照须像素级脱敏且严禁入公开仓；严禁单图假数字人，付费云端渲染先确认再扣积分。

## 4. 复用脚本速查

- `scripts/voice_align.py`：自然段落配音（豆包 2.0 v3 自动路由）、语音门控调平、拼音单调 DP 对齐与零延迟混音。
- `scripts/sync_guard.py`：通用中文数字正规化、逐字门禁、时间轴不变量与成片音画验尸。
- `scripts/visual_qa.py`：分镜节拍/剧透校验、渲前素材+175px封面拼图与渲后 6 风险帧拼图。
- `scripts/text_cleaner.py`：零依赖中英标点与控制字符清理。
