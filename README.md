# short-video-skills

短视频创作、获客质检、竖屏制作与视频转写全链路 Agent Skill 合集（适配 Antigravity / Claude Code / Codex / Cursor）。

## 包含技能

| Skill | 定位 |
| :--- | :--- |
| `ai-video-growth-pipeline` | AI 高转化短视频全自动化流水线 v3（6 大板块内容策略 HTML/PDF 报告、卖点转买点、人群防错配、6 大母版 × 10 种黄金 3 秒脚本、双轮 Rubric 门禁、口播文稿自动清洗 `text_cleaner.py`、一稿双出同步导出公众号/知乎 Markdown 图文、7 模块去 AI 味即梦 Seedance 提示词包、黑底双卡对比 MG 切镜、五平台发布文案与长尾标签 `publish_meta.md`、人像前景压字封面接口） |
| `short-video-script-director` | 四幕电影感口播编剧与获客型短视频标准（含单号定位、0–3 秒倒装冲突钩子、按 4.6 字/秒硬控字数、100 分验收表与改写手册） |
| `jc-video-studio` | 双模式短视频与长知识成片工作台 v3（① 不出镜一键成片：9:16 纪实动态交互、16:9/9:16 知识讲义 `lecture_ppt` 与正交架构图解 `arch_diagram` 断点缓存渲染 `longform_studio.py`；② 真人实拍智能精剪：`talking_head_editor.py` 自动去气口停顿、错句裁剪、画中画/架构卡片自动插播、响度均衡与安全区 ASS 字幕；含豆包 2.0 配音规范与双尺寸封面渲染） |
| `talking-head-smart-edit` | 真人实拍口播精剪，支持静音切分、本地 Whisper 转写、重拍识别与重点卡建议，确认逐句清单后输出精剪视频、安全区字幕和 Markdown 文章 |
| `focus-explainer-video` | 极简聚焦式产品演示与功能讲解视频规范（暖浅色画布 + 1.8x–2.8x 推镜压暗聚焦 + 单色发光框 + 去日志卡片化流程 + 8–10 秒无遮挡成果实证 + 轻短字幕与自动压低 BGM，含动工前强制风格确认门禁） |
| `video-transcribe` | 多平台短视频链接抓取与本地 `mlx-whisper` 中文/英文逐字稿转写 |

> 提示：搭配 [`eval-prompt-loop`](https://github.com/taobinxian/eval-prompt-loop) 使用，可在写稿、配音与成片渲染前 30 秒完成精简 2 轮 Rubric 门禁检查与提示词补齐。

## 安装

```bash
chmod +x install.sh && ./install.sh
```
