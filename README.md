# short-video-skills

短视频创作、获客质检、竖屏制作与视频转写全链路 Agent Skill 合集（适配 Antigravity / Claude Code / Codex / Cursor）。

## 包含技能

| Skill | 定位 |
| :--- | :--- |
| `short-video-script-director` | 四幕电影感口播编剧与导演分镜生成（适配抖音、视频号、小红书） |
| `leadgen-short-video-standard` | 获客型短视频制作总标准与 3 秒抓人硬核质检规范 |
| `jc-video-studio` | 9:16 竖屏口播、动态信息图、多 TTS 配音、数字人混剪与双尺寸封面渲染工作台 |
| `video-transcribe` | 多平台短视频链接抓取与本地 `mlx-whisper` 中文/英文逐字稿转写 |

> 提示：搭配 [`eval-prompt-loop`](https://github.com/taobinxian/eval-prompt-loop) 使用，可在配音与成片渲染前自动跑一轮 Rubric 评测与提示词补齐。

## 安装

```bash
chmod +x install.sh && ./install.sh
```
