"""Twitch VOD links that land a little before the moment."""
from __future__ import annotations


def vod_link(video_id: str, offset_s: float, lead_s: int = 30) -> str:
    t = max(0, int(offset_s - lead_s))
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"https://www.twitch.tv/videos/{video_id}?t={h}h{m:02d}m{s:02d}s"
