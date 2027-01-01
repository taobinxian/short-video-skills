---
name: ai-dialogue-director
description: AI 双人对白剧情/科普短片导演提示词技能（适配即梦 Seedance / 剪映全能参考 15–30s 分段生成）。覆盖对标抽帧拆解、白底角色三视图、STYLE LOCK 分段提示词、试拍抽帧验收与后期混音。Use when 需要编写双人对白视频生成提示词包或剪映/即梦分段素材时触发。Do NOT use for 代码动效/静图视频本地渲染（用 jc-video-studio）或单人纯口播编剧（用 short-video-script-director）。
---

# AI 双人对白短片导演 (`ai-dialogue-director`)

面向 16:9 / 9:16 双人对白短片的端到端提示词与分段生产协议，配合即梦 Seedance / 剪映全能参考（单段 15–30s）使用。模板细则见 [references/style-lock-template.md](references/style-lock-template.md)。

## 一、核心门禁（违反任一条直接拦截）

1. **先锁资产图再写视频提示词**：每段前写明「要几张、有几张、缺哪张」；缺图绝不发该段提示词。
2. **分段台词容量红线**：30 秒生成段台词控在 `≤ 130 字`（防吞词），15 秒段控在 `≤ 65 字`；拆句不改字、单字幕句 `≤ 14 字`，节奏按角色语速自适应（不写死单一字/秒）。
3. **运镜与切缝铁律**：每镜写清镜头运动（定机位必写画面内动作）；同运镜全片 ≤3 次；每段至少 1 个大动作镜头；段间切换景别，标清 `MATCH CUT` 或 `HARD CUT`，零黑场。
4. **资产图通用规范**：角色三视图用纯白底上下两段（上段头顶留白至锁骨、下段无头正侧背）；主场景图第一句写明光线基调防发闷；一次性道具不出独立图；每段仅挂本段用到的图防僵硬。
5. **合规与硬伤门禁**：发布勾选 AI 创作声明，严禁篡改实物对比；定稿前过 `eval-prompt-loop`（确定性红线 + 独立只读 subagent 挑刺，零硬伤直接放行）。

## 二、6 步工作流与本地工具

1. **对标拆解（可选）**：`dialogue_video_kit.py sheet <video.mp4> --out ./qa` 抽帧拼图，由只读视觉子代理提炼节奏清单。
2. **定全片设定**：锁定双角色外观、主场景、色彩与字幕规范（零“待定”）。
3. **脚本校验**：`dialogue_video_kit.py check-script script.md --export-txt subtitles.txt` 校验每段容量与单句长度。
4. **资产图独立验收**：生成角色三视图与主场景图，只读视觉子代理验白底/不切头/无畸变。
5. **试拍第 1 段 → 抽帧质检 → 批量出剩余段**：第 1 段验收镜头、人脸稳定与台词完整后，再批量发其余段落提示词；可用 `voice-split` 截 6 秒干净参考声。
6. **混音拼接与封面**：`dialogue_video_kit.py mix --segments ... --bgm ... --out final.mp4` 混音收口并人工审核发布。

脚本路径：`~/.agents/skills/ai-dialogue-director/scripts/dialogue_video_kit.py`
