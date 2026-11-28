import json
import os
import shutil
import time
from datetime import datetime

from killlog.tarkovlog import LogTailer, RaidEnded, RaidInfo, RaidStarted, find_logs_root


def _local(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f").astimezone()


def _make_logs(tmp_path, fixtures, folder="log_2026.11.14_0-15-48_1.3.0.2.48779"):
    d = tmp_path / "Logs" / folder
    d.mkdir(parents=True)
    dst = d / "2026.11.14_0-15-48_1.3.0.2.48779 application_000.log"
    shutil.copy(fixtures / "logs" / "application_sample.log", dst)
    return tmp_path / "Logs", dst


def test_sample_log_events(tmp_path, fixtures):
    root, _ = _make_logs(tmp_path, fixtures)
    ev = LogTailer(root).poll()
    assert [type(e) for e in ev] == [RaidInfo, RaidStarted, RaidEnded]
    assert ev[0].location == "bigmap" and ev[0].sid.startswith("test01lgs001_")
    assert ev[1].at == _local("2026-11-14 00:26:24.888")
    assert ev[2].at == _local("2026-11-14 00:41:12.557")


def test_replays_existing_file_on_start(tmp_path, fixtures):
    root, _ = _make_logs(tmp_path, fixtures)
    t = LogTailer(root)
    assert any(isinstance(e, RaidStarted) for e in t.poll())
    assert t.poll() == []


def test_appended_lines_are_picked_up(tmp_path, fixtures):
    root, f = _make_logs(tmp_path, fixtures)
    t = LogTailer(root)
    t.poll()
    with open(f, "a", encoding="utf-8") as fh:
        fh.write("2026-11-14 00:50:00.100|1.3.0.2.48779|Info|application|GameStarted:66.7(6.41) real:82.88(12) diff:16.18\n")
        fh.write("2026-11-14 01:05:00.200|1.3.0.2.48779|Info|application|PrepareSelected")   # partial line
    ev = t.poll()
    assert [type(e) for e in ev] == [RaidStarted]
    with open(f, "a", encoding="utf-8") as fh:
        fh.write("ProfileLocally ProfileId:1 AccountId:1\n")
    ev = t.poll()
    assert [type(e) for e in ev] == [RaidEnded] and ev[0].at == _local("2026-11-14 01:05:00.200")


def test_profile_reload_outside_raid_is_not_a_raid_end(tmp_path, fixtures):
    root, f = _make_logs(tmp_path, fixtures)
    t = LogTailer(root)
    t.poll()
    with open(f, "a", encoding="utf-8") as fh:
        fh.write("2026-11-14 00:42:00.000|1.3.0.2.48779|Info|application|PrepareSelectedProfileLocally ProfileId:1 AccountId:1\n")
    assert t.poll() == []


def test_switches_to_newer_log_folder(tmp_path, fixtures):
    root, _ = _make_logs(tmp_path, fixtures)
    t = LogTailer(root)
    t.poll()
    newer = root / "log_2026.11.28_9-30-00_1.3.0.2.48779"
    newer.mkdir()
    f2 = newer / "2026.11.28_9-30-00_1.3.0.2.48779 application_000.log"
    f2.write_text("2026-11-28 10:05:00.000|1.3.0.2.48779|Info|application|GameStarted:1(1) real:1(1) diff:0\n")
    future = time.time() + 5
    os.utime(newer, (future, future))
    ev = t.poll()
    assert [type(e) for e in ev] == [RaidStarted]
    assert ev[0].at == _local("2026-11-28 10:05:00.000")


def test_find_logs_root_prefers_config(tmp_path, fixtures):
    root, _ = _make_logs(tmp_path, fixtures)
    assert find_logs_root(str(root), appdata=str(tmp_path / "nope")) == root
    assert find_logs_root(str(tmp_path), appdata=str(tmp_path / "nope")) == root   # install dir works too


def test_find_logs_root_finds_tournament_install_next_to_live(tmp_path, fixtures):
    live = tmp_path / "BSG" / "Escape from Tarkov"
    (live / "Logs" / "log_2026.11.01_1-00-00_1.3.0.0.1").mkdir(parents=True)
    old = time.time() - 3600
    os.utime(live / "Logs" / "log_2026.11.01_1-00-00_1.3.0.0.1", (old, old))
    tourney = tmp_path / "BSG" / "EFT Tournament"
    (tourney / "Logs" / "log_2026.11.28_9-00-00_1.3.0.0.2").mkdir(parents=True)
    launcher = tmp_path / "AppData" / "Battlestate Games" / "BsgLauncher"
    launcher.mkdir(parents=True)
    (launcher / "settings").write_text(json.dumps({"gamesRootDir": str(live)}))
    assert find_logs_root("", appdata=str(tmp_path / "AppData")) == tourney / "Logs"


def test_find_logs_root_none_when_nothing(tmp_path):
    assert find_logs_root("", appdata=str(tmp_path)) is None


def _launcher(tmp_path, games_root):
    launcher = tmp_path / "AppData" / "Battlestate Games" / "BsgLauncher"
    launcher.mkdir(parents=True)
    (launcher / "settings").write_text(json.dumps({"gamesRootDir": str(games_root)}))
    return str(tmp_path / "AppData")


def test_tailer_follows_an_install_that_starts_logging_later(tmp_path, fixtures):
    bsg = tmp_path / "BSG"
    live = bsg / "Escape from Tarkov"
    root, _ = _make_logs(live, fixtures)
    appdata = _launcher(tmp_path, live)
    clock = [0.0]
    switched = []
    t = LogTailer(root, finder=lambda: find_logs_root("", appdata=appdata), clock=lambda: clock[0],
                  on_switch=switched.append)
    assert [type(e) for e in t.poll()] == [RaidInfo, RaidStarted, RaidEnded]
    tdir = bsg / "EFT Tournament" / "Logs" / "log_2026.11.28_9-30-00_1.3.0.2.48779"
    tdir.mkdir(parents=True)
    (tdir / "2026.11.28_9-30-00_1.3.0.2.48779 application_000.log").write_text(
        "2026-11-28 10:05:00.000|1.3.0.2.48779|Info|application|GameStarted:1(1) real:1(1) diff:0\n")
    future = time.time() + 5
    os.utime(tdir, (future, future))
    clock[0] = 5.0
    assert t.poll() == []                     # rescans every 10 s, not every poll
    clock[0] = 11.0
    ev = t.poll()
    assert [type(e) for e in ev] == [RaidStarted]
    assert switched == [bsg / "EFT Tournament" / "Logs"]
    assert t.root == bsg / "EFT Tournament" / "Logs"


def test_find_logs_root_looks_in_battlestate_folders_on_other_drives(tmp_path):
    d = tmp_path / "D" / "Battlestate Games" / "EFT"
    (d / "Logs" / "log_2026.11.28_9-00-00_1.3.0.0.2").mkdir(parents=True)
    got = find_logs_root("", appdata=str(tmp_path / "nope"), bsg_dirs=[tmp_path / "D" / "Battlestate Games"])
    assert got == d / "Logs"


def test_logs_candidates_lists_every_install(tmp_path):
    from killlog.tarkovlog import logs_candidates

    live = tmp_path / "BSG" / "Escape from Tarkov"
    tourney = tmp_path / "BSG" / "EFT Tournament"
    for p in (live, tourney):
        (p / "Logs" / "log_2026.11.01_1-00-00_1.3.0.0.1").mkdir(parents=True)
    appdata = _launcher(tmp_path, live)
    assert set(logs_candidates("", appdata=appdata, bsg_dirs=[])) == {live / "Logs", tourney / "Logs"}


def test_check_advice_for_old_log_and_two_installs(tmp_path):
    from datetime import date

    from killlog.check import logs_advice

    a, b = tmp_path / "A" / "Logs", tmp_path / "B" / "Logs"
    notes = logs_advice([a, b], newest=datetime(2026, 11, 20, 21, 0), today=date(2026, 11, 28))
    text = " ".join(notes)
    assert "2 Tarkov installs" in text and "Nov 20" in text
    assert logs_advice([a], newest=datetime(2026, 11, 28, 9, 0), today=date(2026, 11, 28)) == []
