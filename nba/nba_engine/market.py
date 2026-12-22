"""Backtest against the market (EV Engine, stage 3): does the model beat bookmakers' closing lines?

The same walk-forward as backtest.py (trained only on games final before
each window), with the production family of each market, scored at the lines
books actually offered (nba.odds_snapshots: the last line stored before
tip-off for each player, market and book; historical closes from Owls and,
going forward, our own PropLine snapshots).

For each line:
- the market's chance of Over: 1/over price, with the margin taken out
  (divided by 1/over + 1/under);
- the model's chance of Over among outcomes that are not a push;
- the outcome. A void (the player did not play) is not scored: the
  backtest only has games he played, and books return the stake.

Two questions, each with a 95% interval from a bootstrap of whole dates:
1. Accuracy: is the model's Brier score on Over/Under lower than the
   market's? (Lower is better.)
2. Betting: had 1 unit been put on every side where the model's EV was
   above a threshold, at that book's price, what was the return per unit
   staked (ROI)? A push returns the stake.

This is a test of the past, not a promise: a positive return whose interval
includes 0 is not evidence of an edge.
"""
from __future__ import annotations

import json
from datetime import datetime

import numpy as np
import pandas as pd

from . import dists
from . import features as F
from .backtest import MIN_GAMES, STEP_DAYS, windows
from .models import FAMILIES, version
from .odds import NOT_SPORTSBOOKS
from .predict import PRODUCTION

MARKETS = ("points", "rebounds", "assists")
THRESHOLDS = (0.0, 0.05, 0.10)
BOOTSTRAP = 1000


def closing_lines(conn) -> pd.DataFrame:
    """The last line stored before tip-off per (game, player, market, book), with both prices."""
    rows = conn.execute(
        """select distinct on (o.game_id, o.player_id, o.market, o.bookmaker)
                  o.game_id, o.player_id, o.market, o.bookmaker, o.line, o.over_price, o.under_price, o.source
           from nba.odds_snapshots o join nba.games g using (game_id)
           where o.player_id is not null and o.over_price is not null and o.under_price is not null
             and o.fetched_at <= g.tipoff_at
           order by o.game_id, o.player_id, o.market, o.bookmaker, o.fetched_at desc, o.id desc""").fetchall()
    out = pd.DataFrame(rows, columns=["game_id", "player_id", "market", "book", "line", "over_odds", "under_odds",
                                      "source"])
    return out[~out["book"].isin(NOT_SPORTSBOOKS)].reset_index(drop=True)


def clean(lines: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Leave out a book's line that is far from the others for the same prop: with 3 or more
    books, more than 2 points and 25% away from their median. Those are data errors (Gobert at
    20.5 points where four books had 10.5), not prices anyone could take."""
    key = ["game_id", "player_id", "market"]
    g = lines.groupby(key)["line"]
    n, med = g.transform("size"), g.transform("median")
    gap = (lines["line"] - med).abs()
    bad = (n >= 3) & (gap > 2) & (gap > 0.25 * med.abs())
    return lines[~bad].reset_index(drop=True), int(bad.sum())


def score(test: pd.DataFrame, f, market: str, lines: pd.DataFrame) -> pd.DataFrame:
    """One row per line offered on a test row: model and market chances, the outcome, EV per side."""
    t = test.reset_index(drop=True)
    key = t[["game_id", "player_id"]].assign(i=np.arange(len(t)))
    m = lines[lines.market == market].merge(key, on=["game_id", "player_id"])
    if m.empty:
        return m
    i = m["i"].to_numpy()
    line = m["line"].to_numpy(float)
    po, pu, pp = dists.over_under_push(f.pmf[market][i], line)
    y = t[f"y_{market}"].to_numpy()[i]
    o, u = m["over_odds"].to_numpy(float), m["under_odds"].to_numpy(float)
    io, iu = 1 / o, 1 / u
    out = m.drop(columns="i").assign(
        date=t["tipoff_at"].dt.tz_convert("America/New_York").dt.date.to_numpy()[i],
        season=t["season"].to_numpy()[i], y=y,
        p_over=po, p_under=pu, p_push=pp,
        model_over=po / np.maximum(po + pu, 1e-9), market_over=io / (io + iu), margin=io + iu - 1,
        result=np.where(y > line, 1, np.where(y < line, -1, 0)),
        mean=dists.pmf_mean(f.pmf[market][i]), l10=t[f"{market}_l10"].to_numpy()[i],
        ev_over=po * (o - 1) - pu, ev_under=pu * (u - 1) - po)
    for c in sorted({c for cs in CONTEXT.values() for c in cs}):
        if c in t:
            out[c] = t[c].to_numpy(float)[i]
    return out


def walk_forward(d: pd.DataFrame, lines: pd.DataFrame, start: datetime, end: datetime, log=None) -> pd.DataFrame:
    games_with_lines = set(lines["game_id"])
    out = []
    for t0, t1 in windows(start, end, STEP_DAYS):
        test = d[(d["tipoff_at"] >= t0) & (d["tipoff_at"] < t1) & (d["games_played"] >= MIN_GAMES)
                 & d["game_id"].isin(games_with_lines)]
        if test.empty:
            continue
        train = d[d["available_at"] < t0]
        assert (train["available_at"] < test["tipoff_at"].min()).all()
        fams = {PRODUCTION[m] for m in MARKETS}
        fc = {fam: FAMILIES[fam]().fit(train).predict(test) for fam in sorted(fams)}
        for m in MARKETS:
            r = score(test, fc[PRODUCTION[m]], m, lines)
            if len(r):
                out.append(r.assign(window=t0))
        if log:
            log.info("window %s..%s: trained on %d rows, %d lines scored", t0.date(), t1.date(), len(train),
                     sum(len(x) for x in out))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


# ---------------------------------------------------------------- the model with the market as an input

STACK_MIN_LINES = 5000


def _logit(p):
    p = np.clip(np.asarray(p, float), 1e-3, 1 - 1e-3)
    return np.log(p / (1 - p))


def stack_features(r: pd.DataFrame) -> pd.DataFrame:
    """What the line says next to what the model says, for each line offered.

    - the market's chance and the model's (log-odds);
    - the model's mean against the line, and the line against the player's last-10 average
      (a line far from his average says the books expect a different role tonight);
    - this book's line and chance against the other books' for the same prop.
    All of it is known before tip-off."""
    key = ["game_id", "player_id", "market"]
    cons = r.groupby(key).agg(c_line=("line", "mean"), c_over=("market_over", "mean"), books=("book", "size"))
    x = r.join(cons, on=key)
    scale = np.sqrt(np.maximum(x["mean"], 1.0))
    f = pd.DataFrame({
        "market_lo": _logit(x["market_over"]), "model_lo": _logit(x["model_over"]),
        "mean_gap": (x["mean"] - x["line"]) / scale, "l10_gap": (x["line"] - x["l10"]) / scale,
        "book_line_gap": (x["line"] - x["c_line"]) / scale,
        "book_chance_gap": _logit(x["market_over"]) - _logit(x["c_over"]),
        "books": np.log(x["books"])}, index=r.index)
    for m in MARKETS:
        f[f"is_{m}"] = (r["market"] == m).astype(float)
    return f


BOOK_GAPS = ("book_line_gap", "book_chance_gap", "books")

# The agents: one model per market that reads the market, its own model and, beside them, what
# the books may price late or loosely for that stat: the rival's allowance, the game's pace, the
# teammates and rivals out tonight. Each fits its own weights (a rebound is not an assist).
CONTEXT = {
    "points": ("opp_def_rel", "game_pace_rel", "team_out_pts", "opp_out_min"),
    "rebounds": ("opp_reb_allowed_rel", "game_pace_rel", "team_out_reb", "opp_out_reb"),
    "assists": ("opp_ast_allowed_rel", "game_pace_rel", "team_out_ast", "opp_out_ast"),
}


def agent_features(r: pd.DataFrame, market: str, context: bool = True) -> pd.DataFrame:
    """The stacker's features for one market's lines, with that market's context: each context
    value against the line's own scale (a 2-rebound gap matters more on a 3.5 line), missing
    values at the market's typical (relative stats 1, absences 0)."""
    f = stack_features(r).drop(columns=[f"is_{m}" for m in MARKETS])
    if context:
        scale = 1 / np.sqrt(np.maximum(r["line"].to_numpy(float), 1.0))
        for c in CONTEXT[market]:
            v = r[c] if c in r else pd.Series(np.nan, index=r.index)
            v = v.fillna(1.0 if c.endswith("_rel") else 0.0)
            f[c] = (np.log(np.maximum(v, 1e-3)) if c.endswith("_rel") else v * scale)
    return f


def stacked(r: pd.DataFrame, min_lines: int = STACK_MIN_LINES, log=None, drop: tuple = (),
            agents: bool = False, context: bool = True) -> pd.DataFrame:
    """The same lines with the chances of a model that also reads the market.

    Walk-forward again: the lines of each window are predicted by a logistic regression
    trained only on the lines of earlier windows (outcomes known by then). Windows before
    min_lines lines exist are left out. Returns the rows scored, with p_over, p_under,
    model_over and EV replaced by the stacked model's.

    agents: one model per market (agent_features, with that market's context unless
    context=False), each trained only on its market's earlier lines."""
    from sklearn.linear_model import LogisticRegression
    if agents:
        parts = [_agent(g, m, min_lines // 3, context) for m, g in r.groupby("market")]
        parts = [x for x in parts if len(x)]
        return pd.concat(parts) if parts else r.iloc[0:0]
    feats = stack_features(r).drop(columns=list(drop))
    out = []
    for w in sorted(r["window"].unique()):
        past = (r["window"] < w) & (r["result"] != 0)
        if past.sum() < min_lines:
            continue
        lr = LogisticRegression(C=1.0, max_iter=2000).fit(feats[past], (r.loc[past, "result"] == 1).astype(int))
        cur = r["window"] == w
        q = lr.predict_proba(feats[cur])[:, 1]
        g = r[cur].copy()
        live = 1 - g["p_push"].to_numpy()
        g["p_over"], g["p_under"], g["model_over"] = q * live, (1 - q) * live, q
        g["ev_over"] = g["p_over"] * (g["over_odds"] - 1) - g["p_under"]
        g["ev_under"] = g["p_under"] * (g["under_odds"] - 1) - g["p_over"]
        out.append(g)
        if log:
            log.info("stacked window %s: trained on %d lines, %d predicted", pd.Timestamp(w).date(), past.sum(), len(g))
    return pd.concat(out) if out else r.iloc[0:0]


def _agent(r: pd.DataFrame, market: str, min_lines: int, context: bool) -> pd.DataFrame:
    """stacked() for one market's lines with its agent's features."""
    from sklearn.linear_model import LogisticRegression
    feats = agent_features(r, market, context)
    out = []
    for w in sorted(r["window"].unique()):
        past = (r["window"] < w) & (r["result"] != 0)
        if past.sum() < min_lines:
            continue
        lr = LogisticRegression(C=1.0, max_iter=2000).fit(feats[past], (r.loc[past, "result"] == 1).astype(int))
        cur = r["window"] == w
        q = lr.predict_proba(feats[cur])[:, 1]
        g = r[cur].copy()
        live = 1 - g["p_push"].to_numpy()
        g["p_over"], g["p_under"], g["model_over"] = q * live, (1 - q) * live, q
        g["ev_over"] = g["p_over"] * (g["over_odds"] - 1) - g["p_under"]
        g["ev_under"] = g["p_under"] * (g["under_odds"] - 1) - g["p_over"]
        out.append(g)
    return pd.concat(out) if out else r.iloc[0:0]


def fit_stacker(r: pd.DataFrame) -> dict:
    """The model that reads the market, fitted on every scored line, as plain numbers: what the
    daily picks apply to the day's lines."""
    from sklearn.linear_model import LogisticRegression
    s = r[r["result"] != 0]
    feats = stack_features(s)
    lr = LogisticRegression(C=1.0, max_iter=2000).fit(feats, (s["result"] == 1).astype(int))
    return {"features": list(feats.columns), "coef": [float(c) for c in lr.coef_[0]],
            "intercept": float(lr.intercept_[0]), "lines": int(len(s)), "books": sorted(s["book"].unique()),
            "from": str(min(s["date"])), "to": str(max(s["date"]))}


def apply_stacker(st: dict, r: pd.DataFrame) -> np.ndarray:
    """P(Over | no push) for each line, from a fitted stacker."""
    f = stack_features(r)[st["features"]].to_numpy(float)
    z = f @ np.asarray(st["coef"]) + st["intercept"]
    return 1 / (1 + np.exp(-z))


def store_stacker(conn, st: dict, now: datetime) -> str:
    """A new production row in nba.models (name 'stacker'); the previous one is retired."""
    from .models import code_hash
    ver = f"stacker-{now:%Y%m%d%H%M}-{code_hash()[:6]}"
    with conn.transaction():
        conn.execute("update nba.models set status = 'retired' where name = 'stacker' and status = 'production'")
        conn.execute(
            """insert into nba.models (name, version, family, params_json, code_hash, trained_to, trained_at, status,
                                       notes)
               values ('stacker', %s, 'stacker', %s, %s, %s, %s, 'production',
                       'logistic regression on the model and the market, fitted on every scored line')""",
            (ver, json.dumps(st), code_hash(), now, now))
    return ver


def diagnose(r: pd.DataFrame, log=None) -> str:
    """Where a stacked model's return comes from, before believing it.

    Variants: without the book-against-book features; the market and those features only
    (no model). And a rule with no model at all: bet the side a book's line leaves open
    against the other books (Over where its line is lowest by 1+, Under where highest)."""
    out = ["| variant | slice | lines | Brier diff | bets EV>5% | ROI | 95% interval |",
           "| --- | --- | --- | --- | --- | --- | --- |"]

    def row(name, st):
        for sl, g in [("all", st), ("2026-27 (lines 2 min before tip)", st[st["season"] == 2027]),
                      ("archive (before 2026-27)", st[st["season"] < 2027])] \
                + [(f"market={m}", gg) for m, gg in st.groupby("market")]:
            if g.empty:
                continue
            a, x = accuracy(g)["diff"], roi(bets(g, 0.05))
            tail = f"{x['n']} | {_pct(x['roi'])} | {_pct(x['lo'])} to {_pct(x['hi'])}" if x["n"] else "0 | | "
            out.append(f"| {name} | {sl} | {a[3]} | {a[0]:+.4f} | {tail} |")

    model_only = ("market_lo", "model_lo", "mean_gap", "l10_gap")
    row("all features", stacked(r))
    row("no book-vs-book features", stacked(r, drop=BOOK_GAPS))
    row("market + book-vs-book, no model", stacked(r, drop=tuple(c for c in model_only if c != "market_lo")))
    row("agents: one model per market", stacked(r, agents=True, context=False))
    row("agents + rival and absence context", stacked(r, agents=True))
    # No model: the line that stands out from the other books'.
    key = ["game_id", "player_id", "market"]
    c = r.groupby(key)["line"].agg(["median", "size"])
    x = r.join(c, on=key)
    x = x[x["size"] >= 3]
    gap = x["line"] - x["median"]
    pick = x[gap.abs() >= 1].copy()
    over = (gap[gap.abs() >= 1] < 0).to_numpy()
    odds = np.where(over, pick["over_odds"], pick["under_odds"])
    won = np.where(over, pick["result"] == 1, pick["result"] == -1)
    pick["stake"] = 1.0
    pick["profit"] = np.where(pick["result"] == 0, 0.0, np.where(won, odds - 1, -1.0))
    out += ["", "Rule without a model: bet the line 1+ point away from the median of 3+ books. With clean,",
            "simultaneous lines this should lose about the margin; a large gain means the lines are not",
            "what could have been bet (a data problem), or one book is slow to move.", "",
            "| slice | bets | ROI | 95% interval |", "| --- | --- | --- | --- |"]
    for sl, g in [("all", pick)] + [(f"book={b}", gg) for b, gg in pick.groupby("book")] \
            + [(f"season={k}", gg) for k, gg in pick.groupby("season")]:
        if len(g) >= 30:
            v, lo, hi = _boot(g, "profit", "stake")
            out.append(f"| {sl} | {len(g)} | {_pct(v)} | {_pct(lo)} to {_pct(hi)} |")
    return "\n".join(out)


# ---------------------------------------------------------------- measures

def _boot(df: pd.DataFrame, num: str, den: str, seed: int = 7, reps: int = BOOTSTRAP) -> tuple[float, float, float]:
    """sum(num)/sum(den) with a 95% interval, resampling whole dates."""
    s = df.groupby("date")[[num, den]].sum()
    a, b = s[num].to_numpy(), s[den].to_numpy()
    if b.sum() == 0:
        return float("nan"), float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    boots = []
    for _ in range(reps):
        i = rng.integers(0, len(a), len(a))
        boots.append(a[i].sum() / max(b[i].sum(), 1e-9))
    return float(a.sum() / b.sum()), float(np.quantile(boots, 0.025)), float(np.quantile(boots, 0.975))


def accuracy(r: pd.DataFrame) -> dict[str, tuple[float, float, float, int]]:
    """Brier of model and market on lines that did not push, and the difference (model - market)."""
    s = r[r["result"] != 0]
    over = (s["result"] == 1).astype(float)
    b = s.assign(one=1.0, model=(s["model_over"] - over) ** 2, market=(s["market_over"] - over) ** 2)
    b["diff"] = b["model"] - b["market"]
    n = len(b)
    return {k: (*_boot(b, k, "one"), n) for k in ("model", "market", "diff")}


def bets(r: pd.DataFrame, threshold: float) -> pd.DataFrame:
    """1 unit on the better side of each line when its EV is above the threshold."""
    over = r["ev_over"] >= r["ev_under"]
    ev = np.where(over, r["ev_over"], r["ev_under"])
    b = r[ev > threshold].copy()
    side_over = over[ev > threshold].to_numpy()
    odds = np.where(side_over, b["over_odds"], b["under_odds"])
    won = np.where(side_over, b["result"] == 1, b["result"] == -1)
    push = b["result"] == 0
    b["side"] = np.where(side_over, "over", "under")
    b["stake"] = 1.0
    b["profit"] = np.where(push, 0.0, np.where(won, odds - 1, -1.0))
    b["won"] = won.astype(float)
    b["decided"] = (~push).astype(float)
    b["ev"] = ev[ev > threshold]
    return b


def roi(b: pd.DataFrame) -> dict:
    if b.empty:
        return {"n": 0}
    v, lo, hi = _boot(b, "profit", "stake")
    return {"n": len(b), "roi": v, "lo": lo, "hi": hi, "hit": float(b["won"].sum() / max(b["decided"].sum(), 1)),
            "ev": float(b["ev"].mean()), "over_share": float((b["side"] == "over").mean())}


# ---------------------------------------------------------------- storage and report

def store(conn, run_id: str, r: pd.DataFrame, start: datetime, end: datetime, now: datetime,
          name: str = "market") -> None:
    ver = "+".join(sorted({version(PRODUCTION[m]) for m in MARKETS}))[:40]
    rows = []
    for m, g in [("all", r)] + list(r.groupby("market")):
        for k, (v, lo, hi, n) in accuracy(g).items():
            rows.append((run_id, m, "lines", f"brier_{k}", v, lo, hi, n))
        for th in THRESHOLDS:
            x = roi(bets(g, th))
            if x["n"]:
                sl = f"ev>{th:.2f}"
                rows += [(run_id, m, sl, "roi", x["roi"], x["lo"], x["hi"], x["n"]),
                         (run_id, m, sl, "hit_rate", x["hit"], None, None, x["n"]),
                         (run_id, m, sl, "mean_ev", x["ev"], None, None, x["n"])]
    with conn.transaction():
        conn.execute(
            """insert into nba.backtest_runs (run_id, model_name, model_version, from_date, to_date, window_days,
                                              started_at, finished_at, status, config_json)
               values (%s, %s, %s, %s, %s, %s, %s, %s, 'ok', %s)""",
            (run_id, name, ver, start.date(), end.date(), STEP_DAYS, now, now,
             json.dumps({"families": {m: PRODUCTION[m] for m in MARKETS}, "features": F.VERSION,
                         "lines": "last stored before tip-off, per book", "thresholds": THRESHOLDS})))
        with conn.cursor() as cur:
            cur.executemany(
                """insert into nba.backtest_metrics (run_id, market, slice, metric, metric_value, ci_low, ci_high, n)
                   values (%s, %s, %s, %s, %s, %s, %s, %s)""", rows)


def _pct(x: float) -> str:
    return f"{100 * x:+.1f}%"


def render(r: pd.DataFrame, start: datetime, end: datetime, title: str = "Backtest against bookmakers' lines") -> str:
    out = [f"{title}, {start.date()} to {end.date()}: {len(r)} lines, "
           f"{r[['game_id', 'player_id', 'market']].drop_duplicates().shape[0]} player props, "
           f"{r['game_id'].nunique()} games. Production families: "
           + ", ".join(f"{m} {PRODUCTION[m]}" for m in MARKETS) + ".", "",
           "Accuracy (Brier on Over/Under, lower is better; difference model - market with 95% interval):", "",
           "| market | lines | model | market | difference |", "| --- | --- | --- | --- | --- |"]
    for m, g in [("all", r)] + list(r.groupby("market")):
        a = accuracy(g)
        d = a["diff"]
        out.append(f"| {m} | {a['model'][3]} | {a['model'][0]:.4f} | {a['market'][0]:.4f} | "
                   f"{d[0]:+.4f} ({d[1]:+.4f} to {d[2]:+.4f}) |")
    out += ["", "Betting 1 unit where the model's EV was above a threshold (ROI with 95% interval):", "",
            "| market | EV above | bets | hit rate | mean EV (model) | ROI | 95% interval |",
            "| --- | --- | --- | --- | --- | --- | --- |"]
    for m, g in [("all", r)] + list(r.groupby("market")):
        for th in THRESHOLDS:
            x = roi(bets(g, th))
            if x["n"]:
                out.append(f"| {m} | {th:.0%} | {x['n']} | {x['hit']:.1%} | {_pct(x['ev'])} | {_pct(x['roi'])} | "
                           f"{_pct(x['lo'])} to {_pct(x['hi'])} |")
    out += ["", "By book and by season (EV above 5%, all markets):", "",
            "| slice | lines | Brier diff | bets | ROI | 95% interval |", "| --- | --- | --- | --- | --- | --- |"]
    for col in ("book", "season"):
        for k, g in r.groupby(col):
            a, x = accuracy(g)["diff"], roi(bets(g, 0.05))
            tail = f"{x['n']} | {_pct(x['roi'])} | {_pct(x['lo'])} to {_pct(x['hi'])}" if x["n"] else "0 | | "
            out.append(f"| {col}={k} | {a[3]} | {a[0]:+.4f} | {tail} |")
    out += ["", "Average bookmaker margin: " + f"{r['margin'].mean():.1%}."]
    return "\n".join(out)
