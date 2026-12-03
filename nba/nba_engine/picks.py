"""The day's candidate lines (EV Engine, stage 4).

For every player prop of the next games with bookmakers' odds stored, the
model that also reads the market (market.fit_stacker, the production
'stacker' in nba.models) gives the chance of each side at each book's line.
The pick for the prop is the side and book with the highest EV; it is
stored with its chance, the lowest odds worth taking (1 / chance), and what
the model alone and the books said, in nba.picks (insert-only: the latest
row before tip-off is the pick of record, graded later against the box
score).

Inputs, all known before tip-off: the latest production prediction for the
player, game and market (nba.predictions), and the latest line of each book
(nba.odds_snapshots), with lines far from every other book's left out as
data errors (market.clean).

Not a recommendation to bet and not a stake: the screens show each pick
with the backtest's evidence and its own running record.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from . import market as M

log = logging.getLogger("nba.picks")

HOURS = 36


def stacker(conn) -> tuple[str, dict] | None:
    row = conn.execute("select version, params_json from nba.models where name = 'stacker' and status = 'production' "
                       "order by trained_at desc limit 1").fetchone()
    return (row[0], json.loads(row[1])) if row else None


def _pmf(js: str) -> np.ndarray:
    d = json.loads(js)
    p = np.zeros(d["from"] + len(d["p"]))
    p[d["from"]:] = d["p"]
    return p / p.sum()


def candidates(conn, now: datetime, hours: int = HOURS) -> pd.DataFrame:
    """One row per line offered for the next games, with the prediction it is read against."""
    rows = conn.execute(
        """with lines as (
             select distinct on (o.game_id, o.player_id, o.market, o.bookmaker)
                    o.game_id, o.player_id, o.market, o.bookmaker, o.line, o.over_price, o.under_price, o.fetched_at
             from nba.odds_snapshots o join nba.games g using (game_id)
             where g.tipoff_at > %(now)s and g.tipoff_at <= %(until)s and o.fetched_at <= %(now)s
               and o.player_id is not null and o.over_price is not null and o.under_price is not null
             order by o.game_id, o.player_id, o.market, o.bookmaker, o.fetched_at desc, o.id desc),
           preds as (
             select distinct on (p.game_id, p.player_id, p.market)
                    p.id, p.game_id, p.player_id, p.market, p.mean, p.pmf_json, p.features_json
             from nba.predictions p
             where not p.backtest and p.pmf_json is not null and p.predicted_at <= %(now)s
             order by p.game_id, p.player_id, p.market, p.predicted_at desc, p.id desc)
           select l.game_id, l.player_id, l.market, l.bookmaker, l.line, l.over_price, l.under_price, l.fetched_at,
                  p.id, p.mean, p.pmf_json, p.features_json
           from lines l join preds p using (game_id, player_id, market)""",
        {"now": now, "until": now + timedelta(hours=hours)}).fetchall()
    return pd.DataFrame(rows, columns=["game_id", "player_id", "market", "book", "line", "over_odds", "under_odds",
                                       "fetched_at", "prediction_id", "mean", "pmf_json", "features_json"])


def score(c: pd.DataFrame, st: dict) -> pd.DataFrame:
    """Chances of each side at each line: the model alone, the books, and the model that reads both."""
    pmfs = [_pmf(js) for js in c["pmf_json"]]
    k = max(len(p) for p in pmfs)
    pmf = np.zeros((len(c), k))
    for i, p in enumerate(pmfs):
        pmf[i, :len(p)] = p
    from . import dists
    po, pu, pp = dists.over_under_push(pmf, c["line"].to_numpy(float))
    io, iu = 1 / c["over_odds"].to_numpy(float), 1 / c["under_odds"].to_numpy(float)
    l10 = [json.loads(f).get(f"{m}_l10") for f, m in zip(c["features_json"], c["market"])]
    r = c.assign(p_push=pp, model_over=po / np.maximum(po + pu, 1e-9), market_over=io / (io + iu),
                 l10=pd.to_numeric(pd.Series(l10, index=c.index), errors="coerce").fillna(c["mean"]))
    r["q_over"] = M.apply_stacker(st, r)
    return r


def choose(r: pd.DataFrame) -> pd.DataFrame:
    """Per prop, the side and book with the highest EV under the stacked chance."""
    live = 1 - r["p_push"]
    ev_o = r["q_over"] * live * (r["over_odds"] - 1) - (1 - r["q_over"]) * live
    ev_u = (1 - r["q_over"]) * live * (r["under_odds"] - 1) - r["q_over"] * live
    over = ev_o >= ev_u
    books = r.groupby(["game_id", "player_id", "market"])["book"].transform("size")
    mkt = r.groupby(["game_id", "player_id", "market"])["market_over"].transform("mean")
    x = pd.DataFrame({
        "game_id": r["game_id"], "player_id": r["player_id"], "market": r["market"],
        "side": np.where(over, "over", "under"), "line": r["line"],
        "prob": np.where(over, r["q_over"], 1 - r["q_over"]), "prob_push": r["p_push"],
        "model_prob": np.where(over, r["model_over"], 1 - r["model_over"]),
        "market_prob": np.where(over, mkt, 1 - mkt),
        "book": r["book"], "odds": np.where(over, r["over_odds"], r["under_odds"]),
        "ev": np.where(over, ev_o, ev_u), "books": books, "prediction_id": r["prediction_id"],
        "odds_fetched_at": r["fetched_at"]})
    x["min_odds"] = 1 / x["prob"]
    x = x.sort_values("ev", ascending=False, kind="stable")
    return x.drop_duplicates(["game_id", "player_id", "market"]).reset_index(drop=True)


def run(conn, now: datetime, run_id: str, hours: int = HOURS) -> dict:
    s = stacker(conn)
    if s is None:
        log.warning("no production stacker yet (run market-backtest): no picks")
        return {"picks": 0, "reason": "no stacker"}
    ver, st = s
    c = candidates(conn, now, hours)
    if c.empty:
        return {"picks": 0, "lines": 0}
    c, dropped = M.clean(c)
    picks = choose(score(c, st))
    rows = [(p.game_id, p.player_id, p.market, p.side, float(p.line), float(p.prob), float(p.prob_push),
             float(p.model_prob), float(p.market_prob), float(p.min_odds), p.book, float(p.odds), float(p.ev),
             int(p.books), int(p.prediction_id), ver, p.odds_fetched_at, now, run_id) for p in picks.itertuples()]
    with conn.cursor() as cur:
        cur.executemany(
            """insert into nba.picks (game_id, player_id, market, side, line, prob, prob_push, model_prob, market_prob,
                   min_odds, book, odds, ev, books, prediction_id, stacker_version, odds_fetched_at, created_at, run_id)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", rows)
    return {"lines": len(c), "left_out": dropped, "picks": len(rows), "ev_above_5": int((picks["ev"] > 0.05).sum()),
            "stacker": ver}
