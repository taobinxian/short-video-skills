---
name: focus-explainer-video
description: 极简聚焦式产品/工具演示视频风格技能（推镜压暗聚焦 + 单色发光框 + 去日志卡片化 + 8–10 秒无遮挡成果实证 + 轻短字幕）。Use when 制作 Web 工具、AI Agent/Skill、软件功能 Demo 或官网宣传片时触发。Do NOT use for 泛观点口播/美漫/双人小剧场（用 jc-video-studio）或真人直拍精剪（用 talking-head-smart-edit）。
---

# 极简聚焦式产品演示视频 (`focus-explainer-video`)

> 详细色值、六段式秒表模板与视觉参数见 [references/visual-grammar.md](references/visual-grammar.md)。音轨对齐与成片验尸底层复用 `jc-video-studio`（`voice_align.py` / `sync_guard.py` / `visual_qa.py`）。

## 1. 动工前 1 句话轻量确认

若用户要求做产品/功能/网页 Demo 且未指定风格，先用 1 句话确认：**是否采用极简聚焦风格（默认浅米白或贴合站点主色、16:9 1080p 50–65s、配音档位）**。

## 2. 六条视觉语法红线

1. **一镜只锁 1 个焦点**：讲解按钮或数值时推镜放大 `1.6x–2.8x`，非目标区压暗约 `25%`，单色发光框聚焦目标控件（去掉红箭头与“第一步/第二步”大横幅）。
2. **后台过程去日志卡片化**：严禁录滚动黑框终端日志或大段 JSON；提纯为 3–4 张人话卡片（输入 → 识别估算 → 极简进度条 → 就绪结果）。
3. **成果无遮挡全屏实证（8–10s）**：进度跑满后立刻撤掉外框、聚焦框与字幕，全画幅展示真实产物。
4. **0 秒直切痛点 + 1 个明星案例闭环**：零寒暄、不背功能清单，用 1 个代表性案例跑通端到端。
5. **UI 全程零角落小圆头像**：界面演示不叠 PiP；需真人出镜时仅在收尾前切 4–5 秒干净中景。
6. **轻短字幕 + Ducking BGM**：字幕贴底无厚重黑底条、成果段自动隐藏；人声段自动压低 BGM。

## 3. 5 步标准制作流

1. **脚本与硬伤门禁**：按六段式结构定稿并通过 `eval-prompt-loop`（确定性红线 + 独立只读 subagent 挑刺，零硬伤直接放行）。
2. **自然段落配音与对齐**：调用 `jc-video-studio/scripts/voice_align.py` 锁死自然语流与字级时间戳。
3. **高清 UI 采集与动效合成**：2x DPI 采集真实页面状态，HyperFrames+GSAP 声明式渲染聚焦与卡片动效。
4. **混音与双版本导出**：`-16 LUFS` 零延迟混音，导出高清母片 + `≤15 MB` IM 预览版。
5. **双门禁验收**：过 `jc-video-studio/scripts/sync_guard.py` 音画验尸 + `visual_qa.py` 6 风险帧拼图子代理快审（≤25s）。
