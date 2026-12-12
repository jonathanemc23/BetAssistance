"""Bookmakers' player-prop odds (EV Engine, phase 2), from PropLine.

PropLine's free tier gives the current odds only (history and closing lines
are paid), so the engine keeps its own history: every run stores a snapshot
of each book's main line per player, market and game, and writes a new row
only when the line or a price changed. The latest row before tip-off is the
last price seen, close to the closing line.

Matching to our ids, never guessed:
- a game: both teams (by nickname: "LA Clippers" and "Los Angeles Clippers"
  are both Clippers) and a tip-off within 12 hours of the provider's;
- a player: the same name, once a team tag ("(DEN)"), accents, punctuation
  and suffixes (Jr., III) are set aside, among players whose latest game was
  for one of the two teams; failing that, the same first initial and surname
  ("Cam Johnson", "C. Johnson" for Cameron Johnson) when only one player of
  the two teams has them. Two candidates or none: player_id stays null, the
  name is kept, and a later run fills the id once the name matches.

Only sportsbooks: DFS boards (PrizePicks, Underdog, Pick6) price every pick
at even money, which is not a price.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlencode

import pandas as pd

log = logging.getLogger("nba.odds")

BASE_URL = "https://api.prop-line.com/v1"
SPORT = "basketball_nba"
MARKETS = {"player_points": "points", "player_rebounds": "rebounds", "player_assists": "assists"}
DFS_BOOKS = {"prizepicks", "underdog", "pick6"}
# Stored but not a sportsbook's price: exchanges and prediction markets (a quote, not a book's
# line with its margin), pick'em sites (every pick near even money) and sweepstakes apps. Left out
# of the market backtest, the stacker and the picks.
NOT_SPORTSBOOKS = {"kalshi", "polymarket", "polymarket_us", "novig", "prophetx", "sporttrade",
                   "dabble", "parlayplay", "sleeper", "dst_propbuilder", "betr_picks",
                   "fliff", "sportzino", "rebet"}
PARTIAL_PERIODS = {"q1", "q2", "q3", "q4", "h1", "h2"}
MATCH_HOURS = 12
SOURCE = "propline"


def decimal(american: float | int | None) -> float | None:
    """American odds as decimal: +150 -> 2.50, -110 -> 1.909."""
    if american is None:
        return None
    a = float(american)
    if a >= 100:
        return round(1 + a / 100, 4)
    if a <= -100:
        return round(1 + 100 / -a, 4)
    return None


_SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b")
_TEAM_TAG = re.compile(r"\s*\([A-Za-z]{2,4}\)\s*$")


def name_key(name: str) -> str:
    s = unicodedata.normalize("NFKD", _TEAM_TAG.sub("", name)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]", " ", s.replace("'", "").replace(".", ""))
    s = _SUFFIX.sub(" ", s)
    return " ".join(s.split())


def initial_key(key: str) -> str | None:
    """First initial and surname of a name key: "cameron johnson" -> "c johnson"."""
    parts = key.split()
    return f"{parts[0][0]} {' '.join(parts[1:])}" if len(parts) >= 2 else None


def match_player(names: dict[str, list[str]], name: str) -> str | None:
    """Our player id for a provider name, from roster(); None unless exactly one player fits."""
    key = name_key(name)
    ids = names.get(key, [])
    if not ids and initial_key(key):
        ids = sorted({p for k, ps in names.items() if initial_key(k) == initial_key(key) for p in ps})
    return ids[0] if len(ids) == 1 else None


def nickname(team_name: str) -> str:
    """The last word of a team's name: Lakers, Clippers, 76ers, Blazers."""
    return team_name.strip().split()[-1].lower()


@dataclass(frozen=True)
class Quote:
    """One book's main line for one player and market."""
    player_name: str
    source_player_id: str | None
    market: str
    bookmaker: str
    line: float
    over_price: float | None
    under_price: float | None


def parse_event_odds(body: dict) -> list[Quote]:
    """Main lines from a per-event odds answer, one Quote per (book, player, market)."""
    quotes: dict[tuple, dict] = {}
    for book in body.get("bookmakers") or []:
        bk = book.get("key")
        if not bk or bk in DFS_BOOKS:
            continue
        for m in book.get("markets") or []:
            market = MARKETS.get(m.get("key"))
            if market is None or m.get("line_type", "main") != "main" or m.get("period") in PARTIAL_PERIODS:
                continue
            for o in m.get("outcomes") or []:
                side = (o.get("name") or "").lower()
                player, point = o.get("description"), o.get("point")
                if side not in ("over", "under") or not player or point is None:
                    continue
                q = quotes.setdefault((bk, market, player, float(point)),
                                      {"pid": o.get("player_id"), "over": None, "under": None})
                q[side] = decimal(o.get("price"))
                q["pid"] = q["pid"] or o.get("player_id")
    return [Quote(player, v["pid"], market, bk, line, v["over"], v["under"])
            for (bk, market, player, line), v in quotes.items()]


class PropLine:
    """The few calls the engine needs. get(url) -> text (PoliteGetter with the key header)."""

    def __init__(self, get, base_url: str = BASE_URL):
        self.get, self.base_url = get, base_url.rstrip("/")

    def events(self) -> list[dict]:
        return json.loads(self.get(f"{self.base_url}/sports/{SPORT}/events"))

    def event_odds(self, event_id) -> dict:
        q = urlencode({"markets": ",".join(MARKETS)})
        return json.loads(self.get(f"{self.base_url}/sports/{SPORT}/events/{event_id}/odds?{q}"))


def match_game(event: dict, games: pd.DataFrame, teams: dict[str, str]) -> str | None:
    """Our game_id for a provider event, or None. teams: team_id -> name."""
    by_nick = {nickname(n): t for t, n in teams.items()}
    home, away = by_nick.get(nickname(event.get("home_team", "") or "?")), by_nick.get(
        nickname(event.get("away_team", "") or "?"))
    if not home or not away:
        return None
    t = pd.Timestamp(event["commence_time"])
    g = games[(games.home_team_id == home) & (games.away_team_id == away)
              & ((games.tipoff_at - t).abs() <= pd.Timedelta(hours=MATCH_HOURS))]
    return g.game_id.iat[0] if len(g) == 1 else None


def roster(conn, game_id: str) -> dict[str, list[str]]:
    """name key -> player ids, for players whose latest game was for one of this game's teams."""
    rows = conn.execute(
        """with g as (select home_team_id, away_team_id, tipoff_at from nba.games where game_id = %s),
                last as (select distinct on (pg.player_id) pg.player_id, pg.team_id
                         from nba.player_games pg join nba.games gg using (game_id)
                         where gg.tipoff_at < (select tipoff_at from g)
                         order by pg.player_id, gg.tipoff_at desc)
           select p.player_id, p.name from last join nba.players p using (player_id)
           where last.team_id in ((select home_team_id from g), (select away_team_id from g))""", (game_id,)).fetchall()
    out: dict[str, list[str]] = {}
    for pid, name in rows:
        out.setdefault(name_key(name), []).append(pid)
    return out


def store(conn, game_id: str, event_id, quotes: list[Quote], now: datetime, run_id: str, source: str = SOURCE,
          names: dict[str, list[str]] | None = None) -> dict:
    """Insert the quotes that differ from the latest row stored from the same source for the same
    (game, player, market, book). names: from roster() unless given."""
    names = names if names is not None else roster(conn, game_id)
    last = {}
    for name, market, book, line, op, up in conn.execute(
            """select distinct on (player_name, market, bookmaker) player_name, market, bookmaker, line, over_price,
                      under_price
               from nba.odds_snapshots where game_id = %s and source = %s
               order by player_name, market, bookmaker, fetched_at desc, id desc""", (game_id, source)).fetchall():
        last[(name, market, book)] = (line, op, up)
    rows, unmatched, pids = [], set(), {}
    for q in quotes:
        if q.player_name not in pids:
            pids[q.player_name] = match_player(names, q.player_name)
        pid = pids[q.player_name]
        if pid is None:
            unmatched.add(q.player_name)
        if last.get((q.player_name, q.market, q.bookmaker)) == (q.line, q.over_price, q.under_price):
            continue
        rows.append((game_id, pid, q.player_name, q.market, q.bookmaker, q.line, q.over_price, q.under_price, source,
                     str(event_id), q.source_player_id, now, run_id))
    with conn.cursor() as cur:
        # rows stored before the name could be matched get their id now
        fill = [(pid, game_id, name) for name, pid in pids.items() if pid]
        if fill:
            cur.executemany("""update nba.odds_snapshots set player_id = %s
                               where game_id = %s and player_name = %s and player_id is null""", fill)
        if rows:
            cur.executemany(
                """insert into nba.odds_snapshots (game_id, player_id, player_name, market, bookmaker, line, over_price,
                       under_price, source, source_event_id, source_player_id, fetched_at, run_id)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", rows)
    return {"stored": len(rows), "unchanged": len(quotes) - len(rows), "unmatched": sorted(unmatched)}


def run(conn, client: PropLine, now: datetime, run_id: str, hours: int = 36) -> dict:
    """Snapshot the odds of every game starting within `hours`."""
    games = pd.DataFrame(conn.execute(
        "select game_id, home_team_id, away_team_id, tipoff_at from nba.games where tipoff_at > %s and tipoff_at <= %s",
        (now, now + timedelta(hours=hours))).fetchall(), columns=["game_id", "home_team_id", "away_team_id", "tipoff_at"])
    summary = {"events": 0, "games": 0, "quotes": 0, "stored": 0, "unmatched_players": 0, "unmatched_events": 0}
    if games.empty:
        return summary
    games["tipoff_at"] = pd.to_datetime(games["tipoff_at"], utc=True)
    teams = dict(conn.execute("select team_id, name from nba.teams").fetchall())
    for ev in client.events():
        t = pd.Timestamp(ev.get("commence_time"))
        if t.tzinfo is None:
            t = t.tz_localize("UTC")
        if not (pd.Timestamp(now) < t <= pd.Timestamp(now + timedelta(hours=hours + MATCH_HOURS))):
            continue
        summary["events"] += 1
        gid = match_game(ev, games, teams)
        if gid is None:
            summary["unmatched_events"] += 1
            log.warning("no game for %s @ %s at %s", ev.get("away_team"), ev.get("home_team"), ev.get("commence_time"))
            continue
        quotes = parse_event_odds(client.event_odds(ev["id"]))
        res = store(conn, gid, ev["id"], quotes, now, run_id)
        summary["games"] += 1
        summary["quotes"] += len(quotes)
        summary["stored"] += res["stored"]
        summary["unmatched_players"] += len(res["unmatched"])
        if res["unmatched"]:
            log.info("%s: players not matched: %s", gid, ", ".join(res["unmatched"]))
    return summary
