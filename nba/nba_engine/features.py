"""Features for one player before one game (stage 2).

Every feature of a (player, game) row is built only from games whose
results were known before that game's tip-off: a game counts once its
`available_at` (its final whistle) is strictly earlier than the tip-off.
This is enforced in one place: each kind of history (the player's games,
each team's games, the league) is turned into a "state after this game"
table, and a row takes the latest state whose time is before its tip-off
(`pandas.merge_asof`, exact matches excluded). Nothing else reads history.

Feature groups (version `f1`, FEATURE_NAMES lists them all):

- recent form: minutes, points, rebounds and assists averaged over the
  player's last 5, 10 and 20 games played; minutes as an exponentially
  weighted average and their spread; per-minute rates over 10 and 20 games;
  how often he started; his last game's minutes and role.
- season: averages for this season so far, blended with last season's
  while few games are played (a prior worth PRIOR_GAMES games).
- rest and schedule: days since his last game and his team's, back-to-back,
  team games in the last 7 days, team games he missed since his last one,
  a team change since his last game.
- opponent and pace: both teams' pace (possessions per 48), the
  opponent's points, rebounds and assists allowed per 100 possessions, each
  also relative to the league so far; the same prior blend.
- the game: home, playoffs or play-in, the team's game number in the season.

Missing is missing: a feature that can't be known (no earlier games) is
NaN, never zero, and the counts (games_played, season_games) say how much
history stands behind the rest.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

VERSION = "f1"
STATS = ("minutes", "points", "rebounds", "assists")
WINDOWS = (5, 10, 20)
RATE_WINDOWS = (10, 20)
PRIOR_GAMES = 10          # weight of last season's average early in a season
EWM_HALFLIFE = 5          # games
BAD_FLAGS = ("impossible", "duplicate")   # rows not used as history
SEASON_TYPES = ("regular", "play-in", "playoffs")


# ---------------------------------------------------------------- loading

def _frame(conn, sql: str, args=()) -> pd.DataFrame:
    cur = conn.execute(sql, args)
    return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])


def load(conn) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """games, player_games and team_games of the seasons the engine uses."""
    games = _frame(conn, """
        select game_id, season, season_type, home_team_id, away_team_id, tipoff_at, status, final_at
        from nba.games where season_type in ('regular', 'play-in', 'playoffs')""")
    pg = _frame(conn, """
        select game_id, player_id, team_id, opponent_id, home, starter, did_not_play,
               minutes, points, rebounds, assists, flags, available_at
        from nba.player_games""")
    tg = _frame(conn, """
        select game_id, team_id, opponent_id, minutes, points, rebounds, assists, possessions, available_at
        from nba.team_games""")
    return _types(games), _types(pg), _types(tg)


def _types(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in ("tipoff_at", "final_at", "available_at"):
        if c in df:
            df[c] = pd.to_datetime(df[c], utc=True)
    for c in ("minutes", "points", "rebounds", "assists", "possessions"):
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


# ---------------------------------------------------------------- states

def _asof(left: pd.DataFrame, right: pd.DataFrame, left_on: str, right_on: str, by: str | tuple | None,
          suffix: str = "") -> pd.DataFrame:
    """For each left row, the latest right row with right_on < left_on
    (strictly earlier). The one place history is joined to a row."""
    left = left.sort_values(left_on, kind="stable")
    right = right.sort_values(right_on, kind="stable")
    if suffix:
        keep = {by} if isinstance(by, str) else set(by or ())
        right = right.rename(columns={c: c + suffix for c in right.columns if c not in keep})
        right_on = right_on + suffix
    kw = {}
    if isinstance(by, tuple):
        kw = dict(left_by=by[0], right_by=by[1])
    elif by:
        kw = dict(by=by)
    return pd.merge_asof(left, right, left_on=left_on, right_on=right_on, direction="backward",
                         allow_exact_matches=False, **kw)


def history_rows(pg: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """The games a player played that count as history: played, with
    minutes, and not flagged impossible or duplicate."""
    h = pg.merge(games[["game_id", "tipoff_at", "season"]], on="game_id")
    bad = h["flags"].fillna("").str.contains("|".join(BAD_FLAGS))
    h = h[~h["did_not_play"].astype(bool) & h["minutes"].notna() & ~bad]
    return h.sort_values(["player_id", "available_at"], kind="stable").reset_index(drop=True)


def player_states(h: pd.DataFrame) -> pd.DataFrame:
    """One row per history game: the player's state once that game is final."""
    g = h.groupby("player_id", sort=False)
    st = h[["player_id", "available_at", "tipoff_at", "season", "team_id"]].copy()
    st["games_played"] = g.cumcount() + 1
    st["last_minutes"] = h["minutes"]
    st["last_starter"] = h["starter"].astype(float)

    def roll(col: str, w: int, how: str, min_periods: int = 1) -> pd.Series:
        r = g[col].rolling(w, min_periods=min_periods)
        return getattr(r, how)().reset_index(level=0, drop=True)

    for s in STATS:
        for w in WINDOWS:
            st[f"{s}_l{w}"] = roll(s, w, "mean")
    for s in STATS[1:]:
        for w in RATE_WINDOWS:
            mins = roll("minutes", w, "sum")
            st[f"{s}_per_min_l{w}"] = (roll(s, w, "sum") / mins).where(mins > 0)
    st["minutes_ewm"] = g["minutes"].transform(lambda x: x.ewm(halflife=EWM_HALFLIFE).mean())
    st["minutes_std_l10"] = roll("minutes", 10, "std", min_periods=3)
    h2 = h.assign(starter_f=h["starter"].astype(float))
    st["starter_l10"] = h2.groupby("player_id", sort=False)["starter_f"].rolling(10, min_periods=1).mean() \
        .reset_index(level=0, drop=True)

    gs = h.groupby(["player_id", "season"], sort=False)
    st["season_games"] = gs.cumcount() + 1
    for s in STATS:
        st[f"{s}_season"] = gs[s].transform(lambda x: x.expanding().mean())
    return st


def previous_season(h: pd.DataFrame) -> pd.DataFrame:
    """A player's averages over a whole season, keyed by the next season
    (a season is over before the next begins, so this is never future)."""
    p = h.groupby(["player_id", "season"])[list(STATS)].mean()
    p.columns = [f"{c}_prev" for c in p.columns]
    p["prev_season_games"] = h.groupby(["player_id", "season"]).size()
    p = p.reset_index()
    p["season"] += 1
    return p


def team_rows(tg: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """Each team game with what its opponent did (allowed stats)."""
    t = tg.merge(games[["game_id", "season", "tipoff_at"]], on="game_id")
    opp = tg[["game_id", "team_id", "points", "rebounds", "assists", "possessions"]].rename(columns={
        "team_id": "opponent_id", "points": "opp_points", "rebounds": "opp_rebounds",
        "assists": "opp_assists", "possessions": "opp_possessions"})
    t = t.merge(opp, on=["game_id", "opponent_id"])
    ok = t[["minutes", "possessions", "opp_possessions", "points", "opp_points"]].notna().all(axis=1)
    return t[ok & (t["minutes"] > 0)].sort_values(["team_id", "available_at"], kind="stable").reset_index(drop=True)


_SUMS = ("possessions", "minutes", "points", "opp_points", "opp_possessions", "opp_rebounds", "opp_assists")


def _rates(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    out["pace"] = 48 * df["possessions"] / df["minutes"]   # team minutes: 48 a game, more with overtime
    out["off_rtg"] = 100 * df["points"] / df["possessions"]
    out["def_rtg"] = 100 * df["opp_points"] / df["opp_possessions"]
    out["reb_allowed_100"] = 100 * df["opp_rebounds"] / df["opp_possessions"]
    out["ast_allowed_100"] = 100 * df["opp_assists"] / df["opp_possessions"]
    return out


RATES = ("pace", "off_rtg", "def_rtg", "reb_allowed_100", "ast_allowed_100")


def team_states(t: pd.DataFrame) -> pd.DataFrame:
    """A team's season-so-far rates once each of its games is final."""
    cum = t.groupby(["team_id", "season"], sort=False)[list(_SUMS)].cumsum()
    st = t[["team_id", "season", "available_at"]].copy()
    st["team_season_games"] = t.groupby(["team_id", "season"], sort=False).cumcount() + 1
    return pd.concat([st, _rates(cum)], axis=1)


def team_previous(t: pd.DataFrame) -> pd.DataFrame:
    p = _rates(t.groupby(["team_id", "season"])[list(_SUMS)].sum())
    p.columns = [f"{c}_prev" for c in p.columns]
    p = p.reset_index()
    p["season"] += 1
    return p


def league_states(t: pd.DataFrame) -> pd.DataFrame:
    """League rates for the season so far, after each game is final."""
    t = t.sort_values("available_at", kind="stable")
    cum = t.groupby("season", sort=False)[list(_SUMS)].cumsum()
    st = t[["season", "available_at"]].copy()
    r = _rates(cum)
    st["lg_pace"], st["lg_rtg"] = r["pace"], r["off_rtg"]
    st["lg_reb_100"], st["lg_ast_100"] = r["reb_allowed_100"], r["ast_allowed_100"]
    st["lg_games"] = t.groupby("season", sort=False).cumcount() + 1
    return st


def league_previous(t: pd.DataFrame) -> pd.DataFrame:
    r = _rates(t.groupby("season")[list(_SUMS)].sum())
    p = pd.DataFrame({"lg_pace_prev": r["pace"], "lg_rtg_prev": r["off_rtg"],
                      "lg_reb_100_prev": r["reb_allowed_100"], "lg_ast_100_prev": r["ast_allowed_100"]})
    p = p.reset_index()
    p["season"] += 1
    return p


def blend(cur: pd.Series, n: pd.Series, prev: pd.Series, k: float = PRIOR_GAMES) -> pd.Series:
    """This season's value, pulled toward last season's while n is small."""
    n = n.fillna(0)
    c, p = cur.where(n > 0), prev
    both = (n * c + k * p) / (n + k)
    return both.where(c.notna() & p.notna(), c.where(c.notna(), p))


# ---------------------------------------------------------------- schedule

def _np(s: pd.Series) -> np.ndarray:
    """UTC times as numpy datetime64 (NaT for missing)."""
    return s.dt.tz_convert("UTC").dt.tz_localize(None).to_numpy()


def _schedule(targets: pd.DataFrame, games: pd.DataFrame, team_col: str) -> pd.DataFrame:
    """Rest and schedule from the team's finished games before tip-off."""
    fin = games[games["status"] == "final"]
    rows = pd.concat([fin[["home_team_id", "tipoff_at", "final_at", "season"]].rename(columns={"home_team_id": "t"}),
                      fin[["away_team_id", "tipoff_at", "final_at", "season"]].rename(columns={"away_team_id": "t"})])
    out = pd.DataFrame(index=targets.index)
    rest = np.full(len(targets), np.nan)
    last7 = np.full(len(targets), np.nan)
    game_no = np.full(len(targets), np.nan)
    done = np.zeros(len(targets))
    tip = _np(targets["tipoff_at"])
    for team, idx in targets.groupby(team_col).indices.items():
        r = rows[rows["t"] == team].sort_values("final_at")
        fa = _np(r["final_at"])
        ti = _np(r["tipoff_at"])
        se = r["season"].to_numpy()
        k = np.searchsorted(fa, tip[idx], side="left")          # finished strictly before tip-off
        done[idx] = k
        has = k > 0
        prev_tip = np.where(has, ti[np.maximum(k - 1, 0)], np.datetime64("NaT", "ns"))
        rest[idx] = np.where(has, (tip[idx] - prev_tip) / np.timedelta64(1, "D"), np.nan)
        lo = np.searchsorted(fa, tip[idx] - np.timedelta64(7, "D"), side="left")
        last7[idx] = k - lo
        tseason = targets["season"].to_numpy()[idx]
        game_no[idx] = [1 + int(np.sum(se[:kk] == s)) for kk, s in zip(k, tseason)]
    out["rest_days"] = rest
    out["games_last_7d"] = last7
    out["game_no"] = game_no
    out["_team_games_done"] = done
    return out


def _team_games_done_at(games: pd.DataFrame, team: pd.Series, at: pd.Series) -> np.ndarray:
    """How many of each team's games were final at or before `at`."""
    fin = games[games["status"] == "final"]
    out = np.full(len(team), np.nan)
    tt, aa = team.to_numpy(), _np(at)
    for t in pd.unique(tt):
        m = tt == t
        fa = np.sort(_np(pd.concat([fin.loc[fin["home_team_id"] == t, "final_at"],
                                    fin.loc[fin["away_team_id"] == t, "final_at"]])))
        ok = m & ~pd.isna(aa)
        out[ok] = np.searchsorted(fa, aa[ok], side="right")
    return out


# ---------------------------------------------------------------- build

def targets_from_history(pg: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """Every stored player line as a row to describe (for training and backtests)."""
    t = pg[["game_id", "player_id", "team_id", "opponent_id", "home", "did_not_play"]].rename(
        columns={"did_not_play": "absent"}).merge(games[["game_id", "season", "season_type", "tipoff_at"]], on="game_id")
    t["absent"] = t["absent"].fillna(False).astype(bool)
    return t[t["season_type"].isin(SEASON_TYPES)].reset_index(drop=True)


def build(games: pd.DataFrame, pg: pd.DataFrame, tg: pd.DataFrame,
          targets: pd.DataFrame | None = None) -> pd.DataFrame:
    """Features for each target row (game_id, player_id, team_id,
    opponent_id, home, season, season_type, tipoff_at), from history only."""
    if targets is None:
        targets = targets_from_history(pg, games)
    x = targets.reset_index(drop=True).copy()
    x["_row"] = np.arange(len(x))

    h = history_rows(pg, games)
    ps = player_states(h)
    x = _asof(x, ps.drop(columns=["season", "tipoff_at"]).rename(columns={"team_id": "last_team_id"})
              .assign(_p_at=lambda d: d["available_at"]).drop(columns=["available_at"]),
              "tipoff_at", "_p_at", "player_id")
    x = x.merge(ps[["player_id", "available_at", "tipoff_at", "season"]].rename(columns={
        "available_at": "_p_at", "tipoff_at": "_p_tip", "season": "_p_season"}), on=["player_id", "_p_at"], how="left")

    # Season figures only count in the same season.
    same = x["_p_season"] == x["season"]
    for c in ["season_games"] + [f"{s}_season" for s in STATS]:
        x[c] = x[c].where(same)
    x = x.merge(previous_season(h), on=["player_id", "season"], how="left")
    x["season_games"] = x["season_games"].fillna(0)
    for s in STATS:
        x[f"{s}_season_blend"] = blend(x[f"{s}_season"], x["season_games"], x[f"{s}_prev"])
    x["games_played"] = x["games_played"].fillna(0)

    # Rest, schedule, missed games.
    x["days_since_last_game"] = (x["tipoff_at"] - x["_p_tip"]) / pd.Timedelta(days=1)
    sch = _schedule(x, games, "team_id")
    x = pd.concat([x, sch], axis=1)
    opp = _schedule(x, games, "opponent_id")
    x["opp_rest_days"] = opp["rest_days"]
    x["back_to_back"] = (x["rest_days"] < 1.6).astype(float).where(x["rest_days"].notna())
    x["opp_back_to_back"] = (x["opp_rest_days"] < 1.6).astype(float).where(x["opp_rest_days"].notna())
    x["team_changed"] = (x["last_team_id"] != x["team_id"]).astype(float).where(x["last_team_id"].notna())
    at_last = _team_games_done_at(games, x["team_id"], x["_p_at"])
    x["missed_team_games"] = (x["_team_games_done"] - at_last).where(
        (x["team_changed"] == 0) & x["_p_at"].notna())

    # Team, opponent and league context.
    t = team_rows(tg, games)
    ts = team_states(t)
    tp = team_previous(t)
    for side, col in (("team", "team_id"), ("opp", "opponent_id")):
        s = ts.rename(columns={"team_id": col, "season": f"_{side}_season",
                               "available_at": f"_{side}_at"})
        s = s.rename(columns={c: f"{side}_{c}" for c in list(RATES) + ["team_season_games"]})
        x = _asof(x, s, "tipoff_at", f"_{side}_at", col)
        same = x[f"_{side}_season"] == x["season"]
        n = x[f"{side}_team_season_games"].where(same).fillna(0)
        p = tp.rename(columns={"team_id": col}).rename(columns={f"{r}_prev": f"_{side}_{r}_prev" for r in RATES})
        x = x.merge(p, on=[col, "season"], how="left")
        for r in RATES:
            x[f"{side}_{r}"] = blend(x[f"{side}_{r}"].where(same), n, x[f"_{side}_{r}_prev"])
        x[f"{side}_season_games"] = n
    ls = league_states(t).rename(columns={"season": "_lg_season", "available_at": "_lg_at"})
    x = _asof(x, ls, "tipoff_at", "_lg_at", None)
    x = x.merge(league_previous(t), on="season", how="left")
    same = x["_lg_season"] == x["season"]
    lg_n = (x["lg_games"].where(same).fillna(0)) / 15   # league games -> about one per team
    for c in ("lg_pace", "lg_rtg", "lg_reb_100", "lg_ast_100"):
        x[c] = blend(x[c].where(same), lg_n, x[f"{c}_prev"])

    x["game_pace"] = (x["team_pace"] + x["opp_pace"]) / 2
    x["game_pace_rel"] = x["game_pace"] / x["lg_pace"]
    x["opp_def_rel"] = x["opp_def_rtg"] / x["lg_rtg"]
    x["opp_reb_allowed_rel"] = x["opp_reb_allowed_100"] / x["lg_reb_100"]
    x["opp_ast_allowed_rel"] = x["opp_ast_allowed_100"] / x["lg_ast_100"]
    x["home"] = x["home"].astype(float)
    x["playoffs"] = (x["season_type"] == "playoffs").astype(float)
    x["play_in"] = (x["season_type"] == "play-in").astype(float)

    x = pd.concat([x, absences(x)], axis=1)

    times = x[["_p_at", "_team_at", "_opp_at", "_lg_at"]]
    x["as_of"] = times.max(axis=1)
    x = x.sort_values("_row").reset_index(drop=True)
    return x[KEYS + FEATURE_NAMES]


ROTATION_MINUTES = 15.0   # a teammate whose absence moves minutes
NEW_ABSENCE_GAMES = 3     # missed at most this many team games: the others' recent figures don't show it yet

ABSENCE_FEATURES = ["team_out_min", "team_out_pts", "team_out_reb", "team_out_ast", "team_out_starters",
                    "opp_out_min", "opp_out_pts", "opp_out_reb", "opp_out_ast", "opp_out_starters"]


def absences(x: pd.DataFrame) -> pd.DataFrame:
    """What the team is missing tonight: rotation teammates out of this game who played lately.

    x["absent"] is who won't play: from the box score for past games (did not play), from the
    injury report before an upcoming one (predict.py). A teammate out for weeks is left out of
    the sums: the others' recent games already show his absence."""
    absent = x["absent"].fillna(False).astype(bool) if "absent" in x else pd.Series(False, index=x.index)
    new = absent & (x["minutes_ewm"] >= ROTATION_MINUTES) & (x["missed_team_games"].fillna(99) <= NEW_ABSENCE_GAMES)
    parts = pd.DataFrame({
        "team_out_min": x["minutes_ewm"].where(new, 0.0), "team_out_pts": x["points_l10"].where(new, 0.0),
        "team_out_reb": x["rebounds_l10"].where(new, 0.0), "team_out_ast": x["assists_l10"].where(new, 0.0),
        "team_out_starters": ((x["starter_l10"] >= 0.5) & new).astype(float)}, index=x.index).fillna(0.0)
    key = [x["game_id"], x["team_id"]]
    own = parts.groupby(key).transform("sum")
    # The same sums for the other team: a rival without its rebounder leaves rebounds to take.
    team = parts.groupby(key).sum()
    opp = pd.MultiIndex.from_arrays([x["game_id"], x["opponent_id"]])
    theirs = team.reindex(opp).fillna(0.0).set_axis(x.index)
    theirs.columns = ["opp" + c[len("team"):] for c in theirs.columns]
    return pd.concat([own, theirs], axis=1)


KEYS = ["game_id", "player_id", "team_id", "opponent_id", "season", "season_type", "tipoff_at", "as_of"]

FEATURE_NAMES = (
    [f"{s}_l{w}" for s in STATS for w in WINDOWS]
    + [f"{s}_per_min_l{w}" for s in STATS[1:] for w in RATE_WINDOWS]
    + ["minutes_ewm", "minutes_std_l10", "starter_l10", "last_minutes", "last_starter", "games_played"]
    + [f"{s}_season" for s in STATS] + ["season_games"]
    + [f"{s}_prev" for s in STATS] + ["prev_season_games"]
    + [f"{s}_season_blend" for s in STATS]
    + ["days_since_last_game", "rest_days", "back_to_back", "opp_rest_days", "opp_back_to_back",
       "games_last_7d", "missed_team_games", "team_changed", "game_no"]
    + [f"team_{r}" for r in RATES] + [f"opp_{r}" for r in RATES] + ["team_season_games", "opp_season_games"]
    + ["lg_pace", "lg_rtg", "game_pace", "game_pace_rel", "opp_def_rel", "opp_reb_allowed_rel", "opp_ast_allowed_rel"]
    + ["home", "playoffs", "play_in"]
    + ABSENCE_FEATURES
)


def labels(pg: pd.DataFrame) -> pd.DataFrame:
    """What happened, for the same rows (kept apart from the features)."""
    return pg[["game_id", "player_id", "did_not_play", "minutes", "points", "rebounds", "assists", "flags",
               "available_at"]]
