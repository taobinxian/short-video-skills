"""本地配音定轴，之后交给 Chromium 和 FFmpeg 完成成片与质检。"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import subprocess
import uuid
import wave
from dataclasses import dataclass
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from .models import ProductBrief, StrategyReport, VideoScript, image_data_uri, json_text, write_json
from .video_backends import BackendResult, SLUGS


FPS = 30
WIDTH, HEIGHT = 1080, 1920
EDITORIAL_TOP = 165
SAMPLE_RATE = 48000
COVER_SIZES = {"3x4": 1440, "9x16": 1920}
SPEAKER = "zh_male_m191_uranus_bigtts"
TTS_KEYS = {"VOLC_SPEECH_API_KEY", "VOLC_SPEECH_HOST", "VOLC_SPEECH_SPEAKER_ID"}
FONT = '"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif'
SERIF = '"Songti SC","Noto Serif CJK SC",serif'
WARM_YELLOW = "#F6D27A"


def normalize_fullwidth_punctuation(text: str) -> str:
    """封面标题统一使用中文全角问号和感叹号。"""
    return text.replace("?", "？").replace("!", "！")


def comparison_mg_html(script: VideoScript, reference_uri: str = "") -> str:
    """返回第二转折段使用的 1080×1920 黑底双卡切镜。"""
    family = "错题" in script.to_json() or "复测" in script.to_json()
    title_left, title_right = ("手抄错题", "空白复测") if family else ("旧做法", "新做法")
    keyword_left, keyword_right = ("手抄", "直出") if family else ("旧法", "直做")
    subtitle_left, subtitle_right = ("写完还要翻找", "周末接着重做") if family else ("步骤容易断", "结果能复核")
    icon = '<svg class="mg-icon" viewBox="0 0 96 96" aria-hidden="true"><path d="M20 24h56v48H20zM30 16h36M32 40h32M32 54h20"/><circle cx="68" cy="68" r="10"/></svg>'
    image = f'<img class="mg-broll" src="{escape(reference_uri)}" alt="画中画产品参考图">' if reference_uri else '<div class="mg-broll placeholder">产品画面</div>'
    return _document(f"""
body{{width:1080px;height:1920px;background:#050505;color:#fff;overflow:hidden}}
.mg{{position:relative;width:100%;height:100%;padding:170px 145px 340px 125px;display:flex;flex-direction:column;align-items:center}}
.mg-title{{margin:0 0 110px;text-align:center;font:900 72px/1.16 {SERIF};letter-spacing:2px}}
.mg-title span{{display:block}}.mg-title span:first-child{{color:{WARM_YELLOW}}}.mg-title span:last-child{{color:#fff}}
.mg-cards{{display:flex;gap:30px;width:100%;justify-content:center}}
.mg-card{{width:390px;height:740px;border-radius:34px;background:linear-gradient(160deg,#252525,#111);padding:34px 28px;display:flex;flex-direction:column;align-items:center;box-shadow:0 18px 48px #0008;overflow:hidden}}
.mg-card.right{{background:linear-gradient(160deg,#28251f,#111)}}
.mg-icon,.mg-broll{{height:300px;flex:none;margin-bottom:36px}}
.mg-icon{{width:126px;fill:none;stroke:{WARM_YELLOW};stroke-width:5;filter:drop-shadow(0 0 14px #f6d27a88)}}
.mg-broll{{width:330px;object-fit:cover;border-radius:22px}}.placeholder{{display:grid;place-items:center;background:#333;color:#aaa;font-size:25px}}
.mg-keyword{{font:900 88px/1 {SERIF};letter-spacing:2px}}.mg-sub{{margin-top:24px;color:#ddd;font-size:31px;line-height:1.3;text-align:center}}
""", f'<main class="mg" data-safe-top="150" data-safe-right="145" data-safe-bottom="320"><h1 class="mg-title"><span>{escape(title_left)}</span><span>{escape(title_right)}</span></h1><div class="mg-cards"><section class="mg-card">{icon}<strong class="mg-keyword">{escape(keyword_left)}</strong><small class="mg-sub">{escape(subtitle_left)}</small></section><section class="mg-card right">{image}<strong class="mg-keyword">{escape(keyword_right)}</strong><small class="mg-sub">{escape(subtitle_right)}</small></section></div></main>')


def editorial_layers(product: str, uri: str, script: VideoScript, beat_index: int) -> str:
    anchor = ("家长真实痛点", "一眼看懂做法", "周末复测省心")[min(beat_index, 2)]
    core = ("找题", "归档", "复测")[min(beat_index, 2)]
    image = f'<img src="{escape(uri)}" alt="">' if uri else f'<div class="paper">{escape(product)}</div>'
    return _document(f"""
body{{width:1080px;height:1920px;background:#e7d8bd;overflow:hidden}}
.editorial{{position:relative;height:100%;padding:{EDITORIAL_TOP}px 140px 340px 115px}}.editorial-media{{position:absolute;inset:0;z-index:0}}
.editorial-media img,.editorial-media .paper{{width:100%;height:100%;object-fit:cover;filter:saturate(.88) brightness(.82)}}
.editorial-anchor{{position:relative;z-index:2;text-align:center;color:#fff;font-size:31px;text-shadow:0 2px 8px #000;margin:0 auto}}
.editorial-core{{position:absolute;z-index:2;left:74px;top:520px;writing-mode:vertical-rl;color:#f3efe5aa;text-shadow:0 2px 8px #000;font:900 112px/1 {SERIF};letter-spacing:10px}}
""", f'<main class="editorial" data-safe-top="160" data-safe-bottom="340" data-safe-right="140"><div class="editorial-media">{image}</div><div class="editorial-anchor">{escape(anchor)}</div><div class="editorial-core">{escape(core)}</div></main>')


@dataclass(frozen=True)
class Subtitle:
    start_frame: int
    end_frame: int
    lines: tuple[str, ...]

    @property
    def enable(self) -> str:
        return f"gte(t,{self.start_frame / FPS:.6f})*lt(t,{self.end_frame / FPS:.6f})"


def subtitle_events(text: str, start: float, finish: float) -> list[Subtitle]:
    token = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9+%./-]*|[^\s]")
    sentence_end = "。？！；"
    lines = []
    line = ""
    for word in token.findall(text):
        while len(word) > 14:
            if line:
                lines.append(line)
                line = ""
            lines.append(word[:14])
            word = word[14:]
        if len(line) + len(word) > 14:
            lines.append(line)
            line = ""
        line += word
        if word in sentence_end:
            lines.append(line)
            line = ""
    if line:
        lines.append(line)
    for index, tail in enumerate(lines[1:], 1):
        previous = lines[index - 1]
        if len(tail) > 2 or len(previous) < 5 or previous[-1] in sentence_end:
            continue
        if index < len(lines) - 1 and tail[-1] not in sentence_end:
            continue
        comma = max(previous.rfind("，"), previous.rfind(",")) + 1
        if comma >= 3 and 3 <= len(previous) - comma + len(tail) <= 14:
            split = comma
        else:
            # Keep Latin words intact when a nearby token boundary can fit both lines.
            boundaries = (match.end() for match in token.finditer(previous))
            split = max((end for end in boundaries if 3 <= end <= len(previous) - 2
                         and len(previous) - end + len(tail) <= 14 and previous[end] not in "，,"),
                        default=len(previous) - 2)
        lines[index - 1], lines[index] = previous[:split], previous[split:] + tail
    groups = [tuple(lines[i:i + 2]) for i in range(0, len(lines), 2)]
    if not groups:
        return []
    first, last = round(start * FPS), round(finish * FPS)
    if last - first < len(groups):
        raise ValueError("字幕区间过短，无法给每屏分配独立画格。")
    counts = [sum(map(len, group)) for group in groups]
    total = sum(counts)
    result = []
    cursor, consumed = first, 0
    for index, (group, weight) in enumerate(zip(groups, counts, strict=True), 1):
        consumed += weight
        ideal = first + round((last - first) * consumed / total)
        boundary = min(max(ideal, cursor + 1), last - (len(groups) - index))
        result.append(Subtitle(cursor, boundary, group))
        cursor = boundary
    return result


def _config() -> dict:
    path = Path(os.environ.get("VOLC_SPEECH_ENV_FILE", "~/.config/jc-video-studio/volc_speech.env")).expanduser()
    values = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.strip().removeprefix("export ").partition("=")
            if separator and key.strip() in TTS_KEYS:
                values[key.strip()] = value.strip().strip('"').strip("'").strip()
    speaker_key = "VOLC_SPEECH_SPEAKER_ID"
    # A clone saved in the credentials file does not opt this run into ICL.
    if values.get(speaker_key, "").startswith("S_"):
        del values[speaker_key]
    return {key: os.environ.get(key, values.get(key, "")).strip() for key in TTS_KEYS}


def _volc_audio(line: str, config: dict, *, speech_rate: int = 0) -> bytes:
    speaker = config.get("VOLC_SPEECH_SPEAKER_ID") or SPEAKER
    resource = "seed-icl-2.0" if speaker.startswith("S_") else "seed-tts-2.0"
    payload = {
        "user": {"uid": "ai-video-growth-pipeline"},
        "req_params": {
            "text": line, "speaker": speaker,
            "audio_params": {"format": "mp3", "sample_rate": 24000, "speech_rate": speech_rate},
            "additions": json_text({"context_texts": ["像平时给朋友看手边的东西，停顿自然，句尾轻轻落下。"],
                                    "disable_markdown_filter": True}),
        },
    }
    host = config["VOLC_SPEECH_HOST"] or "https://openspeech.bytedance.com"
    request = Request(host.rstrip("/") + "/api/v3/tts/unidirectional",
                      data=json_text(payload).encode("utf-8"), method="POST",
                      headers={"Content-Type": "application/json", "x-api-key": config["VOLC_SPEECH_API_KEY"],
                               "X-Api-Resource-Id": resource, "X-Api-Request-Id": str(uuid.uuid4())})
    audio = bytearray()
    with urlopen(request, timeout=60) as response:
        for chunk in response:
            line = chunk.decode("utf-8").strip()
            if line.startswith("data:"):
                line = line.removeprefix("data:").strip()
            if not line or line == "[DONE]":
                continue
            event = json.loads(line)
            if event.get("data"):
                audio.extend(base64.b64decode(event["data"], validate=True))
            elif event.get("code") not in (None, 0, 20000000):
                raise RuntimeError("豆包 2.0 未返回有效音频。")
    if not audio:
        raise RuntimeError("豆包 2.0 未返回音频。")
    return bytes(audio)


def _media(tool: str, *args: str | Path) -> str:
    command = [tool, *map(str, args)]
    result = subprocess.run(command, text=True, capture_output=True, timeout=180, check=False)
    if result.returncode:
        raise RuntimeError(f"{tool} 执行失败，请核对媒体格式、编解码器与输出权限。")
    return result.stdout


def _fit_voice(dialogue: str, slot: int, mode: str, config: dict, work: Path) -> tuple[float, bytes]:
    raw = work / "voice.mp3"
    pcm = work / "voice.wav"
    resized = work / "resized.wav"
    target = slot - 0.07
    rates = (0, 8) if mode == "volc" else (0,)
    for speech_rate in rates:
        if mode == "volc":
            raw.write_bytes(_volc_audio(dialogue, config, speech_rate=speech_rate))
        else:
            edge = shutil.which("edge-tts")
            args = [edge] if edge else ["uvx", "--from", "edge-tts", "edge-tts"]
            _media(args[0], *args[1:], "--voice", "zh-CN-YunxiNeural", "--text", dialogue, "--write-media", raw)
        _media("ffmpeg", "-v", "error", "-y", "-i", raw, "-ac", "1", "-ar", str(SAMPLE_RATE),
               "-af", "highpass=f=65,silenceremove=start_periods=1:start_duration=0.02:start_threshold=-48dB,"
               "areverse,silenceremove=start_periods=1:start_duration=0.02:start_threshold=-48dB,areverse",
               "-c:a", "pcm_s16le", pcm)
        with wave.open(str(pcm), "rb") as audio:
            spoken = audio.getnframes() / SAMPLE_RATE
            if 0 < spoken <= target:
                return spoken, audio.readframes(audio.getnframes())
        if 0 < spoken <= slot * 1.18:
            rate = min(spoken / target, 1.18)
            _media("ffmpeg", "-v", "error", "-y", "-i", pcm, "-af", f"atempo={rate:.6f}", resized)
            with wave.open(str(resized), "rb") as audio:
                spoken = audio.getnframes() / SAMPLE_RATE
                if 0 < spoken <= slot:
                    return spoken, audio.readframes(audio.getnframes())
    raise RuntimeError("口播无法在自然语速下放入固定分段。")


def _audio_for_script(script: VideoScript, mode: str, config: dict, work: Path) -> tuple[Path, list[Subtitle]]:
    narration = work / "narration.wav"
    subtitles = []
    with wave.open(str(narration), "wb") as output:
        output.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        for beat in script.beats:
            slot = beat.end - beat.start
            spoken = slot
            data = b""
            if mode != "silent":
                spoken, data = _fit_voice(beat.dialogue, slot, mode, config, work)
            output.writeframes(data + bytes(slot * SAMPLE_RATE * 2 - len(data)))
            subtitles.extend(subtitle_events(beat.dialogue, beat.start, beat.start + spoken))
    return narration, subtitles


def _photo_assets(brief: ProductBrief) -> list[tuple[str, str]]:
    result = []
    for path in map(Path, brief.product_images):
        try:
            result.append((path.stem, image_data_uri(path)))
        except (OSError, ValueError):
            continue
    return result


def _photo_for_beat(assets, action: str):
    if not assets:
        return ""
    if re.search(r"打印|出纸", action):
        for name, uri in assets:
            if re.search(r"print|打印|出纸", name, re.I):
                return uri
    return assets[0][1]


def _document(css: str, body: str) -> str:
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<style>*{{box-sizing:border-box}}body{{margin:0;font-family:{FONT};color:#28221b}}{css}</style>{body}</html>'''


def _set_page(page, content):
    page.set_content(content, wait_until="load")
    page.evaluate("document.fonts.ready")


def _still(page, product: str, uri: str, path: Path, script: VideoScript | None = None, beat_index: int = 0):
    page.set_viewport_size({"width": WIDTH, "height": HEIGHT})
    if script is not None:
        content = editorial_layers(product, uri, script, beat_index)
    else:
        body = (f'<img src="{uri}" alt="">' if uri else
                f'<main><span>产品演示预览</span><strong>{escape(product)}</strong></main>')
        content = _document("""
body{background:#e7d8bd}
img{display:block;width:100vw;height:100vh;object-fit:cover;object-position:50% 54%;filter:saturate(.91)}
main{height:100vh;margin:0;display:grid;place-content:center;padding:180px 155px 395px 100px;
background:radial-gradient(ellipse at 30% 36%,#fff5df 15%,#e5d4b6 75%);text-align:center}
main strong{font:bold 70px/1.35 "Songti SC","Noto Serif CJK SC",serif;overflow-wrap:anywhere}main span{font-size:31px;margin-bottom:35px}
""", body)
    _set_page(page, content)
    page.screenshot(path=path, animations="disabled")


def _portrait_data(path: str) -> str:
    if not path:
        return ""
    try:
        return image_data_uri(Path(path))
    except (OSError, ValueError):
        return ""


def portrait_depth_html(product: str, title: str, background: str, portrait: str, cutout: str, height: int) -> str:
    lines = [normalize_fullwidth_punctuation(part.strip()) for part in re.split(r"[，。？！!?\r\n]+", title) if part.strip()]
    keyword = "AI\n错题" if "错题" in title or "错题" in product else "实战\n方法"
    portrait_layer = cutout or portrait
    image = f'<img src="{escape(background)}" alt="">' if background else '<div class="cover-paper"></div>'
    person = f'<img src="{escape(portrait_layer)}" alt="人物前景">' if portrait_layer else '<div class="portrait-fallback">人物前景</div>'
    heading = "<br>".join(escape(line) for line in lines[:2])
    return _document(f"""
body{{height:100vh;background:#f3e8d5;overflow:hidden}}.depth{{position:relative;height:100%}}
.depth-bg{{position:absolute;inset:0;z-index:1}}.depth-bg img,.cover-paper{{width:100%;height:100%;object-fit:cover;background:linear-gradient(120deg,#e8d2af,#b58d68)}}
.depth-keyword{{position:absolute;z-index:2;right:74px;top:126px;color:#fff;font:900 126px/.94 {SERIF};text-shadow:0 3px 12px #000;white-space:pre-line;text-align:right}}
.depth-portrait{{position:absolute;z-index:3;right:10%;bottom:0;width:68%;height:72%;object-fit:contain;object-position:right bottom;filter:drop-shadow(0 12px 18px #0006)}}
.portrait-fallback{{position:absolute;z-index:3;right:12%;bottom:120px;color:#fff;font-size:30px}}
.depth-title{{position:absolute;z-index:4;left:62px;top:300px;writing-mode:vertical-rl;color:#fff;-webkit-text-stroke:3px #111;text-shadow:0 3px 8px #000;font:900 72px/1.15 {SERIF};letter-spacing:8px}}
.depth-badge{{position:absolute;z-index:4;right:66px;bottom:92px;color:#fff;background:#111c;padding:14px 20px;border-radius:9px;font-size:30px}}
""", f'<main class="depth" data-layer-order="1,2,3,4"><div class="depth-bg">{image}</div><div class="depth-keyword">{escape(keyword)}</div><div class="depth-portrait">{person}</div><div class="depth-title">{heading}</div><div class="depth-badge">实战指南</div></main>')


def _cover(page, product: str, title: str, image: str, path: Path, height: int, *, style: str = "editorial",
           portrait_image: str = "", portrait_cutout_image: str = "", warnings: list[str] | None = None):
    page.set_viewport_size({"width": WIDTH, "height": height})
    title = normalize_fullwidth_punctuation(title)
    if style == "portrait_depth":
        cutout = _portrait_data(portrait_cutout_image)
        portrait = _portrait_data(portrait_image)
        if portrait_image and not cutout:
            try:
                import rembg  # type: ignore  # optional local dependency
                del rembg
            except ImportError:
                if warnings is not None:
                    warnings.append("未安装 rembg，已使用普通人像图作为前景，封面仍可正常生成。")
        _set_page(page, portrait_depth_html(product, title, image, portrait, cutout, height))
        page.screenshot(path=path, animations="disabled")
        return
    lower = f'<img src="{image}" alt="">' if image else '<div class="paper"></div>'
    lines = re.split(r"(?<=[，。？！])(?![，。？！])|[\r\n]+", title)
    heading = "<br>".join(escape(line.strip()) for line in lines if line.strip())
    _set_page(page, _document("""
body{height:100vh;display:flex;flex-direction:column;background:#f3e8d5}
header{flex:none;min-height:42vh;padding:152px 70px 18px}
@media(min-height:1600px){header{min-height:0}}
img,.paper{display:block;flex:1;min-height:0;width:100%;object-fit:cover;object-position:center 65%}
@media(aspect-ratio:3/4){body>img{object-position:50% 38%}}
.paper{background:linear-gradient(120deg,#ebd6b3,#d3ae80)}
article{padding:35px 27px 42px;background:#fdf3df;
border-top:8px solid #7f3e2b;box-shadow:0 10px 36px #40271630}
p{font-size:31px;line-height:1.3;margin:0 0 16px;color:#79402b;font-weight:650}
h1{font:900 clamp(61px,8.4vw,90px)/1.13 "Songti SC","Noto Serif CJK SC",serif;margin:0;line-break:strict;overflow-wrap:anywhere}
""", f'<header><article><p>{escape(product)}</p><h1>{heading}</h1></article></header>{lower}'))
    page.screenshot(path=path, animations="disabled")


def _subtitle(page, lines: tuple[str, ...], path: Path):
    page.set_viewport_size({"width": WIDTH, "height": 300})
    body = '<div id="sub">' + "<br>".join(escape(line) for line in lines) + "</div>"
    _set_page(page, _document("""
#sub{display:inline-block;color:#fff8e7;background:rgba(33,22,15,.92);padding:13px 24px;border-radius:18px;
font-size:53px;font-weight:750;line-height:1.25;text-align:center;white-space:nowrap}
""", body))
    subtitle = page.locator("#sub")
    box = subtitle.bounding_box()
    if not box or box["width"] > 885.0 or box["height"] > 161:
        raise RuntimeError("字幕超出本地视频安全区。")
    subtitle.screenshot(path=path, omit_background=True)


def _encode(script, stills, subtitles, track, path):
    inputs = []
    filters = []
    video_labels = []
    for index, (beat, still) in enumerate(zip(script.beats, stills, strict=True)):
        frames = (beat.end - beat.start) * FPS
        inputs.extend(["-i", still])
        zoom = "1" if index == 1 else f"1+min(on,{frames - 1})*0.00045"
        filters.append(f"[{index}:v]scale=2160:3840,setsar=1,zoompan=z='{zoom}':x='iw/2-iw/zoom/2':"
                       f"y='(ih-ih/zoom)*{EDITORIAL_TOP}/{HEIGHT}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p[v{index}]")
        video_labels.append(f"[v{index}]")
    filters.append(f"{''.join(video_labels)}concat=n={len(stills)}:v=1:a=0[cut]")
    previous = "cut"
    for index, (event, image) in enumerate(subtitles):
        inputs.extend(["-i", image])
        label = f"s{index}"
        filters.append(f"[{previous}][{len(stills) + index}:v]overlay=x='55+(885-overlay_w)/2':"
                       f"y='1560-overlay_h':enable='{event.enable}'[{label}]")
        previous = label
    _media("ffmpeg", "-v", "error", "-y", "-filter_complex_threads", "1", *inputs, "-i", track,
           "-filter_complex", ";".join(filters), "-map", f"[{previous}]", "-map", f"{len(stills) + len(subtitles)}:a:0",
           "-c:v", "libx264", "-preset", "veryfast", "-threads", "4", "-crf", "23", "-maxrate", "1550k",
           "-bufsize", "3100k", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
           "-t", str(script.duration_seconds), path)


def _verify_video(path: Path, duration: int):
    info = json.loads(_media("ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path))
    video = next((v for v in info["streams"] if v["codec_type"] == "video"), {})
    audio = next((a for a in info["streams"] if a["codec_type"] == "audio"), {})
    if (video.get("width"), video.get("height"), video.get("r_frame_rate"), video.get("codec_name"),
            audio.get("codec_name")) != (WIDTH, HEIGHT, "30/1", "h264", "aac"):
        raise RuntimeError("成片宽高、帧率或声画编码校验失败。")
    if not math.isclose(float(info["format"]["duration"]), duration, abs_tol=0.05):
        raise RuntimeError("成片时长与分镜未对齐。")
    size = path.stat().st_size
    if size > 15_000_000:
        raise RuntimeError("成片超过 15 MB。")
    return size


def render_videos(brief: ProductBrief, report: StrategyReport, out_dir: Path, *, tts: str,
                  cover_style: str = "editorial") -> BackendResult:
    missing = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
    if missing:
        return BackendResult("needs_configuration", "本地成片需要 " + "、".join(missing) + "，FFmpeg 须包含 libx264 与 AAC。")
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        return BackendResult("needs_configuration", "本地成片需要安装 Playwright 和 Chromium。")
    if tts not in {"auto", "edge", "silent"}:
        raise ValueError("TTS 模式须为 auto、edge 或 silent")
    warnings = []
    config = {}
    if tts == "auto":
        try:
            config = _config()
        except (OSError, UnicodeError):
            pass
        mode = "volc" if config.get("VOLC_SPEECH_API_KEY") else "silent"
        if mode == "silent":
            warnings.append("豆包 Seed-TTS 2.0 凭证不可用，已使用静音音轨。")
    else:
        mode = tts
    product = brief.product_name
    assets = _photo_assets(brief)
    if not assets:
        warnings.append("缺少可读取的产品图，成片仅作带字幕的排版预览。")
    files = []
    records = []
    out_dir.mkdir(parents=True, exist_ok=True)
    video_dir = out_dir / "videos"
    qa_dir = out_dir / "video_qa"
    cover_dir = out_dir / "covers"
    for directory in (video_dir, qa_dir, cover_dir):
        directory.mkdir(exist_ok=True)
    try:
        with TemporaryDirectory(prefix="growth-video-", dir=out_dir) as temp:
            work = Path(temp)
            locked = []
            # Narration and subtitle boundaries are final before any visual rendering starts.
            for index, script in enumerate(report.scripts, 1):
                audio_dir = work / str(index)
                audio_dir.mkdir()
                voice = mode
                try:
                    track, events = _audio_for_script(script, mode, config, audio_dir)
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                    if mode == "silent":
                        raise
                    warnings.append(f"脚本 {index:02d} 配音不可用或时长不合适，已使用静音音轨。")
                    voice = "silent"
                    track, events = _audio_for_script(script, voice, config, audio_dir)
                locked.append((track, events, voice))
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page()
                for label, height in COVER_SIZES.items():
                    target = cover_dir / f"cover_{label}.png"
                    _cover(page, product, report.scripts[0].title, assets[0][1] if assets else "", target, height,
                           style=cover_style, portrait_image=brief.portrait_image,
                           portrait_cutout_image=brief.portrait_cutout_image, warnings=warnings)
                    files.append(target)
                still_cache = {}
                subtitle_cache = {}
                for index, (script, (track, events, voice)) in enumerate(zip(report.scripts, locked, strict=True), 1):
                    stills = []
                    opening_index = (index - 1) % len(assets) if assets else 0
                    opening = assets[opening_index][1] if assets else ""
                    next_assets = assets[opening_index + 1:] + assets[:opening_index]
                    mg_reference = next((uri for _, uri in next_assets if uri != opening), opening)
                    for beat_index, beat in enumerate(script.beats):
                        if beat_index == 0:
                            uri = opening
                        elif beat_index == 1:
                            uri = mg_reference
                        else:
                            uri = _photo_for_beat(assets, beat.visual_action)
                        cache_key = (uri, beat_index, script.title if beat_index == 1 else "")
                        if cache_key not in still_cache:
                            asset = work / f"still_{len(still_cache)}.png"
                            if beat_index == 1:
                                page.set_viewport_size({"width": WIDTH, "height": HEIGHT})
                                _set_page(page, comparison_mg_html(script, uri))
                                page.screenshot(path=asset, animations="disabled")
                            else:
                                _still(page, product, uri, asset, script, beat_index)
                            still_cache[cache_key] = asset
                        stills.append(still_cache[cache_key])
                    for event in events:
                        if event.lines not in subtitle_cache:
                            target = work / f"subtitle_{len(subtitle_cache)}.png"
                            _subtitle(page, event.lines, target)
                            subtitle_cache[event.lines] = target
                    stem = f"video_{index:02d}_{SLUGS[script.template]}"
                    target = video_dir / f"{stem}.mp4"
                    temporary = work / f"{stem}.mp4"
                    _encode(script, stills, [(event, subtitle_cache[event.lines]) for event in events], track, temporary)
                    size = _verify_video(temporary, script.duration_seconds)
                    temporary.replace(target)
                    files.append(target)
                    frames = []
                    for beat_index, beat in enumerate(script.beats, 1):
                        qa = qa_dir / f"{stem}_shot_{beat_index:02d}.png"
                        timestamp = beat.start + min(0.8, (beat.end - beat.start) / 2)
                        _media("ffmpeg", "-v", "error", "-y", "-ss", str(timestamp), "-i", target, "-frames:v", "1", qa)
                        frames.append(str(qa.relative_to(out_dir)))
                        files.append(qa)
                    records.append({"video": str(target.relative_to(out_dir)), "size_bytes": size, "tts": voice,
                                    "duration_seconds": script.duration_seconds, "qa": frames,
                                    "subtitle_windows": [{"start_frame": e.start_frame, "end_frame": e.end_frame,
                                                          "enable": e.enable} for e in events]})
                browser.close()
    except (Error, RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        message = str(exc) if type(exc) is RuntimeError else "请检查 Chromium、媒体依赖和输出目录权限。"
        return BackendResult("failed", f"本地渲染未完成。{message}", files, warnings)
    files.append(write_json(video_dir / "manifest.json", {"fps": FPS, "width": WIDTH, "height": HEIGHT, "videos": records}))
    return BackendResult("rendered", "回看成片与抽帧，核对素材、字幕、封面和配音后可用 MP4。", files, warnings)
