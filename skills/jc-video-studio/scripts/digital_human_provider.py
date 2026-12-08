"""Local clip validation and digital human adapters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, urlsplit
from urllib.request import Request, urlopen

from tts_providers import run_media

PROVIDER_KEYS = {
    "omnihuman": ("VOLC_OMNIHUMAN_ACCESS_KEY", "VOLC_OMNIHUMAN_SECRET_KEY"),
    "keling": ("KLING_ACCESS_KEY", "KLING_SECRET_KEY"),
    "heygen": ("HEYGEN_API_KEY",),
}


VOLC_PREFIX = "VOLC_OMNIHUMAN_"
OMNIHUMAN_DEFAULTS = {
    "HOST": "visual.volcengineapi.com",
    "REGION": "cn-north-1",
    "SERVICE": "cv",
    "REQ_KEY": "jimeng_realman_avatar_picture_omni_v15",
    "ACTION_SUBMIT": "CVSubmitTask",
    "ACTION_RESULT": "CVGetResult",
    "VERSION": "2022-08-31",
    "UPLOAD_CMD": "",
    "PUBLIC_BASE_URL": "",
}


@dataclass(frozen=True)
class ClipRequest:
    provider: str
    scene_id: str
    duration: float
    avatar_path: Path | None = None
    audio_path: Path | None = None
    image_url: str = ""
    audio_url: str = ""
    prompt: str = ""
    output_resolution: int = 1080
    output_dir: Path | None = None


@dataclass(frozen=True)
class ClipResult:
    status: str
    message: str = ""
    path: Path | None = None


def generate_clip(request, *, env=None, adapter=None, use_builtin=False):
    """Adapter signature: adapter(ClipRequest, credentials) -> local media Path."""
    keys = PROVIDER_KEYS.get(request.provider)
    if keys is None:
        return ClipResult("unsupported", "数字人服务须为 omnihuman、keling 或 heygen")
    builtin = adapter is None and use_builtin and request.provider == "omnihuman"
    if request.provider == "omnihuman":
        env = load_omnihuman_env(env)
    elif env is None:
        env = os.environ
    missing = [key for key in keys if not env.get(key, "").strip()]
    if missing:
        return ClipResult("missing_config", f"{request.provider} 缺少环境变量：{', '.join(missing)}；也可直接提供 clipPath")
    if adapter is None and not builtin:
        return ClipResult("adapter_required", f"{request.provider} 已配置凭证，请接入生成适配器或将导出的 MP4 填入 clipPath")
    try:
        credentials = {key: env[key].strip() for key in keys}
        output = omnihuman_adapter(request, credentials, env=env) if builtin else adapter(request, credentials)
        path = Path(output).resolve()
        probe_clip(path, 0)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        detail = str(exc) if builtin else type(exc).__name__
        return ClipResult("adapter_error", f"{request.provider} 未生成有效本地视频（{detail}）")
    return ClipResult("ready", path=path)


def load_omnihuman_env(env=None):
    """Load file defaults for the process, or use an explicit environment in isolation."""
    config = {}
    if env is None:
        path = Path.home() / ".config" / "jc-video-studio" / "volc_omnihuman.env"
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except FileNotFoundError:
            lines = []
        except (OSError, UnicodeError):
            raise RuntimeError("无法读取 OmniHuman 配置文件 volc_omnihuman.env") from None
        env = os.environ
        allowed = PROVIDER_KEYS["omnihuman"] + tuple(VOLC_PREFIX + key for key in OMNIHUMAN_DEFAULTS)
        for lineno, line in enumerate(lines, 1):
            key, sep, value = line.strip().removeprefix("export ").partition("=")
            key, value = key.strip(), value.strip()
            if not sep or key not in allowed or key in env:
                continue
            if value.startswith(("'", '"')):
                try:
                    value, = shlex.split(value, comments=True)
                except ValueError:
                    raise RuntimeError(f"volc_omnihuman.env 第 {lineno} 行配置格式错误") from None
            config[key] = value
    config.update(env)
    return config


def _volc_setting(config, key):
    return config.get(VOLC_PREFIX + key, "").strip() or OMNIHUMAN_DEFAULTS[key]


def _canonical_query(query):
    if isinstance(query, str):
        query = parse_qsl(query, keep_blank_values=True)
    elif isinstance(query, Mapping):
        query = query.items()
    encoded = sorted((quote(str(key), safe="-_.~"), quote(str(value), safe="-_.~"))
                     for key, value in query)
    return "&".join(f"{key}={value}" for key, value in encoded)


def sign_volc_v4(method, host, path, query, body_bytes, access_key, secret_key,
                 region="cn-north-1", service="cv", now=None):
    """Sign the exact JSON bytes sent to the Volcengine OpenAPI."""
    now = now if now is not None else datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    date = stamp[:8]
    body_hash = hashlib.sha256(body_bytes).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "Host": host.strip(),
        "X-Content-Sha256": body_hash,
        "X-Date": stamp,
    }
    signed_headers = ";".join(name.lower() for name in headers)
    canonical_headers = "".join(f"{name.lower()}:{value}\n" for name, value in headers.items())
    canonical_request = "\n".join((
        method.upper(), quote(path or "/", safe="/-_.~"), _canonical_query(query),
        canonical_headers, signed_headers, body_hash,
    ))
    scope = f"{date}/{region}/{service}/request"
    request_hash = hashlib.sha256(canonical_request.encode()).hexdigest()
    string_to_sign = f"HMAC-SHA256\n{stamp}\n{scope}\n{request_hash}"
    key = secret_key.encode()
    for part in (date, region, service, "request"):
        key = hmac.digest(key, part.encode(), "sha256")
    signature = hmac.new(key, string_to_sign.encode(), "sha256").hexdigest()
    headers["Authorization"] = (f"HMAC-SHA256 Credential={access_key}/{scope}, "
                                f"SignedHeaders={signed_headers}, Signature={signature}")
    return headers


def omnihuman_endpoint(config, action):
    host = _volc_setting(config, "HOST")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]+)?", host):
        raise RuntimeError("VOLC_OMNIHUMAN_HOST 必须是主机名，可附端口")
    query = {"Action": _volc_setting(config, action), "Version": _volc_setting(config, "VERSION")}
    return f"https://{host}/?{_canonical_query(query)}"


def omnihuman_credentials(config):
    return {key: config.get(key, "").strip() for key in PROVIDER_KEYS["omnihuman"]}


def _https_url(url):
    if not isinstance(url, str) or re.search(r"\s", url):
        return False
    try:
        parsed = urlsplit(url)
        return bool(parsed.scheme == "https" and parsed.hostname and not parsed.username
                    and parsed.password is None and parsed.port != 0)
    except ValueError:
        return False


def _media_source(url, local_path, label, config):
    url = url.strip()
    if url:
        if not _https_url(url):
            raise RuntimeError(f"OmniHuman {label}需要公网可读的 HTTPS URL")
        return url
    if local_path is None or not _volc_setting(config, "UPLOAD_CMD"):
        raise RuntimeError(f"OmniHuman {label}需要公网 HTTPS URL，或提供本地文件并配置 VOLC_OMNIHUMAN_UPLOAD_CMD")
    if not local_path.is_file():
        raise RuntimeError(f"OmniHuman 本地{label}文件不存在")
    return ""


def _upload_media(path, label, config, timeout):
    try:
        args = shlex.split(_volc_setting(config, "UPLOAD_CMD"))
        values = {"path": str(path.resolve()), "filename": path.name}
        args = [re.sub(r"\{(path|filename)\}", lambda m: values[m[1]], arg) for arg in args]
        result = subprocess.run(args, capture_output=True, text=True, check=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"OmniHuman 上传{label}超时") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise RuntimeError(f"OmniHuman 上传{label}失败，请检查 VOLC_OMNIHUMAN_UPLOAD_CMD") from None
    url = result.stdout.strip()
    if not url:
        base_url = _volc_setting(config, "PUBLIC_BASE_URL")
        if base_url:
            url = f"{base_url.rstrip('/')}/{quote(path.name, safe='')}"
    if not _https_url(url):
        raise RuntimeError(f"OmniHuman 上传{label}后未获得公网 HTTPS URL")
    return url


def omnihuman_body(request, config, image_url, audio_url):
    body = {"req_key": _volc_setting(config, "REQ_KEY"), "image_url": image_url, "audio_url": audio_url}
    if request.prompt:
        body["prompt"] = request.prompt
    if request.output_resolution:
        body["output_resolution"] = request.output_resolution
    return body


def omnihuman_media(request, config):
    return (
        _media_source(request.image_url, request.avatar_path, "图片", config),
        _media_source(request.audio_url, request.audio_path, "音频", config),
    )


def _post_json(url, headers, body_bytes, timeout):
    with urlopen(Request(url, data=body_bytes, headers=headers, method="POST"), timeout=timeout) as response:
        return json.load(response)


def _download_video(url, path, timeout):
    with urlopen(url, timeout=timeout) as response, path.open("wb") as output:
        shutil.copyfileobj(response, output)


def _result_url(data):
    url = data.get("video_url")
    if not url and data.get("resp_data"):
        nested = data["resp_data"]
        if isinstance(nested, str):
            try:
                nested = json.loads(nested)
            except ValueError:
                raise RuntimeError("OmniHuman 返回的 resp_data 不是有效 JSON") from None
        if isinstance(nested, dict):
            url = nested.get("video_url")
    if not _https_url(url):
        raise RuntimeError("OmniHuman 任务已完成，返回中缺少有效的 HTTPS video_url")
    return url


def omnihuman_adapter(request: ClipRequest, credentials: dict, *, env=None, http_post=None,
                      http_download=None, sleep_fn=time.sleep, timeout_sec=600, poll_interval_sec=4.0) -> Path:
    """Submit, poll and download. HTTP hooks take (url, headers, bytes, timeout) and (url, path, timeout)."""
    config = load_omnihuman_env(env)
    keys = omnihuman_credentials({**config, **credentials})
    missing = [key for key, value in keys.items() if not value]
    if missing:
        raise RuntimeError(f"OmniHuman 缺少环境变量：{', '.join(missing)}")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", request.scene_id):
        raise ValueError("OmniHuman 分镜 id 只能使用英数、下划线或连字符，并以英数开头")
    if not math.isfinite(timeout_sec) or not math.isfinite(poll_interval_sec) or poll_interval_sec < 0:
        raise ValueError("OmniHuman 超时与轮询间隔必须是有限秒数，轮询间隔不得为负")
    submit = omnihuman_endpoint(config, "ACTION_SUBMIT")
    result = omnihuman_endpoint(config, "ACTION_RESULT")
    post = http_post or _post_json
    download = http_download or _download_video
    access_key, secret_key = keys.values()
    deadline = time.monotonic() + timeout_sec

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise RuntimeError("OmniHuman 等待生成或下载超时")
        return seconds

    def call(endpoint, body, label):
        payload = json.dumps(body, ensure_ascii=False).encode()
        parsed = urlsplit(endpoint)
        headers = sign_volc_v4(
            "POST", parsed.netloc, parsed.path, parsed.query, payload, access_key, secret_key,
            _volc_setting(config, "REGION"), _volc_setting(config, "SERVICE"),
        )
        try:
            response = post(endpoint, headers, payload, min(30, remaining()))
        except TimeoutError:
            raise RuntimeError(f"OmniHuman {label}请求超时") from None
        except HTTPError as exc:
            raise RuntimeError(f"OmniHuman {label}请求失败（HTTP {exc.code}）") from None
        except (OSError, ValueError):
            raise RuntimeError(f"OmniHuman {label}请求失败或响应不是有效 JSON") from None
        code = response.get("code") if isinstance(response, dict) else None
        if code != 10000:
            code = code if type(code) is int else "未知"
            raise RuntimeError(f"OmniHuman {label}失败（API code {code}）")
        data = response.get("data")
        if not isinstance(data, dict):
            raise RuntimeError(f"OmniHuman {label}响应缺少 data")
        return data

    image_url, audio_url = omnihuman_media(request, config)
    image_url = image_url or _upload_media(request.avatar_path, "图片", config, remaining())
    audio_url = audio_url or _upload_media(request.audio_path, "音频", config, remaining())
    body = omnihuman_body(request, config, image_url, audio_url)
    task_id = call(submit, body, "提交任务").get("task_id")
    if not isinstance(task_id, str) or not task_id.strip():
        raise RuntimeError("OmniHuman 提交响应缺少 task_id")

    query = {"req_key": body["req_key"], "task_id": task_id}
    while True:
        data = call(result, query, "查询任务")
        status = data.get("status")
        if not isinstance(status, str) or not status.strip():
            raise RuntimeError("OmniHuman 查询响应缺少任务状态")
        status = status.strip().lower()
        if status in {"done", "success"}:
            break
        if status in {"fail", "failed", "expired", "not_found"}:
            raise RuntimeError(f"OmniHuman 任务失败（状态 {status}）")
        sleep_fn(min(poll_interval_sec, remaining()))

    url = _result_url(data)
    output = (request.output_dir or Path.cwd()) / f"{request.scene_id}_omnihuman.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".omnihuman-") as temp:
        target = Path(temp) / output.name
        try:
            download(url, target, remaining())
            if not target.stat().st_size:
                raise RuntimeError("OmniHuman 下载的视频为空")
        except TimeoutError:
            raise RuntimeError("OmniHuman 下载视频超时") from None
        except (OSError, ValueError):
            raise RuntimeError("OmniHuman 下载视频失败") from None
        remaining()
        target.replace(output)
    return output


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
        if provider == "omnihuman":
            for field in ("clipImageUrl", "clipAudioUrl", "clipPrompt"):
                if field in scene and not isinstance(scene[field], str):
                    raise ValueError(f"{field} 必须为字符串")
            scene["clipStart"] = start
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

