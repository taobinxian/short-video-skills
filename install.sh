#!/bin/sh
set -eu
repo_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
exec python3 - "$repo_dir" "$@" <<'PYEOF'
import argparse, os, shutil, sys
from pathlib import Path

repo = Path(sys.argv[1])
parser = argparse.ArgumentParser(description='Install all skills in this pack cleanly (removing stale files).')
parser.add_argument('--skill-dir', action='append', type=Path)
parser.add_argument('--dry-run', action='store_true')
args = parser.parse_args(sys.argv[2:])

home = Path.home()
codex_home = Path(os.environ.get('CODEX_HOME') or home / '.codex')
roots = [home / '.agents', codex_home, home / '.claude', home / '.cursor', home / '.gemini' / 'antigravity']
available = [r / 'skills' for r in roots if r.is_dir()]
destinations = args.skill_dir or available or [home / '.agents' / 'skills']

skills_root = repo / 'skills'
skill_dirs = sorted(p for p in skills_root.iterdir() if p.is_dir() and (p / 'SKILL.md').exists())
DEPRECATED_SKILLS = ('ai-video-growth-pipeline',)

for dest in destinations:
    dest_resolved = dest.expanduser().resolve()
    for stale_name in DEPRECATED_SKILLS:
        stale_dir = dest_resolved / stale_name
        if stale_dir.exists() or stale_dir.is_symlink():
            print(f'[remove deprecated] {stale_dir}')
            if not args.dry_run:
                shutil.rmtree(stale_dir) if stale_dir.is_dir() and not stale_dir.is_symlink() else stale_dir.unlink()
    for s in skill_dirs:
        target = dest_resolved / s.name
        print(f'{s.name} -> {target}')
        if not args.dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and not target.is_symlink():
                shutil.rmtree(target)
            elif target.is_symlink():
                target.unlink()
            shutil.copytree(s, target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))
PYEOF
