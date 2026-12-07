# short-video-skills

短视频创作、获客质检、竖屏制作与视频转写全链路 Agent Skill 合集（适配 Antigravity / Claude Code / Codex / Cursor）。

## 包含技能

| Skill | 定位 |
| :--- | :--- |
| `short-video-script-director` | 四幕电影感口播编剧与获客型短视频标准（含单号定位、0–3 秒倒装冲突钩子、按 4.6 字/秒硬控字数、100 分验收表与改写手册） |
| `jc-video-studio` | 9:16 竖屏 30fps 纪实动态交互工作台（含去 PPT 化视听标准、豆包 2.0 叙事配音规范、安全区与双码率增量出片、双尺寸封面渲染） |
| `video-transcribe` | 多平台短视频链接抓取与本地 `mlx-whisper` 中文/英文逐字稿转写 |

> 提示：搭配 [`eval-prompt-loop`](https://github.com/taobinxian/eval-prompt-loop) 使用，可在写稿、配音与成片渲染前 30 秒完成精简 2 轮 Rubric 门禁检查与提示词补齐。

## 安装

```bash
chmod +x install.sh && ./install.sh
```
