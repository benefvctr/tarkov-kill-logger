"""Follow Tarkov's own application log for raid start and end times.

Read-only: this opens the game's log files the same way a text editor would and
never touches the game process. Lines it uses (client 1.3):

    2026-11-14 00:25:20.659|...|application|TRACE-NetworkGameCreate profileStatus: '... Location: bigmap, Sid: ...
    2026-11-14 00:26:24.888|...|application|GameStarted:66.7(6.41) ...          <- raid running
    2026-11-14 00:41:12.557|...|application|PrepareSelectedProfileLocally ...   <- back from the raid
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class RaidStarted:
    at: datetime


@dataclass(frozen=True)
class RaidInfo:
    at: datetime
    location: str
    sid: str


@dataclass(frozen=True)
class RaidEnded:
    at: datetime


_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\|[^|]*\|[^|]*\|application\|(.*)$")
_INFO = re.compile(r"Location: ([^,\s']+), Sid: ([^,\s']+)")
DEFAULT_BSG_ROOT = Path(r"C:\Battlestate Games")


def _has_logs(d: Path) -> bool:
    return d.is_dir() and any(p.is_dir() for p in d.glob("log_*"))


def _newest_mtime(logs: Path) -> float:
    return max((p.stat().st_mtime for p in logs.glob("log_*") if p.is_dir()), default=0.0)


def find_logs_root(configured: str = "", appdata: str | None = None) -> Path | None:
    """The Logs folder of the Tarkov install that ran most recently.

    `configured` may be the Logs folder or the install folder. Without it, look at
    the launcher's gamesRootDir and every folder next to it (the tournament branch
    installs to a folder of its own), and pick the one with the newest log.
    """
    if configured:
        p = Path(configured)
        for cand in (p, p / "Logs"):
            if _has_logs(cand):
                return cand
        return None
    search_defaults = appdata is None
    appdata = appdata if appdata is not None else os.environ.get("APPDATA", "")
    roots: list[Path] = []
    settings = Path(appdata) / "Battlestate Games" / "BsgLauncher" / "settings"
    try:
        games_root = json.loads(settings.read_text(encoding="utf-8-sig")).get("gamesRootDir")
        if games_root:
            roots.append(Path(games_root))
    except (OSError, ValueError):
        pass
    if search_defaults:
        roots.append(DEFAULT_BSG_ROOT / "Escape from Tarkov")
    candidates: set[Path] = set()
    for r in roots:
        for d in [r] + ([c for c in r.parent.iterdir() if c.is_dir()] if r.parent.is_dir() else []):
            if _has_logs(d / "Logs"):
                candidates.add(d / "Logs")
    if not candidates:
        return None
    return max(candidates, key=_newest_mtime)


def _parse_time(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S.%f").astimezone()


class LogTailer:
    """Poll the newest application log under a Logs folder for raid events."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._file: Path | None = None
        self._pos = 0
        self._partial = b""
        self._in_raid = False

    def _newest_file(self) -> Path | None:
        dirs = [d for d in self.root.glob("log_*") if d.is_dir()]
        if not dirs:
            return None
        newest = max(dirs, key=lambda d: d.stat().st_mtime)
        files = sorted(newest.glob("*application_*.log"))
        return files[-1] if files else None

    @property
    def current_file(self) -> Path | None:
        return self._file

    def poll(self) -> list[RaidStarted | RaidInfo | RaidEnded]:
        f = self._newest_file()
        if f is None:
            return []
        if f != self._file:
            self._file, self._pos, self._partial, self._in_raid = f, 0, b"", False
        try:
            with open(f, "rb") as fh:
                fh.seek(self._pos)
                chunk = fh.read()
        except OSError:
            return []
        self._pos += len(chunk)
        data = self._partial + chunk
        lines = data.split(b"\n")
        self._partial = lines.pop()          # incomplete last line waits for the next poll
        events = []
        for raw in lines:
            ev = self._parse(raw.decode("utf-8", errors="replace").strip("\r\ufeff"))
            if ev is not None:
                events.append(ev)
        return events

    def _parse(self, line: str):
        m = _LINE.match(line)
        if not m:
            return None
        stamp, msg = m.groups()
        if msg.startswith("GameStarted:"):
            self._in_raid = True
            return RaidStarted(_parse_time(stamp))
        if msg.startswith("TRACE-NetworkGameCreate profileStatus:"):
            info = _INFO.search(msg)
            if info:
                return RaidInfo(_parse_time(stamp), info.group(1), info.group(2))
            return None
        if msg.startswith("PrepareSelectedProfileLocally") and self._in_raid:
            self._in_raid = False
            return RaidEnded(_parse_time(stamp))
        return None
