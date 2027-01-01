#!/bin/sh
set -eu
repo_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
exec python3 - "$repo_dir" "$@" <<'PYEOF'
import argparse, hashlib, os, shutil, sys
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
parser = argparse.ArgumentParser(description="Install all skills in this pack cleanly with SSOT protection.")
parser.add_argument("--skill-dir", action="append", type=Path)
parser.add_argument("--link", action="store_true", help="Symlink canonical ~/.agents/skills/<skill> directly to repo (recommended for local maintainers)")
parser.add_argument("--copy", action="store_true", help="Copy instead of symlinking secondary roots to ~/.agents/skills")
parser.add_argument("--force", action="store_true", help="Overwrite even if target has newer modified files")
parser.add_argument("--dry-run", action="store_true")
args = parser.parse_args(sys.argv[2:])

def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()

def check_newer_edits(src_dir: Path, dst_dir: Path) -> list[str]:
    if not dst_dir.is_dir() or dst_dir.is_symlink():
        return []
    newer = []
    for dp in dst_dir.rglob("*"):
        if not dp.is_file() or "__pycache__" in dp.parts or dp.name in (".DS_Store",) or dp.suffix == ".pyc":
            continue
        rel = dp.relative_to(dst_dir)
        sp = src_dir / rel
        if not sp.is_file():
            newer.append(f"{rel} (local-only file)")
        elif sha256(dp) != sha256(sp) and dp.stat().st_mtime > sp.stat().st_mtime + 1.0:
            newer.append(str(rel))
    return newer

home = Path.home()
canonical_root = (home / ".agents" / "skills").resolve()
codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
roots = [home / ".agents", codex_home, home / ".claude", home / ".cursor"]
available = [r / "skills" for r in roots if r.is_dir()]
destinations = args.skill_dir or available or [home / ".agents" / "skills"]
dest_list = list(dict.fromkeys(d.expanduser().resolve() for d in destinations))
use_canonical_symlinks = (not args.copy) and (canonical_root in dest_list) and (os.name != "nt")

skills_root = repo / "skills"
skill_dirs = sorted(p for p in skills_root.iterdir() if p.is_dir() and (p / "SKILL.md").exists())
DEPRECATED_SKILLS = ("ai-video-growth-pipeline",)

if use_canonical_symlinks:
    dest_list = [canonical_root] + [d for d in dest_list if d != canonical_root]

if not args.force:
    for dest_resolved in dest_list:
        is_secondary = use_canonical_symlinks and (dest_resolved != canonical_root)
        if is_secondary:
            continue
        for s in skill_dirs:
            target = dest_resolved / s.name
            if target.is_symlink() and target.resolve() == s.resolve():
                continue
            newer = check_newer_edits(s, target)
            if newer:
                raise SystemExit(
                    f"ABORT: {target} has newer modified files than repo ({newer}). "
                    f"Sync changes back to {s} first, or re-run with --force."
                )

for dest_resolved in dest_list:
    for stale_name in DEPRECATED_SKILLS:
        stale_dir = dest_resolved / stale_name
        if stale_dir.exists() or stale_dir.is_symlink():
            print(f"[remove deprecated] {stale_dir}")
            if not args.dry_run:
                shutil.rmtree(stale_dir) if stale_dir.is_dir() and not stale_dir.is_symlink() else stale_dir.unlink()
    for s in skill_dirs:
        target = dest_resolved / s.name
        is_secondary = use_canonical_symlinks and (dest_resolved != canonical_root)
        if is_secondary:
            link_src = canonical_root / s.name
            action = f"symlink -> {link_src}"
        elif args.link and (os.name != "nt"):
            link_src = s.resolve()
            action = f"symlink -> {link_src}"
        else:
            link_src = None
            action = "copy"
        print(f"{s.name} -> {target} ({action})")
        if not args.dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink() or target.is_file():
                target.unlink()
            elif target.exists():
                shutil.rmtree(target)
            if link_src is not None:
                os.symlink(str(link_src), str(target))
            else:
                shutil.copytree(s, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
PYEOF
