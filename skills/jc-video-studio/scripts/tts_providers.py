"""Narration providers and the shared 44.1 kHz mono audio pipeline."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import uuid
import wave

SAMPLE_RATE = 44100
PROVIDERS = {"edge", "volcengine", "minimax", "custom_audio"}
CLOUD_KEYS = {
    "volcengine": ("VOLC_TTS_APPID", "VOLC_TTS_TOKEN", "VOLC_TTS_CLUSTER", "VOLC_TTS_VOICE_TYPE"),
    "minimax": ("MINIMAX_API_KEY", "MINIMAX_GROUP_ID", "MINIMAX_VOICE_ID"),
}
DEFAULT_VOICE = "zh-CN-YunxiNeural"
AUDIO_PIPELINE_VERSION = 1


def validate_settings(settings):
    if not isinstance(settings, dict):
        raise ValueError("tts 必须是对象")
    unknown = settings.keys() - {"provider", "voice", "rate", "audioPath"}
    if unknown:
        raise ValueError(f"未知 TTS 参数：{', '.join(sorted(unknown))}")
    provider = settings.get("provider", "edge")
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError("tts.provider 必须为 edge、volcengine、minimax 或 custom_audio")
    rate = settings.get("rate", "0%")
    valid_rate = isinstance(rate, str) and re.fullmatch(r"(?:[+-]\d{1,3}|0)%", rate)
    if not valid_rate or not -50 <= int(rate[:-1]) <= 100:
        raise ValueError("tts.rate 需要 -50% 至 +100% 的带符号百分比，例如 +5% 或 0%")
    voice = settings.get("voice", DEFAULT_VOICE)
    if not isinstance(voice, str) or not voice.strip():
        raise ValueError("tts.voice 必须为非空字符串")
    normalized = {"provider": provider, "rate": rate}
    if provider == "edge":
        normalized["voice"] = voice
    if provider == "custom_audio":
        audio_path = settings.get("audioPath")
        if not isinstance(audio_path, (str, Path)) or not str(audio_path).strip():
            raise ValueError("custom_audio 需要分镜 audioPath 指向本地音频")
        normalized["audioPath"] = str(audio_path)
    return normalized


def cloud_config(provider, env=None):
    env = os.environ if env is None else env
    keys = CLOUD_KEYS[provider]
    missing = [key for key in keys if not env.get(key, "").strip()]
    if missing:
        raise ValueError(f"{provider} 语音合成缺少环境变量：{', '.join(missing)}")
    return [env[key].strip() for key in keys]


def post_json(url, headers, payload):
    request = Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers}, method="POST",
    )
    try:
        with urlopen(request, timeout=60) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"语音服务 HTTP {exc.code}，请检查凭证、音色权限和额度") from None
    except (URLError, TimeoutError, ValueError) as exc:
        raise RuntimeError(f"语音服务连接或响应异常（{type(exc).__name__}）") from None


def synthesize_raw(settings, text, directory, *, env=None):
    settings = validate_settings(settings)
    provider = settings["provider"]
    if provider == "custom_audio":
        path = Path(settings["audioPath"])
        if not path.is_file():
            raise ValueError(f"本地配音不存在：{path}")
        return path

    output = directory / "raw.mp3"
    rate = int(settings["rate"][:-1])
    if provider == "edge":
        try:
            subprocess.run(
                ["uvx", "--from", "edge-tts", "edge-tts", "--voice", settings["voice"],
                 f"--rate={rate:+d}%", "--text", text, "--write-media", str(output)],
                capture_output=True, text=True, check=True, timeout=90,
            )
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip().splitlines()
            raise RuntimeError(f"Edge TTS 合成失败：{detail[-1] if detail else exc.returncode}") from None
        except subprocess.TimeoutExpired:
            raise RuntimeError("Edge TTS 请求在 90 秒内未完成") from None
        if not output.is_file() or not output.stat().st_size:
            raise RuntimeError("Edge TTS 未返回音频")
        return output

    speed = 1 + rate / 100
    if provider == "volcengine":
        appid, token, cluster, voice = cloud_config(provider, env)
        reply = post_json(
            "https://openspeech.bytedance.com/api/v1/tts", {"Authorization": f"Bearer;{token}"},
            {"app": {"appid": appid, "token": token, "cluster": cluster},
             "user": {"uid": "jc-video-studio"},
             "audio": {"voice_type": voice, "encoding": "mp3", "speed_ratio": speed},
             "request": {"reqid": str(uuid.uuid4()), "text": text, "operation": "query"}},
        )
        if reply.get("code", 3000) != 3000 or not reply.get("data"):
            raise RuntimeError("火山引擎未返回音频，请检查应用、集群及音色权限")
        try:
            audio = base64.b64decode(reply["data"], validate=True)
        except (ValueError, TypeError, binascii.Error):
            raise RuntimeError("火山引擎返回了无效的音频数据") from None
    else:
        key, group, voice = cloud_config(provider, env)
        environment = os.environ if env is None else env
        host = "api.minimax.io" if environment.get("MINIMAX_REGION") == "global" else "api.minimaxi.com"
        query = urlencode({"GroupId": group})
        reply = post_json(
            f"https://{host}/v1/t2a_v2?{query}", {"Authorization": f"Bearer {key}"},
            {"model": "speech-02-hd", "text": text, "stream": False, "output_format": "hex",
             "voice_setting": {"voice_id": voice, "speed": speed},
             "audio_setting": {"sample_rate": SAMPLE_RATE, "format": "mp3", "channel": 1}},
        )
        if (reply.get("base_resp") or {}).get("status_code", 0) != 0:
            raise RuntimeError("MiniMax 未返回音频，请检查账号分区、音色权限和额度")
        try:
            audio = bytes.fromhex((reply.get("data") or {}).get("audio", ""))
        except (ValueError, TypeError):
            raise RuntimeError("MiniMax 返回了无效的音频数据") from None
    if not audio:
        raise RuntimeError(f"{provider} 未返回音频")
    output.write_bytes(audio)
    return output


def run_media(args):
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{Path(args[0]).name} 失败：{result.stderr.strip()[-1400:]}")
    return result.stdout


def audio_duration(path):
    value = run_media([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=duration:format=duration",
        "-of", "json", str(path),
    ])
    info = json.loads(value)
    streams = info.get("streams", [])
    duration = next((float(v) for v in (streams[0].get("duration"), info.get("format", {}).get("duration"))
                     if v not in (None, "N/A")), 0) if streams else 0
    if not 0 < duration < float("inf"):
        raise ValueError(f"音频缺少有效时长：{path}")
    return duration


def clean_audio(source, output):
    duration = audio_duration(source)
    scan = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(source), "-map", "0:a:0",
         "-af", "silencedetect=noise=-46dB:d=0.055", "-progress", "pipe:1", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    decoded_times = re.findall(r"^out_time_us=(\d+)$", scan.stdout, re.MULTILINE)
    if decoded_times:
        duration = int(decoded_times[-1]) / 1_000_000
    if duration <= 0:
        raise ValueError(f"音频没有可解码的采样：{source}")
    silences = re.findall(r"silence_start: ([\d.-]+)|silence_end: ([\d.-]+)", scan.stderr)
    start, end = 0.0, duration
    first_silence = None
    for silence_start, silence_end in silences:
        if silence_start:
            first_silence = float(silence_start)
            continue
        finish = float(silence_end)
        if first_silence is None:
            continue
        # Trim leading silence or a <12 ms transient isolated from speech by silence.
        isolated_transient = 0 < first_silence <= 0.012 and finish - first_silence >= 0.075
        if (first_silence <= 0 or isolated_transient) and finish < duration - 0.08:
            start = min(0.45, max(0.0, finish - 0.035))
        if abs(finish - duration) < 0.003 and first_silence > start + 0.08:
            end = max(duration - 0.65, first_silence + 0.05)
    end = min(end, duration)
    fade = min(0.015, (end - start) / 3)
    filters = (
        f"atrim=start={start:.6f}:end={end:.6f},asetpts=PTS-STARTPTS,"
        "highpass=f=65,dynaudnorm=f=250:g=7:p=0.88:m=2,"
        "alimiter=limit=0.87:level=false:latency=true,"
        f"afade=t=in:d={fade:.6f},afade=t=out:st={end-start-fade:.6f}:d={fade:.6f}"
    )
    run_media([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-map", "0:a:0",
        "-af", filters, "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(output),
    ])
    wav_samples(output)


def wav_samples(path):
    with wave.open(str(path), "rb") as wav:
        count = wav.getnframes()
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, SAMPLE_RATE):
            raise ValueError("配音 WAV 必须为 44100 Hz、16 位 PCM、单声道")
        if count <= 0 or len(wav.readframes(count)) != count * 2:
            raise ValueError("配音 WAV 为空或不完整")
        return count


def file_hash(path):
    with Path(path).open("rb") as audio:
        return hashlib.file_digest(audio, "sha256").hexdigest()


def audio_fingerprint(settings, text):
    options = {**settings}
    provider = options["provider"]
    if provider == "custom_audio":
        options["audioPath"] = file_hash(options["audioPath"])
        text = ""  # Captions may change independently of a user-supplied WAV.
    elif provider == "volcengine":
        for key in ("VOLC_TTS_APPID", "VOLC_TTS_CLUSTER", "VOLC_TTS_VOICE_TYPE"):
            options[key] = os.environ.get(key, "").strip()
    elif provider == "minimax":
        for key in ("MINIMAX_GROUP_ID", "MINIMAX_VOICE_ID", "MINIMAX_REGION"):
            options[key] = os.environ.get(key, "").strip()
    encoded = json.dumps([AUDIO_PIPELINE_VERSION, options, text], sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def reusable_audio(directory, scene_id, fingerprint, *, target=None):
    if directory is None:
        return None
    wav = directory / f"{scene_id}.wav"
    try:
        info = json.loads((directory / f"{scene_id}.json").read_text(encoding="utf-8"))
        if info["fingerprint"] != fingerprint:
            return None
        if target is not None:
            shutil.copyfile(wav, target)
            wav = target
        if file_hash(wav) != info["audioSha256"]:
            return None
        wav_samples(wav)
    except (OSError, ValueError, KeyError, TypeError, wave.Error, EOFError):
        return None
    return wav

