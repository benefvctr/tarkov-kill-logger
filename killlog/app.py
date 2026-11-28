"""The live logger: Tarkov logs say when a raid ends, OBS frames show the kill list."""
from __future__ import annotations

import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from .config import Config
from .killlist import KillListMerger, KillRow, is_pmc
from .obs_frames import ObsRequestFailed, ObsUnavailable, StreamInfo
from .records import MyStream, build_record
from .tarkovlog import RaidEnded, RaidInfo, RaidStarted
from .twitch import TwitchError

MAP_NAMES = {
    "bigmap": "Customs", "factory4_day": "Factory", "factory4_night": "Night Factory",
    "sandbox": "Ground Zero", "sandbox_high": "Ground Zero", "labyrinth": "Labyrinth",
    "woods": "Woods", "shoreline": "Shoreline", "interchange": "Interchange",
    "rezervbase": "Reserve", "laboratory": "The Lab", "lighthouse": "Lighthouse",
    "tarkovstreets": "Streets of Tarkov",
}


def _now() -> datetime:
    return datetime.now().astimezone()


class Logger:
    GRAB_EVERY = 0.5           # seconds between frames while the kill list may be up
    WATCH_S = 300              # stop looking this long after the raid ends
    DONE_AFTER_MISSES = 6      # kill list gone for 3 s = he clicked NEXT
    FALLBACK_EVERY = 3.0       # no logs: one small frame this often
    FALLBACK_COOLDOWN = 180    # no logs: pause after a kill list so the same one is not read twice
    OBS_RETRY_S = 30
    SHEET_TICK_S = 60
    QUIET_AGE_S = 600          # log events older than this (replayed at start) are not announced

    def __init__(self, tailer, frames, reader: Callable, sinks: list, gql, roster: dict[str, str], cfg: Config,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], datetime] = _now,
                 out: Callable[[str], None] = print, executor=None, captures: Path | None = None,
                 ended: Callable | None = None) -> None:
        self.tailer, self.frames, self.reader = tailer, frames, reader
        self.sinks, self.gql, self.roster, self.cfg = sinks, gql, roster, cfg
        self.clock, self.wall, self.out = clock, wall, out
        self.executor = executor
        self.captures = Path(captures) if captures else None
        self.ended = ended or (lambda img: False)
        self.raid_start: datetime | None = None
        self.raid_end: datetime | None = None
        self.map_code = ""
        self.watching = False
        self.watch_started = 0.0
        self.next_grab = 0.0
        self.misses = 0
        self.list_seen = False
        self.merger = KillListMerger()
        self.shots: list[str] = []
        self.obs_down_until = 0.0
        self.obs_warned = False
        self.next_poll = 0.0
        self.next_sheet_tick = 0.0
        self._errors_said: set[str] = set()

    # -- plumbing ---------------------------------------------------------
    def say(self, msg: str) -> None:
        self.out(f"[{self.wall():%H:%M:%S}] {msg}")

    def _error_once(self, what: str, exc: Exception) -> None:
        msg = f"{what}: {type(exc).__name__}: {exc}"
        if msg not in self._errors_said:
            self._errors_said.add(msg)
            self.say(f"{msg} (the logger keeps going)")
            traceback.print_exc()

    def _submit(self, fn, *args) -> None:
        def guarded():
            try:
                fn(*args)
            except Exception as exc:   # a worker error must never stop the logger
                self.say(f"Error while saving a kill: {exc}")
                traceback.print_exc()
        if self.executor is None:
            guarded()
        else:
            self.executor.submit(guarded)

    def _grab(self, width: int, now: float):
        try:
            img = self.frames.grab(width)
        except ObsUnavailable as exc:
            if not self.obs_warned:
                self.say(f"{exc}. Raid times are still logged; trying OBS again every {self.OBS_RETRY_S} s.")
                self.obs_warned = True
            self.obs_down_until = now + self.OBS_RETRY_S
            return None
        except ObsRequestFailed as exc:   # OBS is fine, this one frame is not: skip it
            self._error_once("OBS gave no picture", exc)
            return None
        if self.obs_warned:
            self.say("OBS is answering again.")
            self.obs_warned = False
        return img

    def shutdown(self) -> None:
        for s in self.sinks:
            close = getattr(s, "close", None)
            if close is None:
                continue
            try:
                msg = close()
            except Exception as exc:
                msg = f"Could not finish saving: {exc}"
            if msg:
                self.say(msg)

    # -- the tick -----------------------------------------------------------
    def step(self) -> None:
        now = self.clock()
        try:
            self._step(now)
        except Exception as exc:       # last resort: one bad tick must never stop the logger
            self._error_once("Unexpected error", exc)
            if self.watching and self.list_seen:
                try:
                    self._finish(now)
                except Exception as exc2:
                    self._error_once("Could not save that kill list", exc2)
            self.watching = False

    def _step(self, now: float) -> None:
        if self.tailer is not None:
            try:
                events = self.tailer.poll()
            except Exception as exc:
                self._error_once("Could not read the Tarkov log", exc)
                events = []
            for ev in events:
                self._on_event(ev, now)
        if self.watching:
            self._watch_tick(now)
        elif self.tailer is None:
            self._fallback_tick(now)
        if now >= self.next_sheet_tick:
            self.next_sheet_tick = now + self.SHEET_TICK_S
            for s in self.sinks:
                if hasattr(s, "tick"):
                    self._submit(s.tick)

    def _map_name(self) -> str:
        return MAP_NAMES.get(self.map_code.lower(), self.map_code) if self.map_code else "an unknown map"

    def _on_event(self, ev, now: float) -> None:
        age = (self.wall() - ev.at).total_seconds()
        quiet = age > self.QUIET_AGE_S
        if isinstance(ev, RaidInfo):
            self.map_code = ev.location
        elif isinstance(ev, RaidStarted):
            if self.watching:
                if self.list_seen:
                    self._finish(now)
                else:
                    self.watching = False
            self.raid_start = ev.at
            if not quiet:
                self.say(f"Raid started on {self._map_name()}.")
        elif isinstance(ev, RaidEnded):
            self.raid_end = ev.at
            if age <= self.WATCH_S:
                self.say("Raid ended. Watching for the kill list (scroll it to the bottom before NEXT).")
                self._start_watch(now, max(0.0, age))
            elif not quiet:
                self.say("Raid ended a while ago; not watching for that kill list.")

    def _start_watch(self, now: float, age: float = 0.0) -> None:
        self.watching = True
        self.watch_started = now - age
        self.next_grab = now
        self.misses = 0
        self.list_seen = False
        self.merger.reset()
        self.shots = []

    def _watch_tick(self, now: float) -> None:
        if now - self.watch_started > self.WATCH_S:
            if self.list_seen:
                self._finish(now)
            else:
                self.watching = False
                self.say("No kill list seen within 5 minutes of the raid end (no kills, or it was skipped).")
                if self.tailer is None:
                    self.next_poll = now + self.FALLBACK_EVERY
            return
        if now < self.next_grab or now < self.obs_down_until:
            return
        self.next_grab = now + self.GRAB_EVERY
        img = self._grab(1920, now)
        if img is None:
            return
        try:
            frame = self.reader(img)
        except Exception as exc:       # an odd frame counts as "no kill list here"
            self._error_once("Could not read a frame", exc)
            frame = None
        if frame is None:
            if self.list_seen:
                self.misses += 1
                if self.misses >= self.DONE_AFTER_MISSES:
                    self._finish(now)
            return
        self.list_seen = True
        self.misses = 0
        self.merger.add(frame)
        self._save(img, frame.raw_text)

    def _fallback_tick(self, now: float) -> None:
        if now < self.next_poll or now < self.obs_down_until:
            return
        self.next_poll = now + self.FALLBACK_EVERY
        img = self._grab(640, now)
        if img is None or not self.ended(img):
            return
        self.raid_start = None
        self.raid_end = self.wall()
        self.say("Saw RAID ENDED (no Tarkov logs, so raid times are estimates). Watching for the kill list.")
        self._start_watch(now)

    # -- saving -------------------------------------------------------------
    def _save(self, img, raw: str) -> None:
        if self.captures is None:
            return
        tag = (self.raid_end or self.wall()).strftime("%Y%m%d-%H%M%S")
        path = self.captures / f"{tag}_{len(self.shots) + 1:02d}.png"
        self.shots.append(f"{self.captures.name}/{path.name}")   # relative: no user name in a shared sheet

        def write():
            path.parent.mkdir(parents=True, exist_ok=True)
            img.save(path)
            path.with_suffix(".txt").write_text(raw, encoding="utf-8")
        self._submit(write)

    def _raid_start_for(self, rows: list[KillRow]) -> tuple[datetime, bool]:
        if self.raid_start and self.raid_end and \
                timedelta(0) <= self.raid_end - self.raid_start <= timedelta(hours=4):
            return self.raid_start, False
        base = self.raid_end or self.wall()
        latest = max((r.elapsed for r in rows), default=0)
        return base - timedelta(seconds=latest), True

    def _finish(self, now: float) -> None:
        self.watching = False
        rows = self.merger.rows()
        pmc = [r for r in rows if is_pmc(r)]
        self.say(f"Kill list read: {len(rows)} rows, {len(pmc)} PMC.")
        if self.merger.maybe_cut_off():
            self.say("Kill list may be cut off: scroll to the bottom before NEXT.")
        raid_start, estimated = self._raid_start_for(rows)
        locs = Counter(r.location for r in rows if r.location)
        map_name = locs.most_common(1)[0][0] if locs else MAP_NAMES.get(self.map_code.lower(), self.map_code)
        info = None
        if now >= self.obs_down_until:
            try:
                info = self.frames.stream_info()
            except (ObsUnavailable, ObsRequestFailed):
                info = None
        shot = self.shots[0] if self.shots else ""
        self._submit(self._record, pmc, raid_start, map_name, info, shot, estimated)
        if self.tailer is None:
            self.next_poll = now + self.FALLBACK_COOLDOWN

    def _my_stream(self, info: StreamInfo | None) -> MyStream | None:
        if not self.cfg.twitch_channel:
            return None
        try:
            me = self.gql.user(self.cfg.twitch_channel)
        except TwitchError:
            return None
        if me is None or not me.live_video_id:
            return None
        video = next((v for v in me.videos if v.id == me.live_video_id), None)
        started = video.created_at if video else me.stream_created_at
        if started is None:
            return None
        return MyStream(me.live_video_id, started, info.delay_s if info else 0)

    def _record(self, pmc: list[KillRow], raid_start: datetime, map_name: str, info, shot: str,
                estimated: bool) -> None:
        my = self._my_stream(info)
        for row in pmc:
            rec = build_record(row, raid_start, map_name, self.gql, self.roster, my, shot, self.cfg.lead_seconds)
            if estimated:
                rec["notes"] = "; ".join(n for n in ("raid start estimated (no Tarkov logs)", rec["notes"]) if n)
            for s in self.sinks:
                s.write(rec)
            who = rec["channel"] or (f"{rec['channel_guess']}? (check)" if rec["channel_guess"] else "no channel")
            self.say(f"  {row.name} ({row.faction}, {rec['elapsed']}) -> {who}")
        for s in self.sinks:
            err = getattr(s, "last_error", "")
            if err:
                self.say(err)


def run(cfg: Config, root: Path) -> int:
    """Run until Ctrl+C."""
    import re

    from .config import load_roster
    from .killlist import read_frame
    from .obs_frames import ObsConnection, ObsFrames
    from .ocr import OcrUnavailable, WindowsOcr
    from .output import CsvSink, SheetSink
    from .tarkovlog import LogTailer, find_logs_root
    from .twitch import Gql
    from . import console

    console.disable_quick_edit()     # a stray click in this window would otherwise pause the logger
    print("Tarkov kill logger. Leave this window open while you play; Ctrl+C stops it.")
    try:
        ocr = WindowsOcr()
    except OcrUnavailable as exc:
        print(f"Windows OCR is not available: {exc}")
        return 1
    logs = find_logs_root(cfg.tarkov_folder)
    # With no folder set, keep looking: the tournament client may start after the logger.
    finder = None if cfg.tarkov_folder else (lambda: find_logs_root(""))
    tailer = LogTailer(logs, finder=finder) if logs else None
    if logs:
        print(f"Tarkov logs: {logs}")
    else:
        print("Tarkov logs not found, so the tool checks one small OBS frame every 3 s instead and raid")
        print("times are estimates. Set tarkov_folder in config.toml and run --check to fix this.")
    frames = ObsFrames(lambda: ObsConnection.connect(cfg.obs_host, cfg.obs_port, cfg.obs_password),
                       source=cfg.obs_source)
    try:
        print(f"Connected to {frames.version()}.")
    except ObsUnavailable as exc:
        print(f"{exc}. The tool keeps logging raid times and retries OBS every 30 s.")
    sinks: list = [CsvSink(root / "kills.csv")]
    if cfg.sheet_url:
        sinks.append(SheetSink(cfg.sheet_url, cfg.sheet_tab, root / "sheet_queue.jsonl"))
    roster = load_roster(root / "roster.csv")
    ended_re = re.compile(r"RAID\s*ENDED|KILL\s*LIST")
    executor = ThreadPoolExecutor(max_workers=1)
    logger = Logger(tailer, frames, lambda img: read_frame(img, ocr), sinks, Gql(), roster, cfg,
                    executor=executor, captures=root / "captures",
                    ended=lambda img: bool(ended_re.search(ocr.text(img).upper())))
    if tailer is not None:
        tailer.on_switch = lambda p: logger.say(f"Another Tarkov install started logging; following {p} now.")
    print(f"Kills go to {root / 'kills.csv'}" + (" and the Google Sheet." if cfg.sheet_url else "."))
    try:
        while True:
            t = time.monotonic()
            logger.step()
            time.sleep(max(0.05, Logger.GRAB_EVERY - (time.monotonic() - t)))
    except KeyboardInterrupt:
        print("Stopping; finishing any kills still being saved...")
        executor.shutdown(wait=True)
        logger.shutdown()
    return 0
