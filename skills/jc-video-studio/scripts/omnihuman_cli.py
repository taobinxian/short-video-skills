#!/usr/bin/env python3
"""测试单段即梦 OmniHuman 1.5 数字人生成。"""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile

import digital_human_provider as human


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for label in ("image", "audio"):
        source = parser.add_mutually_exclusive_group()
        source.add_argument(f"--{label}-url", default="", help="公网可读的 HTTPS URL")
        source.add_argument(f"--{label}", type=Path, help="通过上传命令处理的本地文件")
    parser.add_argument("--prompt", default="")
    parser.add_argument("--resolution", type=int, default=1080)
    parser.add_argument("--out", type=Path, default=Path("omnihuman.mp4"), help="输出 MP4 文件路径")
    parser.add_argument("--dry-run", action="store_true", help="只检查配置和素材，不上传或请求 API")
    args = parser.parse_args(argv)
    if args.out.suffix.lower() != ".mp4" or args.resolution <= 0:
        parser.error("--out 需要以 .mp4 结尾，--resolution 需要为正整数")
    out = args.out.expanduser().absolute()
    request = human.ClipRequest(
        "omnihuman", "test", 0,
        avatar_path=args.image.expanduser() if args.image else None,
        audio_path=args.audio.expanduser() if args.audio else None,
        image_url=args.image_url, audio_url=args.audio_url, prompt=args.prompt,
        output_resolution=args.resolution,
    )
    try:
        config = human.load_omnihuman_env()
        credentials = human.omnihuman_credentials(config)
        if args.dry_run:
            missing = [key for key, value in credentials.items() if not value]
            issue = None
            try:
                human.omnihuman_media(request, config)
            except RuntimeError as exc:
                issue = str(exc)

            def redact(value):
                for secret in credentials.values():
                    if secret:
                        value = value.replace(secret, "<已脱敏>")
                return value

            def preview(url, path):
                if url.strip():
                    return "<已提供 URL>"
                return "<运行时上传>" if path else None

            body = human.omnihuman_body(
                request, config, preview(request.image_url, request.avatar_path),
                preview(request.audio_url, request.audio_path),
            )
            body["req_key"] = redact(body["req_key"])
            if request.prompt:
                body["prompt"] = redact(request.prompt)
            report = {
                "status": "dry-run", "ready": not missing and issue is None,
                "missingConfig": missing, "mediaIssue": issue,
                "endpoint": redact(human.omnihuman_endpoint(config, "ACTION_SUBMIT")),
                "resultEndpoint": redact(human.omnihuman_endpoint(config, "ACTION_RESULT")),
                "body": body,
            }
        else:
            # Publish to the exact --out path only after a successful download.
            out.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".omnihuman-cli-", dir=out.parent) as directory:
                path = human.omnihuman_adapter(replace(request, output_dir=Path(directory)), credentials, env=config)
                path.replace(out)
            report = {"status": "ok", "path": str(out)}
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
