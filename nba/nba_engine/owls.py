"""Historical closing lines for player props, from an Owls Insight download.

The download is a folder of Parquet files (bought by the user; its licence
forbids passing the files on, so they are never committed: only what this
module derives goes to our database). Two of its datasets hold prop lines:

- player_props_closing: one row per player, market, book and rung, October
  2022 to April 2026. Most rows come from a third-party archive and only
  say they are the close, not when they were quoted; is_main is unknown on
  them, so the main line is the two-sided rung with the most even prices,
  kept only if the fair chance of Over is between 25% and 75% (a book with
  only an alternate rung priced has no main line that day).
- props_closing_lines: the lines each book showed about two minutes before
  tip-off, from September 2026, with the main line marked.

Only points, rebounds and assists; only sportsbooks (no exchanges or
prediction markets); only rungs with both an Over and an Under price; rows
flagged as quoted after the start, filed under the wrong game, or naming a
player two people share in that game are left out.

Each line is stored in nba.odds_snapshots with source 'owls', at the time it
was captured when known and otherwise at tip-off (a close). A game is
matched by both teams and a tip-off on the same US Eastern date, or a day
either side, when exactly one of our games fits; a player by name among the
players of that game's box score, as odds.match_player does it.
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

import pandas as pd

from .odds import Quote, decimal, nickname, roster, store

log = logging.getLogger("nba.owls")

SOURCE = "owls"
MARKETS = {"points": "points", "rebounds": "rebounds", "assists": "assists"}
BOOKS = {"draftkings", "fanduel", "caesars", "betmgm", "espnbet", "pinnacle", "bet365", "betrivers", "fanatics"}
SKIP_FLAGS = {"captured_after_start", "fanduel_derived_wrong_event", "player_name_ambiguous_in_game",
              "ambiguous_game_match", "no_game_match", "event_date_one_day_off", "event_id_shared_by_two_games",
              # the time of the quote can't be known, so it may have been taken after tip-off
              "capture_clock_unknown"}


def _read(folder: Path, dataset: str) -> pd.DataFrame:
    files = sorted(folder.glob(f"{dataset}__nba__*.parquet"))
    if not files:
        return pd.DataFrame()
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def _flags_ok(flags) -> bool:
    return not (set(flags if flags is not None else ()) & SKIP_FLAGS)


def main_rungs(rows: pd.DataFrame) -> pd.DataFrame:
    """One two-sided line per (game, player, market, book): the marked main line, else the most even prices."""
    r = rows[rows["over_price"].notna() & rows["under_price"].notna()].copy()
    if r.empty:
        return r
    r["o"] = r["over_price"].map(decimal)
    r["u"] = r["under_price"].map(decimal)
    r = r[r["o"].notna() & r["u"].notna()]
    r["skew"] = (1 / r["o"] - 1 / r["u"]).abs()
    r["marked"] = r["is_main"].fillna(False).astype(bool)
    r = r.sort_values(["marked", "skew"], ascending=[False, True], kind="stable")
    r = r.drop_duplicates(["game_id", "player_name", "market", "book"], keep="first")
    fair = (1 / r["o"]) / (1 / r["o"] + 1 / r["u"])
    return r[r["marked"] | fair.between(0.25, 0.75)]


def load_lines(folder: Path) -> pd.DataFrame:
    """Two-sided main lines for points, rebounds and assists from both datasets, in one shape."""
    out = []
    a = _read(folder, "player_props_closing")
    if not a.empty:
        a = a[a["game_id"].notna() & a["prop_type"].isin(MARKETS) & a["quality_flags"].map(_flags_ok)]
        a = a.assign(market=a["prop_type"].map(MARKETS), captured=a["captured_at_utc"], structure=None)
        out.append(a)
    b = _read(folder, "props_closing_lines")
    if not b.empty:
        b = b[(b["capture_phase"] == "commence") & b["category"].isin(MARKETS) & b["quality_flags"].map(_flags_ok)]
        b = b.assign(game_id=b["event_id"], market=b["category"].map(MARKETS), captured=b["captured_at"],
                     player_key=None, structure=b["market_structure"])
        out.append(b)
    if not out:
        return pd.DataFrame()
    cols = ["game_id", "player_name", "player_key", "market", "book", "line", "over_price", "under_price",
            "is_main", "captured", "structure"]
    rows = pd.concat([x[cols] for x in out], ignore_index=True)
    rows = rows[rows["book"].isin(BOOKS) & rows["player_name"].notna()]
    rows["line"] = rows["line"].astype(float)
    # A whole-number line may be "N or more" (FanDuel recorded those at N until 2026-10-22): only
    # half-point lines, or whole ones the source marks as over/under, have a known push rule.
    rows = rows[(rows["line"] % 1 == 0.5) | rows["structure"].eq("over_under")]
    return main_rungs(rows)


def load_games(folder: Path) -> pd.DataFrame:
    g = _read(folder, "games")
    if g.empty:
        return g
    return g[["event_id", "event_date", "home_team", "away_team"]].drop_duplicates("event_id")


def match_games(owls: pd.DataFrame, ours: pd.DataFrame, teams: dict[str, str]) -> dict[str, str]:
    """Owls event id -> our game id: both teams and the date of the id (the UTC date of the start).
    Failing an exact date (a start time Owls didn't record), the US Eastern date a day either side,
    when exactly one game fits."""
    by_nick = {nickname(n): t for t, n in teams.items()}
    t = pd.to_datetime(ours["tipoff_at"], utc=True)
    ours = ours.assign(utc_day=t.dt.normalize().dt.tz_localize(None),
                       et_day=t.dt.tz_convert("America/New_York").dt.normalize().dt.tz_localize(None))
    idx = {}
    for row in ours.itertuples():
        idx.setdefault((row.home_team_id, row.away_team_id), []).append((row.utc_day, row.et_day, row.game_id))
    out = {}
    for e in owls.itertuples():
        h, a = by_nick.get(nickname(e.home_team or "?")), by_nick.get(nickname(e.away_team or "?"))
        day = pd.Timestamp(e.event_date).normalize()
        cands = idx.get((h, a), [])
        fits = [gid for u, _, gid in cands if u == day] or [gid for _, d, gid in cands if abs((d - day).days) <= 1]
        if len(fits) == 1:
            out[e.event_id] = fits[0]
    return out


def box_rosters(conn) -> dict[str, dict[str, list[str]]]:
    """game id -> name key -> player ids, from each game's box score."""
    from .odds import name_key
    out: dict[str, dict[str, list[str]]] = {}
    for gid, pid, name in conn.execute(
            "select pg.game_id, pg.player_id, p.name from nba.player_games pg join nba.players p using (player_id)"):
        out.setdefault(gid, {}).setdefault(name_key(name), []).append(pid)
    return out


def run(conn, folder: Path, run_id: str) -> dict:
    """Load the download. The lines from Owls already stored are replaced: they are derived from
    the files, so a fixed reading of the same files gives the same table again."""
    folder = Path(folder)
    lines, owls_games = load_lines(folder), load_games(folder)
    summary = {"lines": len(lines), "games": 0, "stored": 0, "unmatched_games": 0, "unmatched_players": 0}
    if lines.empty:
        return summary
    conn.execute("delete from nba.odds_snapshots where source = %s", (SOURCE,))
    ours = pd.DataFrame(conn.execute("select game_id, home_team_id, away_team_id, tipoff_at from nba.games").fetchall(),
                        columns=["game_id", "home_team_id", "away_team_id", "tipoff_at"])
    teams = dict(conn.execute("select team_id, name from nba.teams").fetchall())
    gmap = match_games(owls_games, ours, teams)
    tip = dict(zip(ours["game_id"], pd.to_datetime(ours["tipoff_at"], utc=True)))
    boxes = box_rosters(conn)
    for eid, g in lines.groupby("game_id", sort=True):
        gid = gmap.get(eid)
        if gid is None:
            summary["unmatched_games"] += 1
            continue
        quotes = [Quote(r.player_name, r.player_key, r.market, r.book, float(r.line), decimal(r.over_price),
                        decimal(r.under_price)) for r in g.itertuples()]
        cap = pd.to_datetime(g["captured"], utc=True).max()
        at = (cap if pd.notna(cap) else tip[gid]).to_pydatetime()
        res = store(conn, gid, eid, quotes, at, run_id, source=SOURCE, names=boxes.get(gid) or roster(conn, gid))
        summary["games"] += 1
        summary["stored"] += res["stored"]
        summary["unmatched_players"] += len(res["unmatched"])
    return summary
