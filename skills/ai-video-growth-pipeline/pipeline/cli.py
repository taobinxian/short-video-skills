"""统一入口。所有后端共用同一份经双轮门禁的策略。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import replace
from pathlib import Path

from .models import VIDEO_MODES, ProductBrief, json_text, write_json
from .publish_pack import write_publish_meta
from .report_renderer import export_report, render_report
from .rubric_gate import evaluate, public_brief
from .strategy_engine import build_strategy
from .video_backends import BACKENDS, run_backend


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AI 高转化短视频自动化生产流水线")
    run = parser.add_subparsers(dest="command", required=True).add_parser("run", help="从简报生成策略和视频交付物")
    source = run.add_mutually_exclusive_group()
    source.add_argument("--brief", type=Path, help="JSON 产品简报")
    source.add_argument("--product-name", help="用命令行提供产品名")
    run.add_argument("--selling-points", nargs="+", action="extend", help="空格分隔多条，或用中文分号分隔")
    run.add_argument("--category", default="通用消费", help="用命令行补充产品类目")
    run.add_argument("--audience-hint", default="", help="用命令行补充目标人群")
    run.add_argument("--price-mechanism", default="", help="用命令行补充已确认的价格或机制")
    run.add_argument("--out-dir", type=Path, help="交付物目录，确认模式时可省略")
    run.add_argument("--video-mode", choices=(*VIDEO_MODES, "ask"),
                     help="覆盖简报模式，ask 只返回待确认选项")
    run.add_argument("--backend", choices=BACKENDS, default=BACKENDS[0])
    run.add_argument("--tts", choices=("auto", "edge", "silent"), default="auto", help="本地成片配音方式")
    run.add_argument("--bgm", type=Path, help="本地成片使用的已授权配乐")
    run.add_argument("--cover-style", choices=("editorial", "portrait_depth"), default="editorial",
                     help="封面样式，portrait_depth 使用人像前景压字")
    run.add_argument("--portrait-image", type=Path, help="portrait_depth 封面普通人像图")
    run.add_argument("--use-llm", action="store_true")
    run.add_argument("--export-pdf", action="store_true", help="导出 A4 PDF、首屏与多页 PNG")
    run.add_argument("--dry-run", action="store_true", help="只生成离线计划与评分预览，不调用服务或写文件")
    return parser


def _read_brief(args) -> ProductBrief:
    if args.brief:
        if args.selling_points:
            raise ValueError("--brief 与 --selling-points 须分别使用")
        source = args.brief.expanduser().resolve()
        brief = ProductBrief.from_json(source.read_text(encoding="utf-8-sig")).resolve_images(source.parent)
        return brief if not args.portrait_image else ProductBrief.from_dict({**brief.to_dict(), "portrait_image": str(args.portrait_image.expanduser().resolve())})
    values = args.selling_points or []
    if len(values) == 1 and values[0].lstrip().startswith("["):
        points = json.loads(values[0])
    else:
        points = [part for value in values for part in re.split(r"[；;|]", value) if part.strip()]
    return ProductBrief.from_dict({"product_name": args.product_name, "category": args.category,
                                   "selling_points": points, "audience_hint": args.audience_hint,
                                   "price_mechanism": args.price_mechanism,
                                   "portrait_image": str(args.portrait_image.expanduser().resolve()) if args.portrait_image else ""})


def _run(args, brief: ProductBrief, directory: Path) -> int:
    draft, source, warnings = build_strategy(brief, use_llm=args.use_llm)
    report, score = evaluate(brief, draft)
    files = []
    errors = []
    safe = public_brief(brief)
    files.extend([write_json(directory / "strategy_report.json", report.to_dict()),
                  write_json(directory / "rubric.json", score.to_dict())])
    html = render_report(safe, report, score, directory)
    files.extend(html)
    if args.export_pdf:
        try:
            files.extend(export_report(html[0]))
        except (RuntimeError, OSError) as exc:
            errors.append(str(exc) if type(exc) is RuntimeError else "报告导出失败，请检查输出权限。")
    if score.passed:
        result = run_backend(args.backend, safe, report, directory, tts=args.tts, cover_style=args.cover_style,
                             bgm=args.bgm)
        files.extend(result.artifacts)
        warnings.extend(result.warnings)
        if result.status == "failed":
            errors.append(result.message)
        backend_status, next_step = result.status, result.message
    else:
        backend_status = "rubric_blocked"
        next_step = "请检查 rubric.json 中的第二轮缺陷，修订简报后重跑。"
        errors.append("Rubric 复评后仍有缺陷，已保留策略报告供检查。")
    publish_meta = write_publish_meta(directory / "publish_meta.md", safe, report)
    files.append(publish_meta)
    status = "partial" if errors or backend_status == "needs_configuration" else "ok"
    summary = directory / "run_summary.json"
    result = {"status": status, "product": safe.product_name, "strategy_source": source, "backend": args.backend,
              "video_mode": safe.video_mode, "available_video_modes": VIDEO_MODES,
              "backend_status": backend_status, "rubric": score.to_dict(),
              "artifacts": [str(item) for item in [*files, summary]], "warnings": warnings,
              "errors": errors, "next_step": next_step}
    pending = summary.with_suffix(".tmp")
    write_json(pending, result).replace(summary)
    print(json_text(result))
    return 0 if status == "ok" else 1


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.video_mode == "ask":
        print(json_text({"status": "needs_mode_confirmation", "available_video_modes": VIDEO_MODES,
                         "next_step": "请确认生产模式，再传入 --video-mode story_contrast 或 --video-mode product_direct。"}))
        return 0
    if not (args.brief or args.product_name) or args.out_dir is None:
        parser.error("运行流水线须提供 --brief 或 --product-name，并指定 --out-dir")
    try:
        brief = _read_brief(args)
        if args.video_mode is not None:
            brief = replace(brief, video_mode=args.video_mode)
        directory = args.out_dir.expanduser().resolve()
        if args.dry_run:
            draft, _, _ = build_strategy(brief)
            _, score = evaluate(brief, draft)
            print(json_text({"status": "dry_run", "product": public_brief(brief).product_name,
                             "out_dir": str(directory), "backend": args.backend, "tts": args.tts,
                             "export_pdf": args.export_pdf, "request_llm_on_run": args.use_llm,
                             "cover_style": args.cover_style,
                             "video_mode": brief.video_mode, "available_video_modes": VIDEO_MODES,
                             "rubric_preview": score.to_dict(), "artifacts": [],
                             "next_step": "移除 --dry-run 开始生成。"}))
            return 0
        directory.mkdir(parents=True, exist_ok=True)
        lock = directory / ".run.lock"
        try:
            fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            print("输出目录正在使用。请改用新目录，或确认原进程结束后移除 .run.lock。", file=sys.stderr)
            return 2
        try:
            with os.fdopen(fd, "w") as stream:
                stream.write(f"{os.getpid()}\n")
            return _run(args, brief, directory)
        finally:
            lock.unlink(missing_ok=True)
    except (ValueError, RuntimeError) as exc:
        print(f"流水线失败。{exc}", file=sys.stderr)
        return 2
    except OSError:
        print("流水线无法读写文件，请检查简报路径、输出目录与权限。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
