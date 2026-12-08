"""手动即梦提示词包、异步云端提交与本地视频后端入口。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from .models import STORY_IMAGE_FIELDS, ProductBrief, StrategyReport, VideoScript, image_data_uri, json_text, request_json, strict_json, write_json
from .strategy_engine import storyboard_text


BACKENDS = ("jimeng_prompt_pack", "local_jc_studio", "ark_seedance", "kling")
SLUGS = dict(zip(("痛点型", "机制促销型", "证据型", "场景型", "种草型", "剧情型"),
                 ("pain", "mechanism", "proof", "scene", "discovery", "story"), strict=True))


@dataclass
class BackendResult:
    status: str
    message: str
    artifacts: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _clip_windows(duration: int, backend: str) -> list[tuple[int, int]]:
    if backend == "kling" and duration == 15:
        return [(0, 5), (5, 15)]
    step = 10 if backend == "kling" else 15
    return [(start, min(start + step, duration)) for start in range(0, duration, step)]


def _clip_dialogue(beat, start: int, end: int) -> str:
    text = beat.dialogue
    stops = [match.end() for match in re.finditer(r"[，。？！；]", text) if match.end() < len(text)]

    def boundary(second):
        estimated = len(text) * (second - beat.start) / (beat.end - beat.start)
        return min(stops, key=lambda stop: abs(stop - estimated)) if stops else round(estimated)

    return text[boundary(start) if start > beat.start else 0:boundary(end) if end < beat.end else len(text)]


def _clip_prompt(script: VideoScript, start: int, end: int, *, keep_dialogue: bool = True,
                 render_duration: int | None = None) -> str:
    if keep_dialogue and start == 0 and end == script.duration_seconds and render_duration in (None, end - start):
        return script.prompt.to_prompt_text()
    beats = [replace(beat, start=max(start, beat.start) - start, end=min(end, beat.end) - start,
                     dialogue=_clip_dialogue(beat, start, end) if keep_dialogue else "后期按主脚本配音")
             for beat in script.beats if beat.start < end and beat.end > start]
    duration = render_duration or (end - start)
    basic = re.sub(r"\d+\s*秒", f"{duration} 秒", re.split(r"可分为|每段按", script.prompt.basic_attributes)[0], count=1)
    if duration > end - start:
        basic += f" {end - start} 秒后保留尾镜，留作剪辑余量，停止口播。"
    if start:
        basic += " 本片段承接上一段，沿用人物、衣着、用光与物件位置。"
    if not keep_dialogue:
        basic += " 人物只做动作，画面内禁止生成字幕。"
    return replace(script.prompt, basic_attributes=basic, storyboard_and_dialogue=storyboard_text(beats)).to_prompt_text()


def _reference_assets(brief: ProductBrief) -> list[dict]:
    paths = [("产品参考", value) for value in brief.product_images]
    if brief.reference_character_image:
        paths.append(("人物参考", brief.reference_character_image))
    if brief.video_mode == "story_contrast":
        roles = ("故事开场", "故事痛点", "故事转折", "故事收尾", "脱敏实证原图", "脱敏实证特写", "脱敏聊天或操作记录")
        paths.extend((role, value) for role, field in zip(roles, STORY_IMAGE_FIELDS, strict=True) if (value := getattr(brief, field)))
    assets = []
    for role, value in paths:
        path = Path(value)
        try:
            image_data_uri(path)
            status = "可读取"
        except (OSError, ValueError):
            status = "待补图或检查格式"
        assets.append({"role": role, "file": path.name, "local_path": str(path), "status": status})
    return assets


def _jimeng(brief: ProductBrief, report: StrategyReport, out_dir: Path) -> BackendResult:
    directory = out_dir / "prompts"
    directory.mkdir(parents=True, exist_ok=True)
    assets = _reference_assets(brief)
    scripts = []
    files = []
    for index, script in enumerate(report.scripts, 1):
        stem = f"script_{index:02d}_{SLUGS[script.template]}"
        main = directory / f"{stem}.txt"
        main.write_text(script.prompt.to_prompt_text() + "\n", encoding="utf-8")
        files.append(main)
        entry = {"title": script.title, "duration_seconds": script.duration_seconds,
                 "prompt_file": str(main.relative_to(out_dir)), "clips": []}
        if script.duration_seconds > 15:
            for part, (start, end) in enumerate(_clip_windows(script.duration_seconds, "ark_seedance"), 1):
                clip = directory / f"{stem}_part_{part:02d}.txt"
                clip.write_text(_clip_prompt(script, start, end) + "\n", encoding="utf-8")
                files.append(clip)
                entry["clips"].append({"start": start, "end": end, "prompt_file": str(clip.relative_to(out_dir))})
        scripts.append(entry)
    checklist = directory / "reference_checklist.md"
    lines = ["# 参考图核对清单", "",
             "- [ ] 对照真实产品外观与首镜构图，确认产品在 0–3 秒视觉居中。",
             "- [ ] 裁掉姓名、校名、真实群聊、联系方式、可定位背景及未经授权的人脸。",
             "- [ ] 同一个人、同一套衣着、同一产品颜色与比例延续到所有片段。",
             "- [ ] 分段生成时，沿用上一段尾帧作下一段起点，保持构图、手势和光向。",
             "", "## 简报素材", ""]
    if brief.video_mode == "story_contrast":
        lines[2:2] = ["- [ ] 真实截图和家庭照片先做像素级脱敏，以角色称呼和图标替换真实姓名、头像，再挂载素材。"]
    lines.extend(f"- [ ] {item['role']} · {item['file']} · {item['status']}" for item in assets)
    if not assets:
        lines.append("- [ ] 补充已审查的产品图，选填有授权的人物图。")
    checklist.write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = write_json(directory / "manifest.json", {
        "backend": "jimeng_prompt_pack", "ratio": "9:16", "scripts": scripts,
        "reference_images": assets, "reference_checklist": str(checklist.relative_to(out_dir)),
    })
    warnings = [f"{item['role']}「{item['file']}」待补图或检查格式。" for item in assets if item["status"] != "可读取"]
    return BackendResult("ready", "在即梦 Seedance 内核对并挂载参考图，再粘贴提示词生成。长稿按清单接续片段。",
                         [manifest, checklist, *files], warnings)


def _jwt(access_key: str, secret_key: str, now: int) -> str:
    def encode(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    header = encode(b'{"alg":"HS256","typ":"JWT"}')
    body = encode(json_text({"iss": access_key, "exp": now + 1800, "nbf": now - 5}).encode("utf-8"))
    signed = f"{header}.{body}"
    signature = hmac.new(secret_key.encode("utf-8"), signed.encode("ascii"), hashlib.sha256).digest()
    return f"{signed}.{encode(signature)}"


def _cloud(backend: str, report: StrategyReport, out_dir: Path) -> BackendResult:
    ark = backend == "ark_seedance"
    required = ("ARK_API_KEY", "ARK_VIDEO_MODEL") if ark else ("KLING_ACCESS_KEY", "KLING_SECRET_KEY")
    env = {key: os.getenv(key, "").strip() for key in required}
    missing = [key for key in required if not env[key]]
    if missing:
        return BackendResult("needs_configuration", f"{backend} 缺少 {'、'.join(missing)}。设置后重新运行，或选择即梦提示词包。")
    if ark:
        base = os.getenv("ARK_BASE_URL") or "https://ark.cn-beijing.volces.com/api/v3"
        model = env["ARK_VIDEO_MODEL"]
        url = base.rstrip("/") + "/contents/generations/tasks"
        headers = {"Authorization": f"Bearer {env['ARK_API_KEY']}"}
    else:
        base = os.getenv("KLING_BASE_URL") or "https://api.klingai.com"
        model = os.getenv("KLING_VIDEO_MODEL") or "kling-v2-6"
        url = base.rstrip("/") + "/v1/videos/text2video"
        token = _jwt(env["KLING_ACCESS_KEY"], env["KLING_SECRET_KEY"], int(time.time()))
        headers = {"Authorization": f"Bearer {token}"}

    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = out_dir / f"{backend}_tasks.json"
    try:
        previous = strict_json(ledger.read_text(encoding="utf-8")) if ledger.exists() else {}
        if not isinstance(previous, dict) or not isinstance(previous.get("tasks", []), list):
            raise ValueError
        known = {task["request_fingerprint"]: task for task in previous.get("tasks", [])}
    except (OSError, ValueError, TypeError, KeyError):
        return BackendResult("failed", "云端任务清单无法读取。请先核对服务商任务记录，再选择新的输出目录。")

    tasks = []
    for index, script in enumerate(report.scripts, 1):
        for start, end in _clip_windows(script.duration_seconds, backend):
            render_duration = 15 if ark else end - start
            prompt = _clip_prompt(script, start, end, keep_dialogue=ark, render_duration=render_duration)
            if ark:
                payload = {"model": model, "content": [{"type": "text", "text": prompt}],
                           "ratio": "9:16", "duration": render_duration}
            else:
                payload = {"model_name": model, "prompt": prompt, "duration": str(end - start),
                           "aspect_ratio": "9:16", "mode": "pro"}
            account = "" if ark else env["KLING_ACCESS_KEY"]
            fingerprint = hashlib.sha256(json_text([url, account, index, start, payload]).encode("utf-8")).hexdigest()
            if fingerprint in known:
                tasks.append(known[fingerprint])
                continue
            try:
                reply = request_json(url, headers, payload)
                value = reply.get("id") if ark else (reply.get("data") or {}).get("task_id")
                if not isinstance(value, str) or not value.strip() or (not ark and reply.get("code") != 0):
                    raise RuntimeError("服务未确认任务 ID")
            except (RuntimeError, ValueError, AttributeError) as exc:
                return BackendResult("failed", f"{backend} 提交脚本 {index:02d} 的 {start}–{end} 秒片段失败。"
                                     f"{exc}。请到服务商后台核对该次请求后再运行。",
                                     [ledger] if ledger.exists() else [])
            task = {"script_index": index, "start": start, "end": end, "task_id": value,
                    "request_fingerprint": fingerprint}
            if render_duration != end - start:
                task["generated_duration_seconds"] = render_duration
            tasks.append(task)
            known[fingerprint] = task
            # Persist each accepted task before sending the next billable request.
            temporary = ledger.with_suffix(".tmp")
            write_json(temporary, {"backend": backend, "model": model, "tasks": list(known.values())})
            temporary.replace(ledger)
    message = "云端任务已受理。按清单中的任务 ID 到服务商后台查看状态和下载片段。"
    if not ark:
        message += "可灵片段按 5/10 秒提交，口播请按主脚本在后期配音。"
    return BackendResult("submitted", message, [ledger])


def run_backend(name: str, brief: ProductBrief, report: StrategyReport, out_dir: Path, *, tts: str = "auto",
                cover_style: str = "editorial", bgm: Path | None = None) -> BackendResult:
    if name == "jimeng_prompt_pack":
        return _jimeng(brief, report, out_dir)
    if name == "local_jc_studio":
        from .local_studio import render_videos

        return render_videos(brief, report, out_dir, tts=tts, cover_style=cover_style, bgm=bgm)
    if name in ("ark_seedance", "kling"):
        return _cloud(name, report, out_dir)
    raise ValueError(f"未知视频后端：{name}")
