"""The league's injury report, from ESPN's public feed, as availability reports.

Each run reads ESPN's injury list and writes, for every listed player with a
game in the next hours, a report in nba.player_availability (source 'espn')
when it differs from the latest one for that player and game. The report is
stamped with the time it was read, so a prediction or a pick only ever uses
what was known before it.

How ESPN's status becomes ours:

- Out, Suspension: out (no prediction, no pick).
- Day-To-Day: questionable, with a chance of playing read from the note when it
  says so: ruled out / won't play -> out; doubtful -> 25%; probable / will play
  / available -> 85%; otherwise the default for questionable (availability.py).
  A note older than 2 days may be about an earlier game, so it is not read.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

log = logging.getLogger("nba.injuries")

URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
SOURCE = "espn"
HOURS = 36
NOTE_DAYS = 2

_ATHLETE = re.compile(r"/id/(\d+)")


@dataclass(frozen=True)
class Listed:
    team_source_id: str
    athlete_source_id: str
    name: str
    status: str                       # out or questionable
    play_probability: float | None
    note: str
    updated: datetime | None


def _status(espn_status: str, note: str, fresh: bool) -> tuple[str, float | None] | None:
    s = (espn_status or "").lower()
    if s in ("out", "suspension"):
        return "out", None
    if s not in ("day-to-day", "questionable", "doubtful", "probable"):
        return None
    n = note.lower() if fresh else ""
    if "ruled out" in n or "won't play" in n or "will not play" in n or s == "out":
        return "out", None
    if "doubtful" in n or s == "doubtful":
        return "questionable", 0.25
    if "probable" in n or "will play" in n or "expected to play" in n or s == "probable":
        return "questionable", 0.85
    return "questionable", None


def parse(body: str, now: datetime) -> list[Listed]:
    d = json.loads(body)
    out = []
    for team in d.get("injuries") or []:
        tid = str(team.get("id") or "")
        for i in team.get("injuries") or []:
            a = i.get("athlete") or {}
            sid = str(a.get("id") or "")
            if not sid:
                for link in a.get("links") or []:
                    m = _ATHLETE.search(link.get("href") or "")
                    if m:
                        sid = m.group(1)
                        break
            if not tid or not sid:
                continue
            try:
                updated = datetime.fromisoformat((i.get("date") or "").replace("Z", "+00:00"))
            except ValueError:
                updated = None
            note = i.get("shortComment") or ""
            fresh = updated is not None and now - updated <= timedelta(days=NOTE_DAYS)
            st = _status(i.get("status") or "", note, fresh)
            if st is None:
                continue
            out.append(Listed(tid, sid, a.get("displayName") or "", st[0], st[1], note[:500], updated))
    return out


def store(conn, listed: list[Listed], now: datetime, hours: int = HOURS) -> dict:
    """Reports for the listed players' next game within hours; a player no longer listed whose
    latest ESPN report for that game is out or questionable gets an 'available' one."""
    games = conn.execute(
        """select game_id, home_team_id, away_team_id from nba.games
           where tipoff_at > %s and tipoff_at <= %s and status = 'scheduled' order by tipoff_at""",
        (now, now + timedelta(hours=hours))).fetchall()
    game_of = {}
    for gid, h, a in games:
        game_of.setdefault(h, gid)
        game_of.setdefault(a, gid)
    ext = dict(conn.execute("select entity || ':' || source_id, internal_id from nba.external_ids where source = %s",
                            (SOURCE,)).fetchall())
    latest = {(p, g): (st, pp) for p, g, st, pp in conn.execute(
        """select distinct on (player_id, game_id) player_id, game_id, status, play_probability
           from nba.player_availability where game_id = any(%s) and source = %s
           order by player_id, game_id, reported_at desc, id desc""",
        ([g for g, _, _ in games], SOURCE)).fetchall()}
    summary = {"listed": len(listed), "games": len(games), "written": 0, "cleared": 0, "unknown_players": 0}
    rows, seen = [], set()
    for x in listed:
        team, pid = ext.get(f"team:{x.team_source_id}"), ext.get(f"player:{x.athlete_source_id}")
        gid = game_of.get(team)
        if gid is None:
            continue
        if pid is None:
            summary["unknown_players"] += 1
            continue
        seen.add((pid, gid))
        if latest.get((pid, gid)) == (x.status, x.play_probability):
            continue
        rows.append((pid, gid, x.status, x.play_probability, x.note, now))
        summary["written"] += 1
    for (pid, gid), (st, _) in latest.items():
        if (pid, gid) not in seen and st != "available":
            rows.append((pid, gid, "available", None, "no longer on the injury report", now))
            summary["cleared"] += 1
    with conn.cursor() as cur:
        cur.executemany(
            """insert into nba.player_availability (player_id, game_id, status, play_probability, note, source,
                   reported_at) values (%s, %s, %s, %s, %s, 'espn', %s)""", rows)
    return summary


def run(conn, get, now: datetime, hours: int = HOURS) -> dict:
    return store(conn, parse(get(URL), now), now, hours)
