import json
from datetime import datetime, timedelta, timezone

import pytest

from killlog import twitch
from killlog.links import vod_link
from killlog.twitch import Gql, match_channel, normalize_nickname, video_at


def _utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@pytest.fixture
def gql(fixtures):
    d = fixtures / "twitch"

    def transport(query: str) -> dict:
        if 'user(login: "leth1")' in query:
            return json.loads((d / "user_leth1.json").read_text())
        if 'user(login: "stankrat")' in query:
            return json.loads((d / "user_live.json").read_text())
        if "game(" in query:
            return json.loads((d / "tarkov_live.json").read_text())
        return json.loads((d / "user_missing.json").read_text())

    return Gql(transport=transport)


def test_user_parses_videos(gql):
    u = gql.user("leth1")
    assert u.login == "leth1" and u.stream_created_at is None
    assert u.videos[0].id == "2915230172"
    assert u.videos[0].created_at == _utc("2026-10-30T22:39:48Z") and u.videos[0].length_s == 8630


def test_missing_user_is_none(gql):
    assert gql.user("zzzznotarealuser123x") is None


def test_tarkov_live_lists_logins(gql):
    live = gql.tarkov_live()
    assert ("stankrat", "stankRat") in live and len(live) >= 90


@pytest.mark.parametrize("nick,login", [("Ratshooter-TTV", "ratshooter"), ("TTV_Sniper", "sniper"),
                                        ("DonkeyKongTTV", "donkeykong"), ("VaseLineYautja", "vaselineyautja"),
                                        ("Leth1", "leth1"), ("Xenonø5", "xenon05"),
                                        ("Vector—X", "vector_x")])
def test_normalize_strips_ttv(nick, login):
    assert login in normalize_nickname(nick)


def test_roster_wins(gql):
    m = match_channel("VaseLineYautja", {"vaselineyautja": "vaseline_tv"}, gql)
    assert (m.channel, m.how) == ("vaseline_tv", "roster")


def test_exact_match_requires_existing_user(gql):
    m = match_channel("Leth1", {}, gql, when=_utc("2026-10-30T23:00:00Z"))
    assert (m.channel, m.how) == ("leth1", "exact")
    m = match_channel("ZzzzNotARealUser123x", {}, gql)
    assert m.channel == "" and m.how in ("fuzzy", "none")


def test_exact_match_needs_stream_at_that_time(gql):
    # leth1 exists but was not live then and has no VOD covering it: not trusted as exact
    m = match_channel("Leth1", {}, gql, when=_utc("2026-11-28T15:00:00Z"))
    assert m.channel == ""


def test_live_user_is_exact(gql):
    m = match_channel("stankRat-TTV", {}, gql, when=_utc("2026-11-28T01:00:00Z"))
    assert (m.channel, m.how) == ("stankrat", "exact")


def test_fuzzy_only_fills_guess(gql):
    m = match_channel("StankRaat", {}, gql)
    assert m.channel == "" and m.guess == "stankrat" and m.how == "fuzzy"


def test_unknown_victim_is_not_looked_up(gql):
    assert match_channel("???", {}, gql).how == "none"


def test_lookup_failure_returns_none_match():
    def boom(query):
        raise OSError("offline")

    m = match_channel("Leth1", {}, Gql(transport=boom))
    assert m.how == "none" and m.channel == "" and m.error == "twitch lookup failed"


def test_video_at_picks_covering_archive(gql):
    u = gql.user("leth1")
    assert video_at(u, _utc("2026-10-30T23:00:00Z")).id == "2915230172"
    assert video_at(u, _utc("2026-11-01T12:00:00Z")) is None


def test_video_at_recording_open_ended(gql):
    u = gql.user("stankrat")
    v = u.videos[0]
    assert v.recording
    assert video_at(u, v.created_at + timedelta(seconds=v.length_s + 3600)).id == v.id


def test_vod_link_format():
    assert vod_link("123", 3725, 30) == "https://www.twitch.tv/videos/123?t=1h01m35s"


def test_vod_link_clamps_negative():
    assert vod_link("123", 10, 30) == "https://www.twitch.tv/videos/123?t=0h00m00s"


@pytest.mark.network
def test_live_twitch_smoke():
    u = Gql().user("leth1")
    assert u is not None and u.videos


def test_user_lookups_are_cached(fixtures):
    calls = []

    def transport(query):
        calls.append(query)
        return json.loads((fixtures / "twitch" / "user_leth1.json").read_text())

    g = Gql(transport=transport)
    assert g.user("leth1") is not None and g.user("Leth1") is not None
    assert len(calls) == 1
