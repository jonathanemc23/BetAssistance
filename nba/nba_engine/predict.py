"""Predictions for upcoming games (stage 4).

For every scheduled game in the next HORIZON_HOURS: the rotation players
on each team (their latest game was for that team, within ACTIVE_DAYS, and
they average MIN_MINUTES or more recently), their
features as of now (only games already final), and from the chosen model
per market a whole distribution for minutes, points, rebounds and assists
if they play. Stored insert-only in nba.predictions, with the model
version, the features it used, how much history stands behind it, and the
availability report applied, if any:

- out: no prediction;
- questionable: P(plays) from the report (or the default), stored beside
  the distribution, which stays "if he plays";
- restricted (a minutes cap): minutes and, through them, the counts capped.

A prediction is made again only when the model version changes or a newer
availability report exists. The server reads these rows and works out
Over/Under/Push for the line a user types from the stored probabilities.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from . import dists
from . import features as F
from .availability import QUESTIONABLE_PLAY_PROBABILITY
from .backtest import dataset
from .feature_report import leaks
from .models import COUNTS, FAMILIES, MARKETS, Forecast, code_hash, params_json, version

# The family used per market: the best in the walk-forward backtest
# (lowest CRPS, reports/stage-4.md).
PRODUCTION = {"minutes": "blend", "points": "gbm", "rebounds": "blend", "assists": "gbm"}
HORIZON_HOURS = 36
ACTIVE_DAYS = 21
MIN_MINUTES = 10.0     # rotation players only (recent weighted minutes): props exist for them
PMF_TAIL = 1e-4

# The features stored with each prediction, to explain it on the screens.
SHOWN = {
    "minutes": ["minutes_l5", "minutes_l10", "minutes_ewm", "minutes_season", "starter_l10", "rest_days",
                "back_to_back", "missed_team_games", "games_played"],
    "points": ["points_l5", "points_l10", "points_season_blend", "points_per_min_l20", "opp_def_rel",
               "game_pace_rel", "home"],
    "rebounds": ["rebounds_l5", "rebounds_l10", "rebounds_season_blend", "rebounds_per_min_l20",
                 "opp_reb_allowed_rel", "game_pace_rel", "home"],
    "assists": ["assists_l5", "assists_l10", "assists_season_blend", "assists_per_min_l20",
                "opp_ast_allowed_rel", "game_pace_rel", "home"],
}


def upcoming(games: pd.DataFrame, now: datetime, hours: int = HORIZON_HOURS) -> pd.DataFrame:
    t = pd.Timestamp(now)
    g = games[(games["status"] == "scheduled") & (games["tipoff_at"] > t)
              & (games["tipoff_at"] <= t + pd.Timedelta(hours=hours))]
    return g[g["season_type"].isin(F.SEASON_TYPES)]


def roster_targets(games: pd.DataFrame, pg: pd.DataFrame, up: pd.DataFrame, now: datetime) -> pd.DataFrame:
    """One row per (upcoming game, player on either team)."""
    t = pd.Timestamp(now)
    known = pg[pg["available_at"] < t].merge(games[["game_id", "tipoff_at"]], on="game_id")
    last = known.sort_values("tipoff_at").groupby("player_id").tail(1)
    last = last[last["tipoff_at"] >= t - pd.Timedelta(days=ACTIVE_DAYS)][["player_id", "team_id"]]
    rows = []
    for _, g in up.iterrows():
        for team, opp, home in ((g.home_team_id, g.away_team_id, True), (g.away_team_id, g.home_team_id, False)):
            for pid in last.loc[last["team_id"] == team, "player_id"]:
                rows.append(dict(game_id=g.game_id, player_id=pid, team_id=team, opponent_id=opp, home=home,
                                 season=g.season, season_type=g.season_type, tipoff_at=g.tipoff_at))
    return pd.DataFrame(rows, columns=["game_id", "player_id", "team_id", "opponent_id", "home", "season",
                                       "season_type", "tipoff_at"])


def reports(conn, game_ids: list[str], as_of: datetime) -> pd.DataFrame:
    """The latest availability report per (player, game) made by as_of."""
    cur = conn.execute(
        """select distinct on (player_id, game_id) id, player_id, game_id, status, minutes_cap, play_probability,
                  reported_at
           from nba.player_availability where game_id = any(%s) and reported_at <= %s
           order by player_id, game_id, reported_at desc""", (game_ids, as_of))
    return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])


def quality(x: pd.DataFrame) -> np.ndarray:
    """high: 20+ games behind it and 5+ this season; medium: 5+; low: fewer."""
    gp, sg = x["games_played"].to_numpy(), x["season_games"].to_numpy()
    return np.where((gp >= 20) & (sg >= 5), "high", np.where(gp >= 5, "medium", "low"))


def _pmf_json(p: np.ndarray) -> str:
    c = np.cumsum(p)
    lo = int(np.searchsorted(c, PMF_TAIL))
    hi = int(np.searchsorted(c, 1 - PMF_TAIL))
    return json.dumps({"from": lo, "p": [round(float(v), 5) for v in p[lo:hi + 1]]}, separators=(",", ":"))


def _shown(x: pd.DataFrame, i: int, market: str) -> str:
    vals = {k: (None if pd.isna(v) else round(float(v), 3)) for k, v in x.iloc[i][SHOWN[market]].items()}
    return json.dumps(vals, separators=(",", ":"))


def rows_for(x: pd.DataFrame, f: Forecast, market: str, model_version: str, now: datetime, run_id: str,
             play_p: np.ndarray, report_id: list, model) -> list[tuple]:
    q = quality(x)
    mean, p10, p50, p90 = f.mean(market), f.quantile(market, 0.1), f.quantile(market, 0.5), f.quantile(market, 0.9)
    out = []
    for i in range(len(x)):
        if market == "minutes":
            dist, pmf = "quantile_grid", None
            params = {"levels": f"(i+0.5)/{dists.N_Q}", "q": [round(float(v), 2) for v in f.minutes_q[i]]}
        else:
            dist, pmf = "negbin_mixture", _pmf_json(f.pmf[market][i])
            params = {"rate_per_minute": round(float(f.rate[market][i]), 5), "nb_size": round(model.size[market], 3),
                      "calibrated": True}
        out.append((x.player_id.iat[i], x.game_id.iat[i], market, market, model_version, now, x.as_of.iat[i],
                    float(mean[i]), float(p50[i]), float(p10[i]), float(p90[i]), dist,
                    json.dumps(params, separators=(",", ":")), pmf, _shown(x, i, market), q[i],
                    report_id[i], float(play_p[i]), run_id))
    return out


def run(conn, now: datetime, run_id: str, hours: int = HORIZON_HOURS, log=None) -> dict:
    games, pg, tg = F.load(conn)
    up = upcoming(games, now, hours)
    summary = {"games": len(up), "players": 0, "predictions": 0, "out": 0, "skipped": 0}
    if up.empty:
        return summary
    targets = roster_targets(games, pg, up, now)
    rep = reports(conn, up["game_id"].tolist(), now)
    # Who is out tonight, as the injury report says: the teammates' missing minutes (features.absences).
    out_now = set(zip(rep.loc[rep["status"] == "out", "player_id"], rep.loc[rep["status"] == "out", "game_id"]))
    targets["absent"] = [(p, g) in out_now for p, g in zip(targets["player_id"], targets["game_id"])]
    x = F.build(games, pg, tg, targets=targets)
    # No history, no prediction; and only rotation players.
    x = x[(x["games_played"] >= 1) & (x["minutes_ewm"] >= MIN_MINUTES)].reset_index(drop=True)
    if leaks(x) or (x["as_of"] > pd.Timestamp(now)).any():
        raise RuntimeError("features use information from tip-off or later")

    x = x.merge(rep.rename(columns={"id": "report_id"}), on=["player_id", "game_id"], how="left")
    out = x["status"] == "out"
    summary["out"] = int(out.sum())
    x = x[~out].reset_index(drop=True)

    # Made again only for a new model version or a newer availability report.
    versions = {m: version(PRODUCTION[m]) for m in MARKETS}
    done = pd.DataFrame(conn.execute(
        """select player_id, game_id, market, model_version, max(predicted_at) at from nba.predictions
           where game_id = any(%s) and not backtest group by 1, 2, 3, 4""", (up["game_id"].tolist(),)).fetchall(),
        columns=["player_id", "game_id", "market", "model_version", "at"])

    play_p = np.where(x["status"] == "questionable",
                      x["play_probability"].fillna(QUESTIONABLE_PLAY_PROBABILITY), 1.0).astype(float)
    cap = x["minutes_cap"].astype(float).to_numpy()
    report_id = [None if pd.isna(v) else int(v) for v in x["report_id"]]

    d = dataset(F.build(games, pg, tg), F.labels(pg))
    d = d[d["available_at"] < pd.Timestamp(now)]
    fitted, forecasts = {}, {}
    for fam in sorted(set(PRODUCTION.values())):
        fitted[fam] = FAMILIES[fam]().fit(d)
        forecasts[fam] = fitted[fam].predict(x, minutes_cap=cap)

    h = code_hash()
    rows = []
    for m in MARKETS:
        fam = PRODUCTION[m]
        # The model making today's predictions is the market's production model; the one before it retires.
        conn.execute("update nba.models set status = 'retired' where name = %s and status = 'production' and version <> %s",
                     (m, versions[m]))
        conn.execute(
            """insert into nba.models (name, version, family, params_json, code_hash, trained_to, trained_at, status, notes)
               values (%s, %s, %s, %s, %s, %s, %s, 'production', 'daily predictions')
               on conflict (name, version) do update set trained_to = excluded.trained_to,
                                                         trained_at = excluded.trained_at, status = 'production'""",
            (m, versions[m], fam, params_json(fitted[fam]), h, d["available_at"].max(), now))
        new = rows_for(x, forecasts[fam], m, versions[m], now, run_id, play_p, report_id, fitted[fam])
        prev = done[(done.market == m) & (done.model_version == versions[m])].set_index(["player_id", "game_id"])["at"]
        for r, (pid, gid, rep_at) in zip(new, zip(x["player_id"], x["game_id"], x["reported_at"])):
            at = prev.get((pid, gid))
            if at is not None and (pd.isna(rep_at) or rep_at <= at):
                summary["skipped"] += 1
                continue
            rows.append(r)
    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany(
                """insert into nba.predictions (player_id, game_id, market, model_name, model_version, predicted_at,
                       as_of, mean, median, p10, p90, distribution, dist_params_json, pmf_json, features_json,
                       data_quality, availability_id, play_probability, run_id)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", rows)
    summary["players"] = int(x["player_id"].nunique())
    summary["predictions"] = len(rows)
    if log:
        log.info("predicted %s", summary)
    return summary
