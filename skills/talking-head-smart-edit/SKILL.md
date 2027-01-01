---
name: talking-head-smart-edit
description: 真人实拍口播视频智能精剪与包装技能（FFmpeg 静音探测与无爆音拼接 + 本地 Whisper 字级转写 + 语义去重拍 NG + 1.00x/1.05x 轻拉近 + 安全区大字幕 + 一稿双出文章）。Use when 用户发来手机/相机直拍真人口播原片需要自动删气口、删废句、加字幕和重点卡时触发。Do NOT use for 纯脚本生成新视频（用 jc-video-studio）或产品网页录屏 Demo（用 focus-explainer-video）。
---

# 真人实拍口播智能精剪 (`talking-head-smart-edit`)

本技能完全自包含（脚本位于本目录 `scripts/smart_edit.py` + `scripts/talking_head_editor.py`），无外部技能代码耦合。详细参数见 [references/pipeline-spec.md](references/pipeline-spec.md)。

## 1. 三层混合架构

1. **物理信号层（FFmpeg）**：毫秒级静音探测、切点 `15ms` 淡入淡出防爆音、相邻段 `1.00x ↔ 1.05x` 轻拉近、音量均衡与卡片/字幕叠层。
2. **本地语音层（Whisper `large-v3-turbo`）**：离线输出字级起止时间，与静音区间合并为可编辑 `segments.json`（隐私原片不出本机）。
3. **语义导演层（纯文本 JSON）**：只读带编号句表，标记重拍 NG 废句（留最后最顺一遍）、口水词与 2–4 处重点图解卡，绝不篡改用户原话。

## 2. 标准工作流

1. **分析原片**：运行 `analyze` 生成可逆逐句清单 `segments.json`（默认静音 `-35dB / ≥0.45s`，前后各留 `80ms` 缓冲防吞字）。
2. **30 秒文本微调**：用户像改文档一样勾选留/删或微调字幕与卡片（不重跑转写、不伤原片）。
3. **渲染成片与一稿双出**：运行 `render` 完成防爆音拼接、轻拉近、时间轴重映射插卡、避图标安全区 ASS 大字幕及同步 Markdown 文章导出。
4. **交付前检查**：过红线校验与 6 风险帧抽检（重点核查字幕安全区、卡片位置与脱敏）；环境无 `libass` 时保留完整 `subtitles.ass` 并明示提示。

## 3. CLI 速查

```bash
# 启用 --whisper-model 字级转写时推荐经 uv run 调用（脚本亦内置了 uv run 自动回退）：
uv run --python 3.12 --with mlx-whisper python3 scripts/smart_edit.py analyze --input raw.mp4 --out workdir --silence-sec 0.45
python3 scripts/smart_edit.py render --input raw.mp4 --segments workdir/segments.json \
  --out workdir/output --title "标题" --aspect 9:16 --zoom --loudnorm --export-article
```
