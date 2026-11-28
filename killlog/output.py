"""Where records go: kills.csv (the source of truth) and, optionally, a Google Sheet."""
from __future__ import annotations

import csv
import json
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable

HEADER = ["kill_key", "stage", "map", "raid_start_utc", "kill_time_utc", "elapsed", "victim", "level",
          "faction", "status", "channel", "channel_guess", "victim_raid_start_link", "victim_death_link",
          "my_vod_link", "screenshot", "notes"]
SHEET_RETRY_S = 60


class CsvSink:
    """Append records to a CSV. Skips a kill_key already in the file.

    If the file is locked (open in Excel), records wait in memory and go in on
    the next write.
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._pending: list[dict] = []
        self._keys = self._load_keys()
        self.last_error = ""

    def _load_keys(self) -> set[str]:
        try:
            with open(self.path, newline="", encoding="utf-8-sig") as f:
                return {r.get("kill_key", "") for r in csv.DictReader(f)}
        except (OSError, csv.Error):
            return set()

    @property
    def pending(self) -> int:
        return len(self._pending)

    def write(self, rec: dict) -> bool:
        key = rec["kill_key"]
        if key in self._keys or any(p["kill_key"] == key for p in self._pending):
            return False
        self._pending.append(rec)
        self.flush()
        return key in self._keys

    def flush(self) -> int:
        if not self._pending:
            return 0
        new = not self.path.exists() or self.path.stat().st_size == 0
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=HEADER, extrasaction="ignore")
                if new:
                    w.writeheader()
                for rec in self._pending:
                    w.writerow(rec)
        except OSError as exc:
            self.last_error = f"could not write {self.path.name} ({exc}); close it in Excel, it will retry"
            return 0
        n = len(self._pending)
        self._keys.update(p["kill_key"] for p in self._pending)
        self._pending.clear()
        self.last_error = ""
        return n

    def tick(self) -> None:
        """Called every minute: retry rows held while the file was locked."""
        self.flush()

    def close(self, now: datetime | None = None) -> str:
        """Last try at shutdown; rows that still cannot go in are saved next to the file."""
        self.flush()
        if not self._pending:
            return ""
        now = now or datetime.now()
        side = self.path.with_name(f"{self.path.stem}_pending_{now:%Y%m%d-%H%M%S}.csv")
        n = len(self._pending)
        try:
            with open(side, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=HEADER, extrasaction="ignore")
                w.writeheader()
                for rec in self._pending:
                    w.writerow(rec)
        except OSError as exc:
            names = ", ".join(r.get("victim", "?") for r in self._pending)
            return f"{n} kill(s) could not be saved anywhere ({exc}): {names}"
        self._pending.clear()
        return f"{self.path.name} was locked, so {n} kill(s) went to {side.name}; copy them into {self.path.name}."


class SheetError(Exception):
    pass


def _urllib_post(url: str, payload: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:   # follows the Apps Script redirect
        body = r.read().decode("utf-8", errors="replace")
    try:
        return json.loads(body)
    except ValueError:
        raise SheetError("the sheet URL did not answer like the kill log script "
                         "(deploy it as a web app with access set to Anyone)") from None


def ping(url: str) -> dict:
    """GET the web app; the script answers {"ok": true, ...} without writing anything."""
    with urllib.request.urlopen(url, timeout=20) as r:
        body = r.read().decode("utf-8", errors="replace")
    try:
        return json.loads(body)
    except ValueError:
        raise SheetError("the sheet URL did not answer like the kill log script "
                         "(deploy it as a web app with access set to Anyone)") from None


class SheetSink:
    """POST records to the Apps Script web app in sheet/Code.gs.

    Every record is queued to a JSONL file first and the queue is sent in order,
    so nothing is lost when the network or Google is down; it retries on the next
    write and from tick() every 60 s.
    """

    def __init__(self, url: str, tab: str, queue_path: Path | str = "sheet_queue.jsonl",
                 transport: Callable[[str, dict], dict] | None = None) -> None:
        self.url = (url or "").strip()
        self.tab = tab
        self.queue = Path(queue_path)
        self._transport = transport or _urllib_post
        self._last_try = 0.0
        self.last_error = ""

    def _payload(self, rec: dict) -> dict:
        return {"tab": self.tab, "header": HEADER, "row": [rec.get(h, "") for h in HEADER]}

    def _read_queue(self) -> list[dict]:
        try:
            lines = self.queue.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def _write_queue(self, items: list[dict]) -> None:
        if items:
            self.queue.write_text("".join(json.dumps(i) + "\n" for i in items), encoding="utf-8")
        elif self.queue.exists():
            self.queue.unlink()

    @property
    def pending(self) -> int:
        return len(self._read_queue())

    def write(self, rec: dict) -> bool:
        if not self.url:
            return False
        payload = self._payload(rec)
        with open(self.queue, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload) + "\n")
        self.flush()
        return all(p["row"][0] != payload["row"][0] for p in self._read_queue())

    def flush(self) -> int:
        if not self.url:
            return 0
        self._last_try = time.monotonic()
        items = self._read_queue()
        sent = 0
        for item in items:
            try:
                resp = self._transport(self.url, item)
                if not (isinstance(resp, dict) and resp.get("ok") is True):
                    raise SheetError(f"sheet answered {str(resp)[:200]}")
            except Exception as exc:     # network, HTTP or script error: keep it queued
                self.last_error = f"sheet upload failed ({exc}); will retry"
                break
            sent += 1
        else:
            self.last_error = ""
        self._write_queue(items[sent:])
        return sent

    def tick(self) -> int:
        """Call often; retries the queue at most every 60 s."""
        if self.url and time.monotonic() - self._last_try >= SHEET_RETRY_S and self.queue.exists():
            return self.flush()
        return 0
