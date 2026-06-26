"""sports — fixture-driven topics for a sports channel (no API key needed).

Pulls the day's matches (finished + upcoming) from TheSportsDB's free endpoint
and turns them into a ranked clip plan: the match that JUST finished -> its star
player -> reactions -> ratings -> previews of what's next. This is the priority
order that tracks what people search for right around a match.

Leagues and star-player hints come from config (discovery.sports).
"""
from __future__ import annotations

import datetime as _dt
import json
import urllib.request
from dataclasses import dataclass

from clips_auto.providers.base import mk_topic

_API = "https://www.thesportsdb.com/api/v1/json/3/eventsday.php"
_FINISHED = {"FT", "AET", "PEN", "Match Finished", "Finished"}


@dataclass
class Match:
    league: str
    home: str
    away: str
    home_score: "int | None"
    away_score: "int | None"
    status: str
    finished: bool

    @property
    def label(self) -> str:
        if self.finished and self.home_score is not None:
            return f"{self.home} {self.home_score}-{self.away_score} {self.away}"
        return f"{self.home} vs {self.away}"

    @property
    def winner(self) -> "str | None":
        if not self.finished or self.home_score is None:
            return None
        if self.home_score > self.away_score:
            return self.home
        if self.away_score > self.home_score:
            return self.away
        return None


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _matches_on(date: str, leagues) -> list:
    data = _get(f"{_API}?d={date}&s=Soccer")
    out = []
    for e in (data.get("events") or []):
        lg = e.get("strLeague") or ""
        if leagues and not any(k.lower() in lg.lower() for k in leagues):
            continue
        status = (e.get("strStatus") or "").strip() or "NS"
        hs, as_ = _to_int(e.get("intHomeScore")), _to_int(e.get("intAwayScore"))
        out.append(Match(
            lg, (e.get("strHomeTeam") or "").strip(), (e.get("strAwayTeam") or "").strip(),
            hs, as_, status, status in _FINISHED or hs is not None,
        ))
    return out


def topics_for(cfg: dict, date: "str | None" = None) -> list:
    disc = cfg["discovery"]
    sp = disc.get("sports") or {}
    leagues = tuple(sp.get("leagues") or ["World Cup"])
    stars = {str(k).lower(): v for k, v in (sp.get("stars") or {}).items()}
    lo, hi = disc["min_source_sec"], disc["max_source_sec"]
    date = date or _dt.date.today().isoformat()
    tomorrow = (_dt.date.fromisoformat(date) + _dt.timedelta(days=1)).isoformat()

    todays = _matches_on(date, leagues)
    finished = [m for m in todays if m.finished]
    upcoming = [m for m in todays if not m.finished]
    upcoming += [m for m in _matches_on(tomorrow, leagues) if not m.finished]
    if not finished:  # nothing done yet today -> yesterday's results are the hot content
        y = (_dt.date.fromisoformat(date) - _dt.timedelta(days=1)).isoformat()
        finished = [m for m in _matches_on(y, leagues) if m.finished]

    def star(team: str) -> str:
        return stars.get((team or "").lower(), f"{team} star player")

    topics = []
    for m in finished:
        pair, teams = f"{m.home} vs {m.away}", [m.home, m.away]
        topics.append(mk_topic("highlights", f"{pair} highlights", m.label,
                               must_include=teams, min_sec=max(lo, 240), max_sec=hi))
        topics.append(mk_topic("reaction", f"{pair} reaction", m.label,
                               must_include=teams, min_sec=lo, max_sec=hi))
        st = m.winner or m.home
        topics.append(mk_topic("player", f"{star(st)} interview", m.label,
                               must_include=[star(st)], min_sec=lo, max_sec=hi))
        topics.append(mk_topic("ratings", f"{pair} player ratings", m.label,
                               must_include=teams, min_sec=lo, max_sec=hi))
    for m in upcoming:
        pair = f"{m.home} vs {m.away}"
        topics.append(mk_topic("preview", f"{pair} preview", pair,
                               must_include=[m.home, m.away], min_sec=lo, max_sec=hi))
        topics.append(mk_topic("player", f"{star(m.home)} interview", pair,
                               must_include=[star(m.home)], min_sec=lo, max_sec=hi))

    seen, out = set(), []
    for t in topics:
        if t["query"].lower() in seen:
            continue
        seen.add(t["query"].lower())
        out.append(t)
    return out
