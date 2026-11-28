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
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable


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
RESCAN_S = 10.0           # look for a newer Tarkov install this often


def _has_logs(d: Path) -> bool:
    try:
        return d.is_dir() and any(p.is_dir() for p in d.glob("log_*"))
    except OSError:
        return False


def _newest_mtime(logs: Path) -> float:
    best = 0.0
    try:
        for p in logs.glob("log_*"):
            try:
                if p.is_dir():
                    best = max(best, p.stat().st_mtime)
            except OSError:
                pass
    except OSError:
        pass
    return best


def newest_log_time(logs: Path) -> datetime | None:
    t = _newest_mtime(logs)
    return datetime.fromtimestamp(t) if t else None


def _fixed_drives() -> list[Path]:
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        mask = k32.GetLogicalDrives()
    except (AttributeError, OSError):
        return []
    drives = []
    for i in range(26):
        if mask >> i & 1:
            root = f"{chr(65 + i)}:\\"
            if k32.GetDriveTypeW(root) == 3:          # DRIVE_FIXED: skips network and removable drives
                drives.append(Path(root))
    return drives


def logs_candidates(configured: str = "", appdata: str | None = None,
                    bsg_dirs: list[Path] | None = None) -> list[Path]:
    """Every Logs folder that holds Tarkov logs.

    `configured` may be the Logs folder or the install folder. Without it, look at the
    launcher's gamesRootDir, the folders in and next to it (the tournament branch installs
    to a folder of its own), and every "<drive>:/Battlestate Games" folder.
    """
    if configured:
        p = Path(configured)
        return next(([c] for c in (p, p / "Logs") if _has_logs(c)), [])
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
    if bsg_dirs is None:
        bsg_dirs = [d / "Battlestate Games" for d in _fixed_drives()] if search_defaults else []
    installs = set(roots)
    for parent in {r.parent for r in roots} | set(roots) | set(bsg_dirs):
        try:
            if parent.is_dir():
                installs.update(c for c in parent.iterdir() if c.is_dir())
        except OSError:
            pass
    return sorted({i / "Logs" for i in installs if _has_logs(i / "Logs")})


def find_logs_root(configured: str = "", appdata: str | None = None,
                   bsg_dirs: list[Path] | None = None) -> Path | None:
    """The Logs folder of the Tarkov install that ran most recently."""
    cands = logs_candidates(configured, appdata, bsg_dirs)
    return max(cands, key=_newest_mtime) if cands else None


def _parse_time(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S.%f").astimezone()


class LogTailer:
    """Poll the newest application log under a Logs folder for raid events."""

    def __init__(self, root: Path, finder: Callable[[], Path | None] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 on_switch: Callable[[Path], None] | None = None) -> None:
        self.root = Path(root)
        self.finder, self.clock, self.on_switch = finder, clock, on_switch
        self._next_scan = clock() + RESCAN_S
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

    def _rescan(self) -> None:
        """Switch to another install when it has logged more recently (e.g. the tournament client)."""
        if self.finder is None or self.clock() < self._next_scan:
            return
        self._next_scan = self.clock() + RESCAN_S
        new = self.finder()
        if new is not None and Path(new) != self.root:
            self.root, self._file = Path(new), None
            if self.on_switch:
                self.on_switch(self.root)

    def poll(self) -> list[RaidStarted | RaidInfo | RaidEnded]:
        self._rescan()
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
