#!/usr/bin/env python3
"""Build the minimal, public GitHub Pages artifact after release validation."""
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"

subprocess.run([sys.executable, str(ROOT / "scripts/validate_release.py")], cwd=ROOT, check=True)
if DIST.exists():
    shutil.rmtree(DIST)
DIST.mkdir(parents=True)
for name in ["index.html", ".nojekyll"]:
    shutil.copy2(ROOT / name, DIST / name)
for directory in ["assets", "data"]:
    shutil.copytree(ROOT / directory, DIST / directory)
files = sorted(p.relative_to(DIST).as_posix() for p in DIST.rglob("*") if p.is_file())
print("Built GitHub Pages artifact:")
for name in files:
    print(f" - {name}")
print(f"Total files: {len(files)}")
