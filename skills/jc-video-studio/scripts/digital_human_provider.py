"""Local clip validation and the contract for optional digital human adapters."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path

from tts_providers import run_media

PROVIDER_KEYS = {
    "omnihuman": ("VOLC_OMNIHUMAN_ACCESS_KEY", "VOLC_OMNIHUMAN_SECRET_KEY"),
    "keling": ("KLING_ACCESS_KEY", "KLING_SECRET_KEY"),
    "heygen": ("HEYGEN_API_KEY",),
}


@dataclass(frozen=True)
class ClipRequest:
    provider: str
    scene_id: str
    duration: float
    avatar_path: Path | None = None
    audio_path: Path | None = None


@dataclass(frozen=True)
class ClipResult:
    status: str
    message: str = ""
    path: Path | None = None


def generate_clip(request, *, env=None, adapter=None):
    """Adapter signature: adapter(ClipRequest, credentials) -> local media Path."""
    keys = PROVIDER_KEYS.get(request.provider)
    if keys is None:
        return ClipResult("unsupported", "数字人服务须为 omnihuman、keling 或 heygen")
    env = os.environ if env is None else env
    missing = [key for key in keys if not env.get(key, "").strip()]
    if missing:
        return ClipResult("missing_config", f"{request.provider} 缺少环境变量：{', '.join(missing)}；也可直接提供 clipPath")
    if adapter is None:
        return ClipResult("adapter_required", f"{request.provider} 已配置凭证，请接入生成适配器或将导出的 MP4 填入 clipPath")
    try:
        path = Path(adapter(request, {key: env[key].strip() for key in keys})).resolve()
        probe_clip(path, 0)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        return ClipResult("adapter_error", f"{request.provider} 未生成有效本地视频（{type(exc).__name__}）")
    return ClipResult("ready", path=path)


def local_file(value, directory, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} 需要本地文件路径")
    path = (directory / Path(value).expanduser()).resolve()
    if not path.is_file():
        raise ValueError(f"{label} 文件不存在：{path}")
    return str(path)


def validate_clip(scene, directory):
    start = scene.get("clipStart", 0)
    if type(start) not in (int, float) or not math.isfinite(start) or start < 0:
        raise ValueError("clipStart 必须是非负秒数")
    if "clipPath" in scene:
        scene["clipPath"] = local_file(scene["clipPath"], directory, "clipPath")
        scene["clipStart"] = start
    elif "clipProvider" in scene:
        provider = scene["clipProvider"]
        if not isinstance(provider, str) or provider not in PROVIDER_KEYS:
            raise ValueError("clipProvider 须为 omnihuman、keling 或 heygen")
    elif start:
        raise ValueError("clipStart 需要与 clipPath 一起使用")


def probe_clip(path, start):
    if not path.is_file():
        raise ValueError(f"数字人片段不存在：{path}")
    result = run_media([
        "ffprobe", "-v", "error", "-select_streams", "v",
        "-show_entries", "stream=duration,width,height:stream_disposition=attached_pic:format=duration",
        "-of", "json", str(path),
    ])
    info = json.loads(result)
    streams = [stream for stream in info.get("streams", [])
               if not stream.get("disposition", {}).get("attached_pic")]
    if not streams or not streams[0].get("width") or not streams[0].get("height"):
        raise ValueError(f"数字人片段缺少有效视频流：{path}")
    duration = streams[0].get("duration")
    if duration in (None, "N/A"):
        duration = info.get("format", {}).get("duration")
    if duration in (None, "N/A") or not start < float(duration) < float("inf"):
        raise ValueError(f"clipStart 超出有效视频时长：{path}")
    return float(duration)


def clip_filters(fps, seconds):
    """Fill the portrait canvas and freeze the final frame if the source is short."""
    return (
        "setpts=PTS-STARTPTS,"
        "scale=1080:1920:force_original_aspect_ratio=increase:force_divisible_by=2,"
        f"crop=1080:1920,setsar=1,fps={fps},"
        f"tpad=stop_mode=clone:stop_duration={seconds:.9f},trim=duration={seconds:.9f}"
    )

