---
name: video-transcribe
description: 把短视频平台（头条/B站/抖音/小红书/微博/YouTube/任意网页 video 元素）的 URL 转写成中文/英文文字稿。先试 yt-dlp，不行就用 agent-browser 抓 network 拿底层 MP4 流，再用 mlx-whisper 转写。Use when 用户提供外部视频 URL 需要转写文字稿或时间戳字幕时触发。Do NOT use for 抖音开放平台已授权自有账号作品管理（用 douyin-open-cli）。
---

# Video Transcribe

把"一条视频网页链接"变成"一份带时间戳的中文/英文文字稿"。

**为什么不直接用 yt-dlp**：头条、抖音、小红书、微博等国内主流短视频站不在 yt-dlp 的 extractor 列表，且页面用 blob URL + DRM 风格封装。本 skill 用"yt-dlp 先试 → 失败 fallback 到 agent-browser 抓 network"的双路径设计覆盖这类站。

## When to use

- 用户给一条视频 URL（短链或直链），要文字稿、字幕、摘要、要点
- 用户希望"看一下这个视频"但视频没有字幕轨道
- 需要把视频转成可检索 / 可分享的飞书 / Obsidian / markdown 文档

## When NOT to use

- 视频本身就有字幕轨道（HTML5 `<track>` 或站点提供）→ 直接抓字幕
- 视频是 YouTube 且 yt-dlp 支持 → 直接 `yt-dlp --write-subs --skip-download` 拿官方字幕，质量比 whisper 高
- 用户要的是画面理解 / OCR / 图像分析 → 这不是本 skill 的范围；改用可用的图像分析/OCR 能力，或先抽帧后逐帧分析

## Required tools

机器上必须有：

| 工具 | 安装命令 | 用途 |
|---|---|---|
| `yt-dlp` | `brew install yt-dlp` | 先验式下载（成功就跳过 step 2-3） |
| `ffmpeg` / `ffprobe` | `brew install ffmpeg` | 探测时长、必要时转码 |
| `mlx-whisper` (Apple Silicon) 或 `openai-whisper` (其它) | 本机推荐直接用 `uv run --python 3.12 --with mlx-whisper python3 ...`（免污染全局环境） | 转写 |
| `agent-browser` | 已通过 agent-browser skill 提供 | 抓 network 视频流 |

`mlx-whisper` 在 Apple Silicon 上比 `openai-whisper` 快 4-5×（走 Metal GPU）。其它平台用 `openai-whisper` + CUDA。

## Workflow

### Step 1: 解析 URL & 先试 yt-dlp

短链先跟随重定向：

```bash
curl -sIL -A "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15" \
  "<SHORT_URL>" | grep -i ^location
```

拿到真实 URL 后试 yt-dlp（成功就跳到 step 4）：

```bash
yt-dlp -f "bestaudio/best" -o "audio.%(ext)s" "<REAL_URL>"
```

如果输出 `No video formats found` 或别的解析错误，转 step 2。

### Step 2: 浏览器抓 network 拿 MP4 流地址

```bash
agent-browser --session video open "<REAL_URL>"
agent-browser --session video wait --load networkidle
agent-browser --session video wait 3000   # 给 video 元素加载时间
```

抓页面发起的视频/音频资源 URL：

```bash
agent-browser --session video eval --stdin <<'EVALEOF'
(async () => {
  const v = document.querySelector('video');
  const entries = performance.getEntriesByType('resource')
    .filter(e => /\.mp4|\.m3u8|\.flv|videoplayer|media-audio|media-video|toutiaovod|byteimg|bdvideo|bilivideo|douyinvod|xhscdn/i.test(e.name))
    .map(e => e.name);
  return JSON.stringify({
    videoSrc: v?.src,
    duration: v?.duration,
    networkResources: Array.from(new Set(entries))
  }, null, 2);
})()
EVALEOF
```

返回的 `networkResources` 通常包含两条：

- `media-video-avc1` / `media-video-...` — 视频流（**不需要**，转写用不上）
- `media-audio-und-mp4a` / `media-audio-...` — 音频流 ← **要的就是这条**

m3u8 (HLS) 的话取整个 m3u8 即可，ffmpeg 会自动合并分片。

**关键**：只下音频流可以省 90%+ 流量。3MB 音频 vs 30MB 视频，同样能转写。

### Step 3: 下载音频流

带 Referer 否则 403：

```bash
curl -sS \
  -A "Mozilla/5.0" \
  -H "Referer: https://www.toutiao.com/" \
  -o /tmp/audio.mp4 \
  "<AUDIO_URL>"

ffprobe -v error -show_entries format=duration,size,bit_rate \
  -of default=nw=1 /tmp/audio.mp4
```

`duration` 要和浏览器里 `video.duration` 对得上，否则换 step 2 的另一条流再试。

如果是 m3u8 HLS：

```bash
ffmpeg -headers "Referer: <PAGE_HOST>" -i "<M3U8_URL>" -vn -acodec copy /tmp/audio.mp4
```

### Step 4: mlx-whisper 转写（使用 `uv run` 免环境报错）

> 注意：本机默认系统 `python3` 未全局安装 `mlx_whisper`，直接跑裸 `python3` 会报 `ModuleNotFoundError`，统一通过 `uv run --python 3.12 --with mlx-whisper` 执行：

```bash
uv run --python 3.12 --with mlx-whisper python3 - <<'PY'
import mlx_whisper, json, time
t0 = time.time()
result = mlx_whisper.transcribe(
    '/tmp/audio.mp4',
    path_or_hf_repo='mlx-community/whisper-large-v3-turbo',
    language='zh',           # 'en' / 'ja' / ... 按视频语言传
    task='transcribe',       # 想英文翻译版改 'translate'
    initial_prompt='以下是关于 XXX 主题的访谈，会出现 ProperNoun1、ProperNoun2 等专有名词。',
    word_timestamps=False,
    verbose=False,
)
print(f'elapsed: {time.time()-t0:.1f}s')

# 完整文本
with open('/tmp/transcript.txt', 'w', encoding='utf-8') as f:
    f.write(result['text'])

# 带时间戳的段落
with open('/tmp/transcript.srt-ish.txt', 'w', encoding='utf-8') as f:
    for s in result['segments']:
        f.write(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text'].strip()}\n")
PY
```

**三个关键参数**：

- **`whisper-large-v3-turbo`** — 中文准确率接近 `large-v3`，但速度快 4-5×。如果机器内存 < 16GB 退回 `whisper-medium`。
- **`language='zh'`** — 跳过 language detection。中文视频强烈建议显式传，否则可能被识别成英文然后乱译。
- **`initial_prompt`** — 把可能出现的专有名词写进去，whisper 会优先匹配这些拼写。这是控制"CodeBanana 不被识别成 Code Banana / 代码香蕉"的最关键手段。**建议先看视频前 30 秒挑出 3-5 个高频专有名词放进 prompt**。

**性能基线**（Apple Silicon M-series, MLX Metal）：

| 视频时长 | Whisper 用时 | 实时率 |
|---|---|---|
| 8 分钟 | 60-90s | ~7× |
| 30 分钟 | 4-5 min | ~7× |
| 1 小时 | 8-10 min | ~7× |

### Step 5: 后处理 / 校对（重要）

Whisper 的中文输出有几个**已知翻车点**，转给用户前必须扫一遍：

1. **专有名词同音错字**：`第四种黑猩猩` → 常识成 `第四众，黑金理超`；`Claude Code` → `Cloud Code`。手工把 step 4 的 `initial_prompt` 没覆盖到的查找替换。
2. **英文术语音译**：`OpenCode` 容易识成 `OpenCloud`。
3. **段落断句**：长视频会输出几十个 1-3 秒短段，必要时按语义合并。
4. **重复 / 幻觉**：whisper 在沉默段会生成 hallucinated 字幕（"谢谢观看"、"请点赞订阅"），手工删掉。

## Complete Bash one-shot (头条样例)

```bash
URL="https://m.toutiao.com/is/vq0Kz1cA-L0/"

# 1. resolve
REAL=$(curl -sIL -A "Mozilla/5.0 (iPhone)" "$URL" | awk 'tolower($1)=="location:"{print $2}' | tail -1 | tr -d '\r')

# 2-3. browser + audio
agent-browser --session v open "$REAL"
agent-browser --session v wait --load networkidle
agent-browser --session v wait 3000
AUDIO=$(agent-browser --session v eval --stdin <<'EOF' | python3 -c "import json,sys; d=json.loads(sys.stdin.read().strip().strip('\"').encode().decode('unicode_escape')); print([u for u in d['networkResources'] if 'media-audio' in u][0])"
JSON.stringify({networkResources: performance.getEntriesByType('resource').filter(e=>/media-audio|media-video|\.m3u8/i.test(e.name)).map(e=>e.name)})
EOF
)
curl -sS -A "Mozilla/5.0" -H "Referer: $REAL" -o /tmp/audio.mp4 "$AUDIO"
agent-browser --session v close

# 4. transcribe
python3 <<'PY'
import mlx_whisper
r = mlx_whisper.transcribe('/tmp/audio.mp4',
    path_or_hf_repo='mlx-community/whisper-large-v3-turbo',
    language='zh', initial_prompt='视频访谈，专有名词照原文。')
print(r['text'])
PY
```

## Tips

- **缓存模型权重**：首次跑 mlx-whisper 会下载 ~1.5GB 模型到 `~/.cache/huggingface/`。如果机器跑得慢，把 HF_HOME 指到 SSD。
- **session 隔离**：用 `agent-browser --session <name>` 避免和其它浏览器自动化任务相互污染。
- **抓不到 audio**：可能页面延迟加载，把 `wait 3000` 加到 `wait 8000`；或者手动 `agent-browser snapshot -i` 找到播放按钮先 click。
- **m3u8 站点**：B 站等 HLS 流，直接把 m3u8 URL 喂给 ffmpeg 即可，**不需要**逐分片下载。
- **YouTube 优先用官方字幕**：`yt-dlp --write-subs --sub-langs zh.*,en --skip-download <url>`，质量比 whisper 高。
- **DRM 站点（Netflix / 爱奇艺会员内容）不要用**：这是 widevine 加密，不在本 skill 适用范围。

## Output convention

转写结果默认产物：

- `/tmp/transcript.txt` — 纯文本
- `/tmp/transcript.srt-ish.txt` — 带 `[start-end]` 时间戳的段落
- 校对后的最终稿 → 按用户要求落到飞书 docx / Obsidian / 仓库

转写完成后**告知用户**：

1. 视频元信息（标题 / 时长 / 作者）
2. 文稿大致字数 / 段落数
3. 是否做了校对（whisper 的常见错字已扫过）
4. 输出位置 / 链接
