# short-video-skills

通用短视频编剧、自然段落配音与字级对齐、30fps 动效合成、双人对白分段导演、真人精剪与视频转写 Agent Skill 合集（适配 Antigravity / Claude Code / Codex / Cursor）。

## 包含技能（单一职责、零重叠）

| Skill | 定位 |
| :--- | :--- |
| `short-video-script-director` | 通用短视频编剧与导演级口播稿（强冲突钩子、四幕叙事、逻辑与用词一致性硬门禁、100 分获客验收表） |
| `jc-video-studio` | 通用多画幅视频制片引擎（自然段落配音 + 拼音单调 DP 强制对齐 `voice_align.py`、零延迟混音、HyperFrames+GSAP 声明式渲染、成片音画验尸 `sync_guard.py`、2-Sheet 视觉快审 `visual_qa.py` 与可选画风预设） |
| `talking-head-smart-edit` | 完全自包含的真人实拍口播智能精剪（静音切分、离线 Whisper 转写、NG 重拍清理、轻拉近、安全区字幕与一稿双出文章） |
| `focus-explainer-video` | 极简聚焦式产品/工具演示视频规范（推镜压暗聚焦、单色发光框、去日志卡片化、8–10 秒无遮挡成果实证） |
| `ai-dialogue-director` | AI 双人对白剧情/科普短片导演提示词与本地混音抽帧工具（适配即梦 Seedance / 剪映全能参考 15–30s 分段生成） |
| `video-transcribe` | 多平台短视频链接抓取与本地 `mlx-whisper` 中文/英文逐字稿转写 |

> 提示：搭配 [`eval-prompt-loop`](https://github.com/taobinxian/eval-prompt-loop) 完成写稿与配音前确定性红线与独立只读子代理挑刺门禁。

## 安装（支持防误覆盖保护与本地开发 `--link` 软链唯一真相源）

```bash
# 普通安装（复制到 ~/.agents/skills 并软链其余客户端；若目标有更新的本地改动会自动拦截防误删）
chmod +x install.sh && ./install.sh

# 本地维护者模式（~/.agents/skills/<skill> 直接软链回本仓库，消除双份拷贝脑裂）
./install.sh --link
```
