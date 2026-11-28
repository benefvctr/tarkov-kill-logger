"""run.cmd [--check | --test VIDEO_OR_VOD_URL [--start T] [--duration T]]"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def parse_time(text: str) -> int:
    """'90', '1:30', '01:02:03', '1h2m3s' or '45m' -> seconds."""
    text = text.strip().lower()
    if re.fullmatch(r"\d+", text):
        return int(text)
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", text):
        sec = 0
        for part in text.split(":"):
            sec = sec * 60 + int(part)
        return sec
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", text)
    if m and any(m.groups()):
        h, mi, s = (int(g or 0) for g in m.groups())
        return h * 3600 + mi * 60 + s
    raise argparse.ArgumentTypeError(f"not a time: {text!r} (use 1:23:45 or 1h23m45s)")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="run.cmd", description="Logs the streamers you kill in Tarkov.")
    p.add_argument("--check", action="store_true", help="check OBS, Tarkov logs, OCR, Twitch and the sheet")
    p.add_argument("--test", metavar="VIDEO", help="read kill lists from a video file or a Twitch VOD link")
    p.add_argument("--start", type=parse_time, default=0, help="with --test: where to start (1:23:45)")
    p.add_argument("--duration", type=parse_time, default=None, help="with --test: how long to read (10m)")
    p.add_argument("--fps", type=float, default=1.0, help=argparse.SUPPRESS)
    p.add_argument("--check-ocr", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args(argv)

    if a.check_ocr:
        from .check import check_ocr
        return check_ocr()
    if a.test:
        from .testmode import run_test
        return run_test(a.test, a.start, a.duration, a.fps)

    from .config import ConfigError, load
    ask = input if sys.stdin and sys.stdin.isatty() else None
    try:
        cfg = load(ROOT / "config.toml", ROOT / "config.default.toml", ask=ask)
    except ConfigError as exc:
        print(exc)
        print("Open config.toml in Notepad, fix that line, save, and run this again.")
        return 2
    if a.check:
        from .check import run_check
        return run_check(cfg, ROOT)
    from .app import run
    return run(cfg, ROOT)


if __name__ == "__main__":
    sys.exit(main())
