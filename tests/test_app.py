from datetime import datetime, timedelta, timezone

from PIL import Image

from killlog.app import Logger
from killlog.config import Config
from killlog.killlist import KillListFrame, KillRow
from killlog.obs_frames import ObsRequestFailed, ObsUnavailable, StreamInfo
from killlog.tarkovlog import RaidEnded, RaidInfo, RaidStarted
from killlog.twitch import TwitchError, User, Video

T0 = datetime(2026, 11, 28, 10, 5, 0, tzinfo=timezone.utc).astimezone()

ROWS = [KillRow(1, "Customs", 300, "Ratshooter-TTV", 42, "USEC", "Killed"),
        KillRow(2, "Customs", 400, "Sasha Boroda", None, "SCAV", "Killed"),
        KillRow(3, "Customs", 500, "???", None, "PMC", "???")]
LIST = KillListFrame(ROWS, False, False, "RAID ENDED YOUR KILL LIST")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Tailer:
    def __init__(self):
        self.pending = []

    def poll(self):
        out, self.pending = self.pending, []
        return out


class Frames:
    def __init__(self, clock):
        self.clock = clock
        self.grabs = []
        self.attempts = 0
        self.down = False
        self.info = StreamInfo(False, None, 0)
        self.req_fail = 0
        self.info_error = None

    def grab(self, width):
        self.attempts += 1
        if self.req_fail:
            self.req_fail -= 1
            raise ObsRequestFailed("GetSourceScreenshot returned code 702")
        if self.down:
            raise ObsUnavailable("OBS is not running or its websocket is off")
        self.grabs.append((self.clock.t, width))
        return Image.new("RGB", (width, width * 9 // 16), (40, 40, 40))

    def stream_info(self, now=None):
        if self.info_error:
            raise self.info_error
        return self.info


class Reader:
    def __init__(self, seq):
        self.seq = list(seq)

    def __call__(self, img):
        return self.seq.pop(0) if self.seq else None


class Sink:
    def __init__(self):
        self.recs = []

    def write(self, rec):
        self.recs.append(rec)
        return True


class Gql:
    def __init__(self, users=None):
        self.users = users or {}

    def user(self, login):
        return self.users.get(login)

    def tarkov_live(self):
        return []


class Inline:
    def submit(self, fn, *a, **k):
        fn(*a, **k)


def make(reader=None, tailer=True, users=None, ended=None, captures=None):
    clock = Clock()
    t = Tailer() if tailer else None
    frames = Frames(clock)
    sink = Sink()
    out = []
    lg = Logger(t, frames, reader or Reader([]), [sink], Gql(users), {}, Config(twitch_channel="leth1"),
                clock=clock, wall=lambda: T0 + timedelta(seconds=clock.t - 1000), out=out.append,
                executor=Inline(), captures=captures, ended=ended or (lambda img: False))
    return lg, clock, t, frames, sink, out


def run(lg, clock, ticks):
    for _ in range(ticks):
        clock.t += 0.5
        lg.step()


def raid(t, start=T0, minutes=20):
    t.pending = [RaidInfo(start, "bigmap", "sid1"), RaidStarted(start)]


def end(t, start=T0, minutes=20):
    t.pending = [RaidEnded(start + timedelta(minutes=minutes))]


def test_no_grabs_during_raid():
    lg, clock, t, frames, sink, out = make()
    raid(t)
    run(lg, clock, 600)
    assert frames.grabs == [] and frames.attempts == 0
    assert any("Raid started" in m for m in out)


def test_grabs_after_raid_end_until_list_done():
    lg, clock, t, frames, sink, out = make(Reader([None, None, LIST, LIST]))
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 40)
    assert len(frames.grabs) == 2 + 2 + Logger.DONE_AFTER_MISSES
    assert all(w == 1920 for _, w in frames.grabs)
    gaps = [b[0] - a[0] for a, b in zip(frames.grabs, frames.grabs[1:])]
    assert min(gaps) >= 0.5
    assert any("Kill list read: 3 rows, 2 PMC" in m for m in out)


def test_only_pmc_rows_recorded():
    lg, clock, t, frames, sink, out = make(Reader([LIST]))
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 20)
    assert [r["victim"] for r in sink.recs] == ["Ratshooter-TTV", "???"]
    assert {r["faction"] for r in sink.recs} <= {"USEC", "BEAR", "PMC"}
    rec = sink.recs[0]
    assert rec["raid_start_utc"] == T0.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert rec["map"] == "Customs" and rec["elapsed"] == "00:05:00"


def test_gives_up_after_300s():
    lg, clock, t, frames, sink, out = make()
    raid(t)
    lg.step()
    end(t)
    start = clock.t
    run(lg, clock, 800)
    assert frames.grabs and frames.grabs[-1][0] - start <= 300.5
    assert 590 <= len(frames.grabs) <= 602
    assert any("No kill list" in m for m in out)
    assert sink.recs == []


def test_new_raid_stops_grabbing():
    lg, clock, t, frames, sink, out = make()
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 10)
    n = len(frames.grabs)
    raid(t, start=T0 + timedelta(minutes=25))
    run(lg, clock, 100)
    assert len(frames.grabs) == n


def test_cut_off_warning():
    cut = KillListFrame(ROWS, True, False, "")
    lg, clock, t, frames, sink, out = make(Reader([cut]))
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 20)
    assert any("scroll to the bottom before NEXT" in m for m in out)


def test_fallback_polling_without_logs():
    lg, clock, t, frames, sink, out = make(tailer=False)
    run(lg, clock, 40)                        # 20 s
    assert frames.grabs and all(w == 640 for _, w in frames.grabs)
    gaps = [b[0] - a[0] for a, b in zip(frames.grabs, frames.grabs[1:])]
    assert min(gaps) >= 3.0 and 6 <= len(frames.grabs) <= 7


def test_fallback_raid_ended_starts_full_watch():
    seen = {"n": 0}

    def ended(img):
        seen["n"] += 1
        return seen["n"] == 2

    lg, clock, t, frames, sink, out = make(Reader([None, LIST]), tailer=False, ended=ended)
    run(lg, clock, 30)
    assert any(w == 1920 for _, w in frames.grabs)
    assert [r["victim"] for r in sink.recs] == ["Ratshooter-TTV", "???"]
    assert "raid start estimated" in sink.recs[0]["notes"]


def test_obs_down_keeps_logging_raids():
    lg, clock, t, frames, sink, out = make()
    frames.down = True
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 120)                       # 60 s of the watch window
    assert any("Raid started" in m for m in out) and any("Raid ended" in m for m in out)
    assert sum("OBS" in m and "not" in m for m in out) == 1
    assert frames.attempts <= 3


def test_my_vod_link_uses_delay():
    started = T0 - timedelta(hours=1)
    me = User("leth1", "Leth1", started, "777", [Video("777", started + timedelta(seconds=5), 3600, True)])
    lg, clock, t, frames, sink, out = make(Reader([LIST]), users={"leth1": me})
    frames.info = StreamInfo(True, started, 20)
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 20)
    kill = T0 + timedelta(seconds=300)
    offset = (kill - (started + timedelta(seconds=5))).total_seconds() + 20 - 30
    h, rem = divmod(int(offset), 3600)
    m, s = divmod(rem, 60)
    assert sink.recs[0]["my_vod_link"] == f"https://www.twitch.tv/videos/777?t={h}h{m:02d}m{s:02d}s"


def test_kill_list_frames_saved(tmp_path):
    lg, clock, t, frames, sink, out = make(Reader([LIST, LIST]), captures=tmp_path)
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 20)
    pngs = sorted(tmp_path.glob("*.png"))
    assert len(pngs) == 2 and all(p.with_suffix(".txt").exists() for p in pngs)
    assert sink.recs[0]["screenshot"].endswith(pngs[0].name)


class Boom:
    """Reader that raises on the frames listed in `bad`, else plays `seq`."""

    def __init__(self, seq, bad):
        self.seq, self.bad, self.n = list(seq), set(bad), 0

    def __call__(self, img):
        self.n += 1
        if self.n in self.bad:
            raise ValueError("odd frame")
        return self.seq.pop(0) if self.seq else None


def test_reader_error_is_a_skipped_frame():
    lg, clock, t, frames, sink, out = make(Boom([LIST, LIST], bad={2}))
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 30)                       # must not raise
    assert [r["victim"] for r in sink.recs] == ["Ratshooter-TTV", "???"]
    assert sum("odd frame" in m for m in out) == 1


def test_tailer_error_does_not_stop_the_logger():
    lg, clock, t, frames, sink, out = make(Reader([LIST]))
    calls = {"n": 0}
    real = t.poll

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("log folder vanished")
        return real()

    t.poll = flaky
    lg.step()                                # must not raise
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 20)
    assert [r["victim"] for r in sink.recs] == ["Ratshooter-TTV", "???"]
    assert sum("log folder vanished" in m for m in out) == 1


def test_obs_request_error_skips_the_frame_without_backing_off():
    lg, clock, t, frames, sink, out = make(Reader([LIST]))
    frames.req_fail = 2
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 6)                         # 3 s: two failed grabs, then the list
    assert len(frames.grabs) >= 1
    run(lg, clock, 20)
    assert [r["victim"] for r in sink.recs] == ["Ratshooter-TTV", "???"]
    assert sum("702" in m for m in out) == 1


def test_stream_info_request_error_still_saves_the_kills():
    lg, clock, t, frames, sink, out = make(Reader([LIST]))
    frames.info_error = ObsRequestFailed("GetProfileParameter returned code 600")
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 20)
    assert [r["victim"] for r in sink.recs] == ["Ratshooter-TTV", "???"]


def test_shutdown_closes_sinks_and_reports():
    class Held(Sink):
        def close(self):
            return "kills.csv was locked, so 1 kill(s) went to kills_pending_x.csv"

    lg, clock, t, frames, sink, out = make()
    lg.sinks = [Held()]
    lg.shutdown()
    assert any("kills_pending_x.csv" in m for m in out)


def test_screenshot_path_in_the_record_is_relative(tmp_path):
    lg, clock, t, frames, sink, out = make(Reader([LIST]), captures=tmp_path / "captures")
    raid(t)
    lg.step()
    end(t)
    run(lg, clock, 20)
    png = sorted((tmp_path / "captures").glob("*.png"))[0]
    assert sink.recs[0]["screenshot"] == f"captures/{png.name}"
