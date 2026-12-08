"""本地配音定轴，之后交给 Chromium 和 FFmpeg 完成成片与质检。"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
import uuid
import wave
from array import array
from dataclasses import dataclass
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from .models import Beat, ProductBrief, StrategyReport, VideoScript, image_data_uri, json_text, write_json
from .strategy_engine import MISTAKE_BOOK_COMPARISON
from .video_backends import BackendResult, SLUGS


FPS = 30
WIDTH, HEIGHT = 1080, 1920
EDITORIAL_TOP = 168
SUBTITLE_BASELINE = 1560
SUBTITLE_MAX_HEIGHT = 161
SAMPLE_RATE = 48000
BREATH_SECONDS = 0.25
TAIL_SECONDS = 0.35
MAX_GAP_SECONDS = 0.40
FADE_SECONDS = 0.25
COVER_SIZES = {"3x4": 1440, "9x16": 1920}
SPEAKER = "zh_male_m191_uranus_bigtts"
TTS_KEYS = {"VOLC_SPEECH_API_KEY", "VOLC_SPEECH_HOST", "VOLC_SPEECH_SPEAKER_ID"}
FONT = '"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif'
SERIF = '"Songti SC","Noto Serif CJK SC",serif'
WARM_YELLOW = "#F6D27A"
STATIC_PHOTO_ROLES = {"workflow_demo", "result_evidence"}


def normalize_fullwidth_punctuation(text: str) -> str:
    """封面标题统一使用中文全角问号和感叹号。"""
    return text.replace("?", "？").replace("!", "！")


def comparison_mg_html(script: VideoScript, reference_uri: str = "") -> str:
    """返回第二转折段使用的 1080×1920 黑底双卡切镜。"""
    comparison = next((beat for beat in script.beats if beat.visual_role == "comparison_mg"), script.beats[1])
    title = tuple(comparison.value_capsule) or ("旧做法卡在哪？", "用产品把结果做出来")
    if title == MISTAKE_BOOK_COMPARISON:
        keyword_left, keyword_right = "手抄本", "AI 错题本"
        subtitle_left, subtitle_right = "费时间，娃扫一眼就忘", "3 秒建档，直出空白卷"
    else:
        keyword_left, keyword_right = "旧做法", "新做法"
        output = next((beat.value_capsule[0].removeprefix("③ ") for beat in script.beats
                       if beat.visual_role == "result_evidence" and beat.value_capsule), "")
        subtitle_left, subtitle_right = "卡住要回头补", output or "操作结果能核对"
    title_html = "".join(f"<span>{escape(line)}</span>" for line in title)
    icon = '<svg class="mg-icon" viewBox="0 0 96 96" aria-hidden="true"><path d="M20 24h56v48H20zM30 16h36M32 40h32M32 54h20"/><circle cx="68" cy="68" r="10"/></svg>'
    image = f'<img class="mg-broll" src="{escape(reference_uri)}" alt="画中画产品参考图">' if reference_uri else '<div class="mg-broll placeholder">产品画面</div>'
    return _document(f"""
body{{width:1080px;height:1920px;background:#050505;color:#fff;overflow:hidden}}
.mg{{position:relative;width:100%;height:100%;padding:168px 145px 340px 125px;display:flex;flex-direction:column;align-items:center}}
.mg-title{{max-width:100%;margin:0 0 110px;padding:16px 28px;background:rgba(32,35,44,.78);border-radius:34px;
text-align:center;font:900 58px/1.18 {SERIF};letter-spacing:1px;overflow-wrap:anywhere}}
.mg-title span{{display:block}}.mg-title span:first-child{{color:{WARM_YELLOW}}}.mg-title span:last-child{{color:#fff}}
.mg-cards{{display:flex;gap:30px;width:100%;justify-content:center}}
.mg-card{{width:390px;height:740px;border-radius:34px;background:linear-gradient(160deg,#252525,#111);padding:34px 28px;display:flex;flex-direction:column;align-items:center;box-shadow:0 18px 48px #0008;overflow:hidden}}
.mg-card.right{{background:linear-gradient(160deg,#28251f,#111)}}
.mg-icon,.mg-broll{{height:300px;flex:none;margin-bottom:36px}}
.mg-icon{{width:126px;fill:none;stroke:{WARM_YELLOW};stroke-width:5;filter:drop-shadow(0 0 14px #f6d27a88)}}
.mg-broll{{width:330px;object-fit:cover;border-radius:22px}}.placeholder{{display:grid;place-items:center;background:#333;color:#aaa;font-size:25px}}
.mg-keyword{{font:900 62px/1 {SERIF};letter-spacing:1px}}.mg-sub{{margin-top:24px;color:#fff;font-size:31px;line-height:1.3;text-align:center;overflow-wrap:anywhere}}
""", f'<main class="mg" data-safe-top="168" data-safe-right="145" data-safe-bottom="320"><h1 class="mg-title">{title_html}</h1><div class="mg-cards"><section class="mg-card">{icon}<strong class="mg-keyword">{escape(keyword_left)}</strong><small class="mg-sub">{escape(subtitle_left)}</small></section><section class="mg-card right">{image}<strong class="mg-keyword">{escape(keyword_right)}</strong><small class="mg-sub">{escape(subtitle_right)}</small></section></div></main>')


def editorial_layers(product: str, uri: str, script: VideoScript, beat_index: int) -> str:
    beat = script.beats[beat_index]
    show_full_photo = beat.visual_role in STATIC_PHOTO_ROLES
    opening = beat.visual_role == "pain_scene" or beat_index == 0 and not beat.visual_role
    closing = beat.visual_role == "lifestyle_cta" or beat_index == len(script.beats) - 1 and not beat.visual_role
    capsule = beat.value_capsule
    if not capsule:
        statement = beat.dialogue.partition("评论区留")[0].split("。", 1)[0]
        capsule = [statement, f"用{product}，看这一步怎么做"] if opening else [statement]
    image = f'<img src="{escape(uri)}" alt="">' if uri else f'<div class="paper">{escape(product)}</div>'
    if len(capsule) == 2:
        value = f'<span class="editorial-value-main">{escape(capsule[0])}</span><span class="editorial-value-sub">{escape(capsule[1])}</span>'
    else:
        value = escape(" · ".join(capsule))
    layers = f'<div class="editorial-value">{value}</div>' if value else ""
    if closing:
        comment = re.search(r"评论区留([^，。]+)，(领[^。！？]+)", beat.dialogue)
        if comment:
            cta = f"评论区留【{comment[1]}】{comment[2]}"
            layers += f'<div class="editorial-cta"><span>{escape(cta)}</span></div>'
    # Keep the photo above two-line subtitles, regardless of the capsule height.
    photo_bottom = HEIGHT - SUBTITLE_BASELINE + SUBTITLE_MAX_HEIGHT + 8
    layout = "editorial editorial-evidence" if show_full_photo else "editorial editorial-pain" if opening else "editorial"
    safe_bottom = photo_bottom if show_full_photo or opening else 340
    return _document(f"""
body{{width:1080px;height:1920px;background:#e7d8bd;overflow:hidden}}
.editorial{{position:relative;height:100%;padding:{EDITORIAL_TOP}px 140px 340px 115px}}.editorial-media{{position:absolute;inset:0;z-index:0}}
.editorial-media img,.editorial-media .paper{{width:100%;height:100%;object-fit:cover;filter:saturate(.88) brightness(.82)}}
.editorial-value{{position:relative;z-index:2;width:fit-content;max-width:100%;
margin-inline:auto;padding:8px 22px;background:rgba(18,22,30,.86);border-radius:999px;text-align:center;color:#fff;
font-size:36px;font-weight:750;line-height:1.18;overflow-wrap:anywhere;text-wrap:balance}}
.editorial-pain .editorial-value{{padding:18px 34px;border-radius:24px}}
.editorial-value-main{{display:block;color:{WARM_YELLOW};font-size:54px;font-weight:900}}
.editorial-value-sub{{display:block;color:#fff;font-size:39px;margin-top:6px}}
.editorial-cta{{position:absolute;z-index:2;bottom:558px;left:55px;width:885px;text-align:center;color:#fff8e7;font-size:42px;font-weight:650}}
.editorial-cta span{{background:#2b2017ee;border-radius:48px;padding:16px 32px;display:inline-block;max-width:100%}}
.editorial-evidence,.editorial-pain{{display:flex;flex-direction:column;padding-bottom:{photo_bottom}px;
background:linear-gradient(145deg,#f1e4cf,#c4a17d)}}
.editorial-evidence .editorial-media,.editorial-pain .editorial-media{{position:relative;inset:auto;flex:1;min-height:0;
display:flex;align-items:center;justify-content:center}}
.editorial-evidence .editorial-media{{margin:8px -108px 0 -83px}}
.editorial-pain .editorial-media{{margin-top:30px}}
.editorial-evidence .editorial-media img,.editorial-pain .editorial-media img{{width:auto;height:auto;max-width:100%;max-height:100%;
object-fit:contain;filter:none;box-shadow:0 8px 24px #432c2033}}
""", f'<main class="{layout}" data-safe-top="{EDITORIAL_TOP}" data-safe-bottom="{safe_bottom}" data-safe-right="140">{layers}<div class="editorial-media">{image}</div></main>')


@dataclass(frozen=True)
class Subtitle:
    start: float
    end: float
    lines: tuple[str, ...]

    @property
    def start_frame(self) -> int:
        return math.ceil(self.start * FPS - 1e-9)

    @property
    def end_frame(self) -> int:
        return math.ceil(self.end * FPS - 1e-9)

    @property
    def enable(self) -> str:
        return f"gte(t,{self.start:.9f})*lt(t,{self.end:.9f})"


def subtitle_events(text: str, start: float, finish: float) -> list[Subtitle]:
    limit = 15
    punctuation = "，。？！；、："
    clause_break = re.compile(rf"(?<=[{punctuation}])(?![{punctuation}])")
    groups = []
    for sentence in re.split(rf"(?<=[。？！；])(?![{punctuation}])", re.sub(r"\s+", "", text)):
        if not sentence:
            continue
        lines = [""]
        for clause in clause_break.split(sentence):
            if lines[-1] and len(lines[-1]) + len(clause) > limit:
                lines.append("")
            while len(clause) > limit:
                # Keep a final character and its punctuation from sitting alone.
                split = min(limit, len(clause) - 3)
                lines[-1] = clause[:split]
                lines.append("")
                clause = clause[split:]
            lines[-1] += clause
        # Fit whole sentences together when both take one line.
        if len(lines) == 1 and groups and len(groups[-1]) == 1:
            groups[-1] += tuple(lines)
        else:
            groups.extend(tuple(lines[i:i + 2]) for i in range(0, len(lines), 2))
    if not groups:
        return []
    interval = finish - start
    if interval * FPS + 1e-9 < len(groups):
        raise ValueError("字幕区间过短，无法给每屏分配独立画格。")
    counts = [sum(map(len, group)) for group in groups]
    total = sum(counts)
    result = []
    cursor, consumed = start, 0
    for index, (group, weight) in enumerate(zip(groups, counts, strict=True), 1):
        consumed += weight
        ideal = start + interval * consumed / total
        latest = finish - (len(groups) - index) / FPS
        boundary = finish if index == len(groups) else min(max(ideal, cursor + 1 / FPS), latest)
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


def _synthesize_voice(dialogue: str, mode: str, config: dict, work: Path) -> bytes:
    raw = work / "voice.mp3"
    pcm = work / "voice.wav"
    if mode == "volc":
        raw.write_bytes(_volc_audio(dialogue, config))
    else:
        edge = shutil.which("edge-tts")
        args = [edge] if edge else ["uvx", "--from", "edge-tts", "edge-tts"]
        _media(args[0], *args[1:], "--voice", "zh-CN-YunxiNeural", "--text", dialogue, "--write-media", raw)
    _media("ffmpeg", "-v", "error", "-y", "-i", raw, "-ac", "1", "-ar", str(SAMPLE_RATE),
           "-af", "highpass=f=65", "-c:a", "pcm_s16le", pcm)
    with wave.open(str(pcm), "rb") as audio:
        return audio.readframes(audio.getnframes())


def _trim_voice(data: bytes) -> tuple[bytes, int, int, int]:
    """Keep 10 ms of room around speech and shorten only interior silences over the limit."""
    samples = array("h", data)
    if sys.byteorder != "little":
        samples.byteswap()
    threshold = round(32768 * 10 ** (-48 / 20))
    guard = round(0.01 * SAMPLE_RATE)
    breath = round(BREATH_SECONDS * SAMPLE_RATE)
    limit = round(MAX_GAP_SECONDS * SAMPLE_RATE)
    first = next((i for i, value in enumerate(samples) if abs(value) >= threshold), None)
    if first is None:
        raise RuntimeError("配音未检测到有效人声。")
    last = len(samples) - next(i for i, value in enumerate(reversed(samples)) if abs(value) >= threshold)
    start, end = max(0, first - guard), min(len(samples), last + guard)
    pieces = []
    cursor, previous, longest = start, first, 0
    for index in range(first + 1, last):
        if abs(samples[index]) < threshold:
            continue
        pause = index - previous - 1
        if pause > limit:
            cut = previous + 1 + breath // 2
            pieces.append(data[cursor * 2:cut * 2])
            cursor = cut + pause - breath
            pause = breath
        longest = max(longest, pause)
        previous = index
    pieces.append(data[cursor * 2:end * 2])
    return b"".join(pieces), first - start, end - last, longest


@dataclass(frozen=True)
class Shot:
    start: float
    voice_end: float
    end: float


@dataclass(frozen=True)
class AudioTimeline:
    track: Path
    shots: list[Shot]
    subtitles: list[Subtitle]
    max_gap_seconds: float

    @property
    def duration_seconds(self) -> float:
        return self.shots[-1].end

    @property
    def shot_durations(self) -> list[float]:
        return [shot.end - shot.start for shot in self.shots]


def _audio_for_script(script: VideoScript, mode: str, config: dict, work: Path) -> AudioTimeline:
    narration = work / "narration.wav"
    shots, subtitles = [], []
    cursor = last_trailing = previous_gap = max_gap = 0
    with wave.open(str(narration), "wb") as output:
        output.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        for index, beat in enumerate(script.beats, 1):
            leading = trailing = 0
            if mode == "silent":
                spoken = (beat.end - beat.start) * SAMPLE_RATE
                data, gap = bytes(spoken * 2), 0
            else:
                data, leading, trailing, interior_gap = _trim_voice(_synthesize_voice(beat.dialogue, mode, config, work))
                spoken = len(data) // 2
                gap = round((TAIL_SECONDS if index == len(script.beats) else BREATH_SECONDS) * SAMPLE_RATE)
                max_gap = max(max_gap, last_trailing + previous_gap + leading, interior_gap)
                last_trailing, previous_gap = trailing, gap
            output.writeframesraw(data)
            output.writeframesraw(bytes(gap * 2))
            shot = Shot(cursor / SAMPLE_RATE, (cursor + spoken - trailing) / SAMPLE_RATE,
                        (cursor + spoken + gap) / SAMPLE_RATE)
            shots.append(shot)
            subtitles.extend(subtitle_events(beat.dialogue, (cursor + leading) / SAMPLE_RATE, shot.voice_end))
            cursor += spoken + gap
    max_gap_seconds = max(max_gap, last_trailing + previous_gap) / SAMPLE_RATE
    return AudioTimeline(narration, shots, subtitles, max_gap_seconds)


def _photo_assets(brief: ProductBrief) -> list[tuple[str, str]]:
    result = []
    for path in map(Path, brief.product_images):
        try:
            uri = image_data_uri(path)
        except (OSError, ValueError):
            uri = ""
        result.append((path.stem, uri))
    return result


def _photo_for_beat(assets: list[tuple[str, str]], beat: Beat) -> str:
    if beat.visual_role:
        role = "result_evidence" if beat.visual_role == "comparison_mg" else beat.visual_role
        pattern, position = {
            "pain_scene": (r"^01_", 0),
            "workflow_demo": (r"phone|group|chat|workflow", 1 if len(assets) >= 4 else len(assets)),
            "result_evidence": (r"print|a4|result", 2 if len(assets) >= 4 else 1),
            "lifestyle_cta": (r"relax|evening|cta", len(assets) - 1),
        }[role]
        fallback = assets[position][1] if 0 <= position < len(assets) else ""
        return next((uri for name, uri in assets if uri and re.search(pattern, name, re.I)), fallback)
    if re.search(r"打印|出纸", beat.visual_action):
        for name, uri in assets:
            if uri and re.search(r"print|打印|出纸", name, re.I):
                return uri
    return next((uri for _, uri in assets if uri), "")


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
    if not box or box["width"] > 885.0 or box["height"] > SUBTITLE_MAX_HEIGHT:
        raise RuntimeError("字幕超出本地视频安全区。")
    subtitle.screenshot(path=path, omit_background=True)


def _encode(script: VideoScript, stills: list[Path], subtitles: list[tuple[Subtitle, Path]],
            timeline: AudioTimeline, mode: str, bgm: Path | None, path: Path):
    inputs = []
    filters = []
    fade_frames = round(FADE_SECONDS * FPS)
    for index, (beat, shot, still) in enumerate(zip(script.beats, timeline.shots, stills, strict=True)):
        offset = round(shot.start * FPS) - (fade_frames if index else 0)
        frames = round(shot.end * FPS) - offset
        if beat.visual_role in STATIC_PHOTO_ROLES:
            inputs.extend(["-framerate", str(FPS), "-i", still])
            filters.append(f"[{index}:v]setsar=1,loop=loop={frames - 1}:size=1:start=0,format=yuv420p[v{index}]")
        else:
            inputs.extend(["-i", still])
            zoom = "1" if beat.visual_role == "comparison_mg" else f"1+min(on,{frames - 1})*0.00045"
            filters.append(f"[{index}:v]scale=2160:3840,setsar=1,zoompan=z='{zoom}':x='iw/2-iw/zoom/2':"
                           f"y='(ih-ih/zoom)*{EDITORIAL_TOP}/{HEIGHT}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p[v{index}]")
    previous = "v0"
    for index, shot in enumerate(timeline.shots[1:], 1):
        # Add pre-roll to the incoming still so each fade overlaps the outgoing pause.
        offset = (round(shot.start * FPS) - fade_frames) / FPS
        label = f"cut{index}"
        filters.append(f"[{previous}][v{index}]xfade=transition=fade:duration={FADE_SECONDS}:offset={offset:.9f}[{label}]")
        previous = label
    for index, (event, image) in enumerate(subtitles):
        inputs.extend(["-i", image])
        label = f"s{index}"
        filters.append(f"[{previous}][{len(stills) + index}:v]overlay=x='55+(885-overlay_w)/2':"
                       f"y='{SUBTITLE_BASELINE}-overlay_h':enable='{event.enable}'[{label}]")
        previous = label
    duration = timeline.duration_seconds
    audio_index = len(stills) + len(subtitles)
    inputs.extend(["-i", timeline.track])
    audio = f"{audio_index}:a:0"
    if mode != "silent" or bgm:
        if bgm:
            inputs.extend(["-stream_loop", "-1", "-i", bgm])
        else:
            # Three quiet, phase-shifted tones form a warm sustained chord.
            inputs.extend(["-f", "lavfi", "-i", "aevalsrc=0.32*sin(2*PI*146.83*t)"
                           "+0.18*sin(2*PI*185*t+0.7)+0.16*sin(2*PI*220*t+1.2):s=48000"])
        normalize = "loudnorm=I=-16:TP=-1.5:LRA=11," if mode != "silent" else ""
        filters.extend([
            f"[{audio}]{normalize}aformat=sample_rates={SAMPLE_RATE}:channel_layouts=mono[voice]",
            f"[{audio_index + 1}:a:0]aformat=sample_rates={SAMPLE_RATE}:channel_layouts=mono,volume=0.035,"
            f"atrim=duration={duration:.9f},afade=t=in:d=0.55,afade=t=out:st={max(0, duration - 0.65):.9f}:d=0.65[bed]",
            "[voice][bed]amix=inputs=2:duration=first:normalize=0[mix]",
        ])
        audio = "[mix]"
    _media("ffmpeg", "-v", "error", "-y", "-filter_complex_threads", "1", *inputs,
           "-filter_complex", ";".join(filters), "-map", f"[{previous}]", "-map", audio,
           "-c:v", "libx264", "-preset", "veryfast", "-threads", "4", "-crf", "23", "-maxrate", "1550k",
           "-bufsize", "3100k", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
           "-t", f"{duration:.9f}", path)


def _verify_video(path: Path, duration: float) -> tuple[int, float]:
    info = json.loads(_media("ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path))
    video = next((v for v in info["streams"] if v["codec_type"] == "video"), {})
    audio = next((a for a in info["streams"] if a["codec_type"] == "audio"), {})
    if (video.get("width"), video.get("height"), video.get("r_frame_rate"), video.get("codec_name"),
            audio.get("codec_name")) != (WIDTH, HEIGHT, "30/1", "h264", "aac"):
        raise RuntimeError("成片宽高、帧率或声画编码校验失败。")
    actual_duration = float(info["format"]["duration"])
    if not math.isclose(actual_duration, duration, abs_tol=0.05):
        raise RuntimeError("成片时长与分镜未对齐。")
    size = path.stat().st_size
    if size > 15_000_000:
        raise RuntimeError("成片超过 15 MB。")
    return size, actual_duration


def render_videos(brief: ProductBrief, report: StrategyReport, out_dir: Path, *, tts: str,
                  cover_style: str = "editorial", bgm: Path | None = None) -> BackendResult:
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
    configured_bgm = os.getenv("JC_VIDEO_BGM", "").strip()
    if bgm is None and configured_bgm:
        bgm = Path(configured_bgm)
    if bgm is not None:
        bgm = bgm.expanduser().resolve()
        if not bgm.is_file():
            return BackendResult("needs_configuration", "找不到指定的本地配乐文件。")
    if tts == "auto":
        try:
            config = _config()
        except (OSError, UnicodeError):
            pass
        if not config.get("VOLC_SPEECH_API_KEY"):
            return BackendResult("needs_configuration", "豆包 Seed-TTS 2.0 凭证不可用。可改用 --tts edge 或 --tts silent。")
        mode = "volc"
    else:
        mode = tts
    product = brief.product_name
    assets = _photo_assets(brief)
    cover_photo = next((uri for _, uri in assets if uri), "")
    if not cover_photo:
        warnings.append("缺少可读取的产品图，成片仅作带字幕的排版预览。")
    elif any(not _photo_for_beat(assets, beat) for script in report.scripts for beat in script.beats):
        warnings.append("有分镜缺少可读取的参考图，相应镜头使用预览底板。")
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
                try:
                    locked.append(_audio_for_script(script, mode, config, audio_dir))
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                    detail = f"{exc}" if type(exc) is RuntimeError else "请检查配音配置和音频格式。"
                    raise RuntimeError(f"脚本 {index:02d} 音频处理失败。{detail}") from exc
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page()
                for label, height in COVER_SIZES.items():
                    target = cover_dir / f"cover_{label}.png"
                    _cover(page, product, report.scripts[0].title, cover_photo, target, height,
                           style=cover_style, portrait_image=brief.portrait_image,
                           portrait_cutout_image=brief.portrait_cutout_image, warnings=warnings)
                    files.append(target)
                still_cache = {}
                subtitle_cache = {}
                for index, (script, timeline) in enumerate(zip(report.scripts, locked, strict=True), 1):
                    stills = []
                    for beat_index, beat in enumerate(script.beats):
                        uri = _photo_for_beat(assets, beat)
                        capsules = (tuple(tuple(b.value_capsule) for b in script.beats)
                                    if beat.visual_role == "comparison_mg" else tuple(beat.value_capsule))
                        cache_key = (uri, beat.visual_role or beat_index, beat.dialogue, capsules)
                        if cache_key not in still_cache:
                            asset = work / f"still_{len(still_cache)}.png"
                            if beat.visual_role == "comparison_mg":
                                page.set_viewport_size({"width": WIDTH, "height": HEIGHT})
                                _set_page(page, comparison_mg_html(script, uri))
                                page.screenshot(path=asset, animations="disabled")
                            else:
                                _still(page, product, uri, asset, script, beat_index)
                            still_cache[cache_key] = asset
                        stills.append(still_cache[cache_key])
                    for event in timeline.subtitles:
                        if event.lines not in subtitle_cache:
                            target = work / f"subtitle_{len(subtitle_cache)}.png"
                            _subtitle(page, event.lines, target)
                            subtitle_cache[event.lines] = target
                    stem = f"video_{index:02d}_{SLUGS[script.template]}"
                    target = video_dir / f"{stem}.mp4"
                    temporary = work / f"{stem}.mp4"
                    _encode(script, stills, [(event, subtitle_cache[event.lines]) for event in timeline.subtitles],
                            timeline, mode, bgm, temporary)
                    size, actual_duration = _verify_video(temporary, timeline.duration_seconds)
                    temporary.replace(target)
                    files.append(target)
                    frames = []
                    for beat_index, shot in enumerate(timeline.shots, 1):
                        qa = qa_dir / f"{stem}_shot_{beat_index:02d}.png"
                        timestamp = shot.start + min(0.8, (shot.voice_end - shot.start) / 2)
                        _media("ffmpeg", "-v", "error", "-y", "-ss", str(timestamp), "-i", target, "-frames:v", "1", qa)
                        frames.append(str(qa.relative_to(out_dir)))
                        files.append(qa)
                    records.append({"video": str(target.relative_to(out_dir)), "size_bytes": size, "tts": mode,
                                    "duration_seconds": round(actual_duration, 2),
                                    "max_gap_seconds": round(timeline.max_gap_seconds, 2) if mode != "silent" else None,
                                    "shot_durations": [round(duration, 3) for duration in timeline.shot_durations], "qa": frames,
                                    "subtitle_windows": [{"start_frame": e.start_frame, "end_frame": e.end_frame,
                                                          "enable": e.enable} for e in timeline.subtitles]})
                browser.close()
    except (Error, RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        message = str(exc) if type(exc) is RuntimeError else "请检查 Chromium、媒体依赖和输出目录权限。"
        return BackendResult("failed", f"本地渲染未完成。{message}", files, warnings)
    files.append(write_json(video_dir / "manifest.json", {"fps": FPS, "width": WIDTH, "height": HEIGHT, "videos": records}))
    return BackendResult("rendered", "回看成片与抽帧，核对素材、字幕、封面和配音后可用 MP4。", files, warnings)
