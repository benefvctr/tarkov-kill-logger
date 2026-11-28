import csv
import json
from datetime import datetime, timezone

from killlog.killlist import KillRow
from killlog.output import HEADER, CsvSink, SheetSink
from killlog.records import MyStream, build_record
from killlog.twitch import User, Video


def _utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class FakeGql:
    """Answers user(login) from a dict; raises when told to."""

    def __init__(self, users=None, fail=False):
        self.users = users or {}
        self.fail = fail

    def user(self, login):
        from killlog.twitch import TwitchError

        if self.fail:
            raise TwitchError("offline")
        return self.users.get(login)

    def tarkov_live(self):
        return []


def _row(name="Ratshooter-TTV", elapsed=300, faction="USEC"):
    return KillRow(num=1, location="Customs", elapsed=elapsed, name=name, level=42,
                   faction=faction, status="Killed", )


VICTIM = User("ratshooter", "Ratshooter", None, None,
              [Video("555", _utc("2026-11-28T10:00:00Z"), 4 * 3600, False)])
RAID = _utc("2026-11-28T10:20:00Z")


def test_record_links():
    rec = build_record(_row(), RAID, "Customs", FakeGql({"ratshooter": VICTIM}), {},
                       MyStream("999", _utc("2026-11-28T09:55:00Z"), 0), "captures/a.png", 30)
    assert rec["channel"] == "ratshooter"
    assert rec["victim_raid_start_link"] == "https://www.twitch.tv/videos/555?t=0h19m30s"
    assert rec["victim_death_link"] == "https://www.twitch.tv/videos/555?t=0h24m30s"
    assert rec["my_vod_link"] == "https://www.twitch.tv/videos/999?t=0h29m30s"
    assert rec["elapsed"] == "00:05:00" and rec["kill_time_utc"] == "2026-11-28T10:25:00Z"
    assert rec["raid_start_utc"] == "2026-11-28T10:20:00Z"
    assert rec["kill_key"] == f"{RAID:%Y%m%dT%H%M%S}-300-Ratshooter-TTV"
    assert rec["screenshot"] == "captures/a.png" and rec["map"] == "Customs"
    assert set(rec) == set(HEADER)


def test_record_my_stream_delay_moves_my_link():
    rec = build_record(_row(), RAID, "Customs", FakeGql({"ratshooter": VICTIM}), {},
                       MyStream("999", _utc("2026-11-28T09:55:00Z"), 60), "", 30)
    assert rec["my_vod_link"] == "https://www.twitch.tv/videos/999?t=0h30m30s"


def test_record_stage_from_local_date():
    sat = datetime(2026, 11, 28, 10, 30).astimezone()
    sun = datetime(2026, 11, 29, 10, 30).astimezone()
    other = datetime(2026, 11, 30, 10, 30).astimezone()
    g = FakeGql()
    assert build_record(_row(), sat, "Customs", g, {}, None, "", 30)["stage"] == "1"
    assert build_record(_row(), sun, "Labyrinth", g, {}, None, "", 30)["stage"] == "2"
    assert build_record(_row(), other, "Customs", g, {}, None, "", 30)["stage"] == ""


def test_record_no_vod_note():
    no_vods = User("ratshooter", "Ratshooter", None, None, [])
    rec = build_record(_row(), RAID, "Customs", FakeGql({"ratshooter": no_vods}),
                       {"ratshooter-ttv": "ratshooter"}, None, "", 30)
    assert rec["channel"] == "ratshooter"
    assert rec["victim_death_link"] == "" and rec["victim_raid_start_link"] == ""
    assert "no VOD" in rec["notes"]


def test_record_lookup_failed_note():
    rec = build_record(_row(), RAID, "Customs", FakeGql(fail=True), {}, None, "", 30)
    assert rec["channel"] == "" and rec["victim_death_link"] == ""
    assert "twitch lookup failed" in rec["notes"]


def test_record_scav_is_not_looked_up():
    rec = build_record(_row("Sasha Boroda", faction="SCAV"), RAID, "Customs", FakeGql(fail=True), {}, None, "", 30)
    assert rec["channel"] == "" and rec["notes"] == ""


def test_record_unknown_pmc():
    rec = build_record(_row("???", faction="PMC"), RAID, "Customs", FakeGql(fail=True), {}, None, "", 30)
    assert rec["victim"] == "???" and "no dogtag" in rec["notes"]


def test_csv_header_exact(tmp_path):
    p = tmp_path / "kills.csv"
    CsvSink(p).write(build_record(_row(), RAID, "Customs", FakeGql(), {}, None, "", 30))
    first = p.read_text(encoding="utf-8-sig").splitlines()[0]
    assert first == ("kill_key,stage,map,raid_start_utc,kill_time_utc,elapsed,victim,level,faction,"
                     "status,channel,channel_guess,victim_raid_start_link,victim_death_link,"
                     "my_vod_link,screenshot,notes")


def test_csv_dedupes_kill_key(tmp_path):
    p = tmp_path / "kills.csv"
    rec = build_record(_row(), RAID, "Customs", FakeGql(), {}, None, "", 30)
    assert CsvSink(p).write(rec) is True
    assert CsvSink(p).write(rec) is False        # a new sink still sees the old key
    rows = list(csv.DictReader(p.open(encoding="utf-8-sig")))
    assert len(rows) == 1 and rows[0]["victim"] == "Ratshooter-TTV"


def test_csv_locked_file_retries_later(tmp_path, monkeypatch):
    p = tmp_path / "kills.csv"
    sink = CsvSink(p)
    rec = build_record(_row(), RAID, "Customs", FakeGql(), {}, None, "", 30)
    real_open = open
    calls = {"n": 0}

    def locked_open(path, *a, **k):
        if str(path) == str(p) and "a" in (a[0] if a else k.get("mode", "")) and calls["n"] == 0:
            calls["n"] += 1
            raise PermissionError("file is open in Excel")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", locked_open)
    assert sink.write(rec) is False and sink.pending == 1
    rec2 = build_record(_row("Other", elapsed=400), RAID, "Customs", FakeGql(), {}, None, "", 30)
    assert sink.write(rec2) is True and sink.pending == 0
    assert len(list(csv.DictReader(real_open(p, encoding="utf-8-sig")))) == 2


def test_sheet_queues_on_failure_and_flushes(tmp_path):
    sent = []
    state = {"up": False}

    def transport(url, payload):
        if not state["up"]:
            raise OSError("no network")
        sent.append(payload)
        return {"ok": True}

    q = tmp_path / "sheet_queue.jsonl"
    sink = SheetSink("https://script.google.com/macros/s/x/exec", "Logger", queue_path=q, transport=transport)
    r1 = build_record(_row(), RAID, "Customs", FakeGql(), {}, None, "", 30)
    r2 = build_record(_row("Other", elapsed=400), RAID, "Customs", FakeGql(), {}, None, "", 30)
    assert sink.write(r1) is False
    assert len(q.read_text().splitlines()) == 1
    state["up"] = True
    assert sink.write(r2) is True
    assert [p["row"][0] for p in sent] == [r1["kill_key"], r2["kill_key"]]
    assert sent[0]["tab"] == "Logger" and sent[0]["header"] == HEADER
    assert not q.exists() or q.read_text().strip() == ""


def test_sheet_queue_survives_restart(tmp_path):
    q = tmp_path / "sheet_queue.jsonl"
    rec = build_record(_row(), RAID, "Customs", FakeGql(), {}, None, "", 30)
    SheetSink("u", "Logger", queue_path=q, transport=lambda u, p: (_ for _ in ()).throw(OSError())).write(rec)
    sent = []
    sink = SheetSink("u", "Logger", queue_path=q, transport=lambda u, p: sent.append(p) or {"ok": True})
    assert sink.flush() == 1 and sent[0]["row"][0] == rec["kill_key"]


def test_sheet_without_url_does_nothing(tmp_path):
    sink = SheetSink("", "Logger", queue_path=tmp_path / "q.jsonl")
    assert sink.write({"kill_key": "x"}) is False and not (tmp_path / "q.jsonl").exists()


def _locking_open(p, real_open, times):
    state = {"left": times}

    def fake(path, *a, **k):
        mode = a[0] if a else k.get("mode", "r")
        if str(path) == str(p) and "a" in mode and state["left"] != 0:
            state["left"] -= 1
            raise PermissionError("file is open in Excel")
        return real_open(path, *a, **k)
    return fake


def test_csv_tick_retries_without_waiting_for_another_kill(tmp_path, monkeypatch):
    p = tmp_path / "kills.csv"
    real_open = open
    monkeypatch.setattr("builtins.open", _locking_open(p, real_open, 1))
    sink = CsvSink(p)
    sink.write(build_record(_row(), RAID, "Customs", FakeGql(), {}, None, "", 30))
    assert sink.pending == 1
    sink.tick()
    assert sink.pending == 0 and len(list(csv.DictReader(real_open(p, encoding="utf-8-sig")))) == 1


def test_csv_close_saves_held_rows_to_a_side_file(tmp_path, monkeypatch):
    p = tmp_path / "kills.csv"
    real_open = open
    monkeypatch.setattr("builtins.open", _locking_open(p, real_open, -1))     # locked the whole time
    sink = CsvSink(p)
    sink.write(build_record(_row(), RAID, "Customs", FakeGql(), {}, None, "", 30))
    msg = sink.close(datetime(2026, 11, 28, 14, 5, 9))
    side = tmp_path / "kills_pending_20261128-140509.csv"
    assert side.name in msg and sink.pending == 0
    rows = list(csv.DictReader(real_open(side, encoding="utf-8-sig")))
    assert [r["victim"] for r in rows] == ["Ratshooter-TTV"]


def test_csv_close_with_nothing_held_says_nothing(tmp_path):
    assert CsvSink(tmp_path / "kills.csv").close() == ""
