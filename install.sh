#!/bin/sh
set -eu
repo_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
exec python3 - "$repo_dir" "$@" <<'PYEOF'
import argparse, os, shutil, sys
from pathlib import Path

repo = Path(sys.argv[1])
parser = argparse.ArgumentParser(description='Install all skills in this pack to local agent skill directories.')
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

for s in skill_dirs:
    for dest in destinations:
        target = dest.expanduser().resolve() / s.name
        print(f'{s.name} -> {target}')
        if not args.dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(s, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))
PYEOF
