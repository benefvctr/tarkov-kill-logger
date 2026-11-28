"""Turn one kill-list row into a log record (one CSV / sheet row)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from .killlist import KillRow, is_pmc
from .links import vod_link
from .twitch import TwitchError, match_channel, video_at

STAGES = {date(2026, 11, 28): "1", date(2026, 11, 29): "2"}


@dataclass(frozen=True)
class MyStream:
    video_id: str | None     # this stream's VOD, if Twitch is saving one
    started_at: datetime     # when that VOD starts
    delay_s: int = 0         # OBS stream delay, if any


def utc_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hms(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def kill_key(raid_start: datetime, row: KillRow) -> str:
    return f"{raid_start:%Y%m%dT%H%M%S}-{row.elapsed}-{row.name}"


def build_record(row: KillRow, raid_start: datetime, map_name: str, gql, roster: dict[str, str],
                 my: MyStream | None, screenshot: str, lead_s: int = 30) -> dict[str, str]:
    kill_time = raid_start + timedelta(seconds=row.elapsed)
    notes: list[str] = []
    channel = guess = raid_link = death_link = ""
    if is_pmc(row):
        if not row.name.strip("?"):
            notes.append("no dogtag name")
        else:
            m = match_channel(row.name, roster, gql, when=kill_time)
            channel, guess = m.channel, m.guess
            if m.error:
                notes.append(m.error)
            elif m.how == "offline":
                notes.append("a channel with this name exists but was not streaming")
            elif m.how == "fuzzy":
                notes.append("channel_guess is a close name among live Tarkov streams, check it")
            if channel:
                try:
                    user = gql.user(channel)
                except TwitchError:
                    user = None
                    notes.append("twitch lookup failed")
                else:
                    if user is None:
                        notes.append("roster channel not found on Twitch")
                video = video_at(user, kill_time) if user else None
                if video:
                    raid_link = vod_link(video.id, (raid_start - video.created_at).total_seconds(), lead_s)
                    death_link = vod_link(video.id, (kill_time - video.created_at).total_seconds(), lead_s)
                elif user is not None:
                    notes.append("no VOD")
    my_link = ""
    if my is not None and my.video_id:
        my_link = vod_link(my.video_id, (kill_time - my.started_at).total_seconds() + my.delay_s, lead_s)
    return {
        "kill_key": kill_key(raid_start, row),
        "stage": STAGES.get(raid_start.astimezone().date(), ""),
        "map": map_name,
        "raid_start_utc": utc_z(raid_start),
        "kill_time_utc": utc_z(kill_time),
        "elapsed": hms(row.elapsed),
        "victim": row.name,
        "level": "" if row.level is None else str(row.level),
        "faction": row.faction,
        "status": row.status,
        "channel": channel,
        "channel_guess": guess,
        "victim_raid_start_link": raid_link,
        "victim_death_link": death_link,
        "my_vod_link": my_link,
        "screenshot": screenshot,
        "notes": "; ".join(notes),
    }
