"""Find a victim's Twitch channel and the VOD that covers a moment.

Uses Twitch's public GraphQL endpoint (the one twitch.tv itself calls), which
needs no account or API key. Read-only lookups.
"""
from __future__ import annotations

import difflib
import json
import re
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

GQL_URL = "https://gql.twitch.tv/gql"
CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
_LOGIN = re.compile(r"^[a-z0-9_]{2,25}$")
_CURSOR = re.compile(r"^[A-Za-z0-9=_\-]+$")
_AFFIX = re.compile(r"^(?:ttv|twitch)[_-]?|[_-]?(?:ttv|twitch)$", re.I)
FUZZY_CUTOFF = 0.8


class TwitchError(Exception):
    pass


@dataclass(frozen=True)
class Video:
    id: str
    created_at: datetime
    length_s: int
    recording: bool


@dataclass(frozen=True)
class User:
    login: str
    display_name: str
    stream_created_at: datetime | None
    live_video_id: str | None
    videos: list[Video] = field(default_factory=list)


@dataclass(frozen=True)
class Match:
    channel: str      # trusted: roster, or an existing channel that was streaming then
    guess: str        # a likely channel for a human to confirm
    how: str          # roster | exact | offline | fuzzy | none
    error: str = ""


def _ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _urllib_transport(query: str) -> dict:
    body = json.dumps({"query": query}).encode()
    req = urllib.request.Request(GQL_URL, data=body, method="POST", headers={
        "Client-ID": CLIENT_ID, "Content-Type": "application/json"})
    last: Exception | None = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read().decode("utf-8"))
        except (OSError, ValueError) as exc:
            last = exc
            if attempt == 0:
                time.sleep(1)
    raise TwitchError(str(last))


class Gql:
    def __init__(self, transport: Callable[[str], dict] | None = None) -> None:
        self._transport = transport or _urllib_transport
        self._live_cache: tuple[float, list[tuple[str, str]]] | None = None
        self._users: dict[str, tuple[float, User | None]] = {}

    def _query(self, q: str) -> dict:
        try:
            resp = self._transport(q)
        except TwitchError:
            raise
        except Exception as exc:  # any transport failure is a lookup failure
            raise TwitchError(str(exc)) from exc
        if not isinstance(resp, dict) or resp.get("data") is None:
            raise TwitchError(f"bad response: {str(resp)[:200]}")
        return resp["data"]

    def user(self, login: str) -> User | None:
        login = login.lower()
        if not _LOGIN.match(login):
            return None
        hit = self._users.get(login)
        if hit and time.monotonic() - hit[0] < 60:
            return hit[1]
        user = self._fetch_user(login)
        self._users[login] = (time.monotonic(), user)
        return user

    def _fetch_user(self, login: str) -> User | None:
        d = self._query(
            f'query {{ user(login: "{login}") {{ login displayName '
            f'stream {{ createdAt archiveVideo {{ id }} }} '
            f'videos(first: 10, type: ARCHIVE, sort: TIME) '
            f'{{ edges {{ node {{ id createdAt lengthSeconds status }} }} }} }} }}')
        u = d.get("user")
        if not u:
            return None
        stream = u.get("stream") or {}
        videos = [Video(n["id"], _ts(n["createdAt"]), int(n.get("lengthSeconds") or 0),
                        n.get("status") == "RECORDING")
                  for n in (e["node"] for e in (u.get("videos") or {}).get("edges", []))]
        return User(u["login"], u.get("displayName") or u["login"], _ts(stream.get("createdAt")),
                    (stream.get("archiveVideo") or {}).get("id"), videos)

    def tarkov_live(self, pages: int = 3) -> list[tuple[str, str]]:
        """(login, display name) of up to 300 channels live in Escape from Tarkov."""
        if self._live_cache and time.monotonic() - self._live_cache[0] < 120:
            return self._live_cache[1]
        out: dict[str, str] = {}
        after = ""
        for _ in range(pages):
            arg = f', after: "{after}"' if after else ""
            d = self._query(
                f'query {{ game(name: "Escape from Tarkov") {{ streams(first: 100{arg}) '
                f'{{ edges {{ cursor node {{ broadcaster {{ login displayName }} }} }} '
                f'pageInfo {{ hasNextPage }} }} }} }}')
            streams = (d.get("game") or {}).get("streams") or {}
            edges = streams.get("edges") or []
            for e in edges:
                b = (e.get("node") or {}).get("broadcaster") or {}
                if b.get("login"):
                    out.setdefault(b["login"], b.get("displayName") or b["login"])
            if not edges or not (streams.get("pageInfo") or {}).get("hasNextPage"):
                break
            after = edges[-1].get("cursor") or ""
            if not after or not _CURSOR.match(after):
                break
        result = list(out.items())
        self._live_cache = (time.monotonic(), result)
        return result


def normalize_nickname(nick: str) -> list[str]:
    """Twitch logins a Tarkov nickname could belong to, most specific first."""
    from .killlist import clean_name
    base = clean_name(nick).strip().lower()
    stripped = _AFFIX.sub("", base)
    out: list[str] = []
    for c in (base.replace("-", "_"), base.replace("-", ""),
              stripped.replace("-", "_"), stripped.replace("-", "")):
        c = c.strip("_")
        if _LOGIN.match(c) and c not in out:
            out.append(c)
    return out


def video_at(user: User, when: datetime) -> Video | None:
    """The archive VOD that was recording at `when` (a live one is open-ended)."""
    best = None
    for v in user.videos:
        if v.created_at > when + timedelta(seconds=60):
            continue
        if not v.recording and when > v.created_at + timedelta(seconds=v.length_s):
            continue
        if best is None or v.created_at > best.created_at:
            best = v
    return best


def _streaming_at(user: User, when: datetime | None) -> bool:
    if when is None:
        return True
    if user.stream_created_at is not None and user.stream_created_at <= when + timedelta(seconds=60):
        return True
    return video_at(user, when) is not None


def match_channel(nick: str, roster: dict[str, str], gql: Gql, when: datetime | None = None) -> Match:
    """Roster first, then an existing channel streaming at `when`, then a fuzzy guess."""
    nick = (nick or "").strip()
    if not nick.strip("?"):
        return Match("", "", "none")
    cands = normalize_nickname(nick)
    lowered = {k.strip().lower(): v.strip() for k, v in roster.items() if v and v.strip()}
    for key in [nick.lower()] + cands:
        if key in lowered:
            return Match(lowered[key], "", "roster")
    try:
        offline = ""
        for c in cands:
            u = gql.user(c)
            if u is None:
                continue
            if _streaming_at(u, when):
                return Match(u.login, "", "exact")
            offline = offline or u.login
        if offline:
            return Match("", offline, "offline")
        live = gql.tarkov_live()
    except TwitchError:
        return Match("", "", "none", error="twitch lookup failed")
    best, best_ratio = "", 0.0
    for login, _display in live:
        for c in cands:
            r = difflib.SequenceMatcher(None, c, login).ratio()
            if r > best_ratio:
                best, best_ratio = login, r
    if best_ratio >= FUZZY_CUTOFF:
        return Match("", best, "fuzzy")
    return Match("", "", "none")
