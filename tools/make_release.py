"""Build dist/tarkov-kill-logger-<version>.zip from the committed HEAD.

Refuses to build when any committed file contains a string listed in
.release-guard (an untracked file, one string per line), so personal paths and
names never ship.

    .venv/Scripts/python tools/make_release.py
"""
from __future__ import annotations

import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def find_leaks(files: dict[str, bytes], needles: list[str]) -> list[tuple[str, str]]:
    """(file, needle) for every committed file that contains a guarded string."""
    out = []
    lowered = [(n, n.lower().encode("utf-8")) for n in needles if n.strip()]
    for name in sorted(files):
        data = files[name].lower()
        for needle, raw in lowered:
            if raw in data:
                out.append((name, needle))
    return out


def _head_files() -> dict[str, bytes]:
    tar = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=ROOT, check=True,
                         capture_output=True).stdout
    files = {}
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        for m in t.getmembers():
            if m.isfile():
                files[m.name] = t.extractfile(m).read()
    return files


def main() -> int:
    guard = ROOT / ".release-guard"
    if not guard.exists():
        print("Missing .release-guard (one personal string per line); refusing to build.")
        return 1
    needles = [line.strip() for line in guard.read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.startswith("#")]
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT,
                           capture_output=True, text=True).stdout.strip()
    if dirty:
        print("Uncommitted changes; the zip is built from HEAD, so commit first.")
        return 1
    leaks = find_leaks(_head_files(), needles)
    if leaks:
        for name, needle in leaks:
            print(f"  {name}: contains a guarded string ({needle[:2]}...)")
        print("Refusing to build.")
        return 1
    version = re.search(r'__version__ = "([^"]+)"', (ROOT / "killlog" / "__init__.py").read_text()).group(1)
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    zip_path = dist / f"tarkov-kill-logger-{version}.zip"
    subprocess.run(["git", "archive", "--format=zip", f"--prefix=tarkov-kill-logger-{version}/",
                    "-o", str(zip_path), "HEAD"], cwd=ROOT, check=True)
    print(f"Built {zip_path.relative_to(ROOT)} ({zip_path.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
