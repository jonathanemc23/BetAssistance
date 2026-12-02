"""Walk-forward backtests (stage 3).

Time moves forward in windows of STEP_DAYS. For each window, every model is
trained on the games final before the window starts and predicts the games
inside it; then the window moves on and the models are trained again. A
prediction never sees its own game or a later one: the features are cut at
tip-off (stage 2) and the training rows at the window's start.

Scored: played rows (books void a prop when the player doesn't play) with
5+ earlier games, so the baseline has averages to use. For each market:

- the mean: MAE and RMSE;
- the whole distribution: CRPS (lower is better), and how often the
  outcome falls inside the 10%-90% range (should be about 80%);
- Over/Under at a line: there are no historical betting lines here, so the
  line is the player's last-10 average rounded down plus 0.5 (a line near
  where a book would put it). Brier score, log loss, and calibration (ECE:
  how far predicted probabilities are from observed frequencies);
- Push: at the integer line nearest the last-10 average, the predicted
  probability of landing exactly on it against how often it happened.

Differences between models come with 95% intervals from a bootstrap that
resamples whole dates (games on one night are not independent).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from . import dists
from . import features as F
from .feature_report import played
from .models import COUNTS, FAMILIES, MARKETS, Forecast, PropModel, code_hash, params_json, version

STEP_DAYS = 30
MIN_GAMES = 5
BOOTSTRAP = 400
ECE_BINS = 10


def dataset(x: pd.DataFrame, lab: pd.DataFrame) -> pd.DataFrame:
    """Played rows with features and outcomes (y_<stat>)."""
    return played(x, lab).sort_values("tipoff_at", kind="stable").reset_index(drop=True)


def windows(start: datetime, end: datetime, step_days: int = STEP_DAYS):
    t = start
    while t < end:
        yield t, min(t + timedelta(days=step_days), end)
        t += timedelta(days=step_days)


def score(test: pd.DataFrame, f: Forecast, family: str) -> pd.DataFrame:
    """One row per (player game, market) with the forecast and the outcome."""
    out = []
    base = pd.DataFrame({
        "game_id": test["game_id"].to_numpy(), "player_id": test["player_id"].to_numpy(),
        "date": test["tipoff_at"].dt.tz_convert("America/New_York").dt.date.to_numpy(),
        "season": test["season"].to_numpy(), "starter": (test["starter_l10"] >= 0.5).to_numpy(),
        "model": family})
    for m in MARKETS:
        y = test[f"y_{m}"].to_numpy()
        l10 = test[f"{m}_l10"].to_numpy()
        half = np.floor(l10) + 0.5
        r = base.copy()
        r["market"] = m
        r["y"] = y
        r["mean"] = f.mean(m)
        r["p10"], r["p90"] = f.quantile(m, 0.1), f.quantile(m, 0.9)
        r["line"] = half
        r["over"] = (y > half).astype(float)
        if m == "minutes":
            r["crps"] = dists.crps_grid(f.minutes_q, y)
            r["p_over"] = dists.grid_over_under(f.minutes_q, half)[0]
            r["line_int"] = np.nan
            r["p_push"] = np.nan
            r["push"] = np.nan
        else:
            pmf = f.pmf[m]
            r["crps"] = dists.crps_pmf(pmf, y)
            r["p_over"] = dists.over_under_push(pmf, half)[0]
            li = np.maximum(np.round(l10), 1)
            r["line_int"] = li
            r["p_push"] = dists.over_under_push(pmf, li)[2]
            r["push"] = (y == li).astype(float)
        out.append(r)
    return pd.concat(out, ignore_index=True)


ALL_FAMILIES = ("baseline", "ridge", "glm", "gbm", "blend")


def walk_forward(d: pd.DataFrame, start: datetime, end: datetime, families=ALL_FAMILIES,
                 step_days: int = STEP_DAYS, log=None) -> tuple[pd.DataFrame, dict[str, PropModel], datetime]:
    results, models, last_cut = [], {}, start
    for t0, t1 in windows(start, end, step_days):
        test = d[(d["tipoff_at"] >= t0) & (d["tipoff_at"] < t1) & (d["games_played"] >= MIN_GAMES)]
        if test.empty:
            continue
        train = d[d["available_at"] < t0]
        assert (train["available_at"] < test["tipoff_at"].min()).all()
        for fam in families:
            mdl = FAMILIES[fam]().fit(train)
            results.append(score(test, mdl.predict(test), fam))
            models[fam] = mdl
        last_cut = t0
        if log:
            log.info("window %s..%s: trained on %d rows, scored %d", t0.date(), t1.date(), len(train), len(test))
    return pd.concat(results, ignore_index=True), models, last_cut


# ---------------------------------------------------------------- metrics

def _ece(p: np.ndarray, y: np.ndarray, bins: int = ECE_BINS) -> float:
    b = np.minimum((p * bins).astype(int), bins - 1)
    tot = 0.0
    for i in range(bins):
        m = b == i
        if m.any():
            tot += m.sum() * abs(p[m].mean() - y[m].mean())
    return tot / len(p)


def metrics(r: pd.DataFrame) -> dict[str, float]:
    y, mu = r["y"].to_numpy(), r["mean"].to_numpy()
    p = np.clip(r["p_over"].to_numpy(), 1e-4, 1 - 1e-4)
    o = r["over"].to_numpy()
    out = {
        "n": len(r),
        "mae": float(np.mean(np.abs(y - mu))),
        "rmse": float(np.sqrt(np.mean((y - mu) ** 2))),
        "bias": float(np.mean(mu - y)),
        "crps": float(r["crps"].mean()),
        "coverage_80": float(np.mean((y >= r["p10"]) & (y <= r["p90"]))),
        "brier": float(np.mean((p - o) ** 2)),
        "log_loss": float(-np.mean(o * np.log(p) + (1 - o) * np.log(1 - p))),
        "ece": _ece(p, o),
        "over_rate": float(o.mean()),
        # Predicted minus observed where the forecast was confident (P(Over) above 60% / below 40%).
        "gap_above_60": float((p[p > 0.6] - o[p > 0.6]).mean()) if (p > 0.6).any() else np.nan,
        "gap_below_40": float((p[p < 0.4] - o[p < 0.4]).mean()) if (p < 0.4).any() else np.nan,
    }
    if r["p_push"].notna().any():
        out["push_predicted"] = float(r["p_push"].mean())
        out["push_observed"] = float(r["push"].mean())
    return out


def table(res: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    rows = []
    for key, g in res.groupby(by):
        key = key if isinstance(key, tuple) else (key,)
        rows.append({**dict(zip(by, key)), **metrics(g)})
    return pd.DataFrame(rows)


def per_row_loss(r: pd.DataFrame) -> pd.DataFrame:
    p = np.clip(r["p_over"].to_numpy(), 1e-4, 1 - 1e-4)
    return pd.DataFrame({"date": r["date"].to_numpy(), "mae": np.abs(r["y"] - r["mean"]).to_numpy(),
                         "crps": r["crps"].to_numpy(), "brier": (p - r["over"].to_numpy()) ** 2})


def compare(res: pd.DataFrame, market: str, a: str = "gbm", b: str = "baseline", seed: int = 3,
            reps: int = BOOTSTRAP) -> dict[str, tuple[float, float, float]]:
    """Mean difference a - b of each loss with a 95% interval (bootstrap by date).
    Negative means a is better."""
    ra = res[(res.market == market) & (res.model == a)].sort_values(["game_id", "player_id"])
    rb = res[(res.market == market) & (res.model == b)].sort_values(["game_id", "player_id"])
    la, lb = per_row_loss(ra).reset_index(drop=True), per_row_loss(rb).reset_index(drop=True)
    diff = la[["mae", "crps", "brier"]] - lb[["mae", "crps", "brier"]]
    diff["date"] = la["date"]
    sums = diff.groupby("date").agg(["sum", "count"])
    dates = sums.index.to_numpy()
    rng = np.random.default_rng(seed)
    out = {}
    for c in ("mae", "crps", "brier"):
        s, n = sums[(c, "sum")].to_numpy(), sums[(c, "count")].to_numpy()
        boots = []
        for _ in range(reps):
            i = rng.integers(0, len(dates), len(dates))
            boots.append(s[i].sum() / n[i].sum())
        out[c] = (float(s.sum() / n.sum()), float(np.quantile(boots, 0.025)), float(np.quantile(boots, 0.975)))
    return out


def winners(res: pd.DataFrame) -> dict[str, str]:
    """The family with the lowest CRPS (the whole distribution) per market."""
    out = {}
    for market, g in res.groupby("market"):
        out[market] = g.groupby("model")["crps"].mean().idxmin()
    return out


def reliability(res: pd.DataFrame, market: str, model: str, bins: int = ECE_BINS) -> pd.DataFrame:
    r = res[(res.market == market) & (res.model == model)]
    b = np.minimum((r["p_over"] * bins).astype(int), bins - 1)
    return r.groupby(b).agg(predicted=("p_over", "mean"), observed=("over", "mean"), n=("over", "size")) \
        .reset_index(drop=True)


# ---------------------------------------------------------------- storage

def store(conn, run_id: str, res: pd.DataFrame, models: dict[str, PropModel], start: datetime, end: datetime,
          trained_to: datetime, now: datetime) -> None:
    """Model rows (candidates), one backtest run per model, its metrics."""
    h = code_hash()
    with conn.transaction():
        for fam, mdl in models.items():
            ver = version(fam)
            for market in MARKETS:
                conn.execute(
                    """insert into nba.models (name, version, family, params_json, code_hash, trained_to, trained_at,
                                               status, notes)
                       values (%s, %s, %s, %s, %s, %s, %s, 'candidate', 'walk-forward backtest')
                       on conflict (name, version) do nothing""",
                    (market, ver, fam, params_json(mdl), h, trained_to, now))
            rid = f"{run_id}-{fam}"
            conn.execute(
                """insert into nba.backtest_runs (run_id, model_name, model_version, from_date, to_date, window_days,
                                                  started_at, finished_at, status, config_json)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, 'ok', %s)""",
                (rid, fam, ver, start.date(), end.date(), STEP_DAYS, now, now,
                 json.dumps({"min_games": MIN_GAMES, "features": F.VERSION, "lines": "floor(last-10 average) + 0.5"})))
            mine = res[res.model == fam]
            rows = []
            for market in MARKETS:
                rm = mine[mine.market == market]
                slices = [("all", rm)] + [(f"season={s}", g) for s, g in rm.groupby("season")] \
                    + [(f"starter={k}", g) for k, g in rm.groupby("starter")]
                for name, g in slices:
                    for metric, v in metrics(g).items():
                        if metric != "n":
                            rows.append((rid, market, name, metric, v, None, None, len(g)))
                # Calibration of P(Over): predicted against observed, by bin of the prediction.
                b = np.minimum((rm["p_over"] * ECE_BINS).astype(int), ECE_BINS - 1)
                for i, g in rm.groupby(b):
                    rows.append((rid, market, f"p_over_bin={i}", "predicted", float(g["p_over"].mean()), None, None, len(g)))
                    rows.append((rid, market, f"p_over_bin={i}", "observed", float(g["over"].mean()), None, None, len(g)))
                if fam != "baseline" and "baseline" in models:
                    for metric, (v, lo, hi) in compare(res, market, fam, "baseline").items():
                        rows.append((rid, market, "vs_baseline", f"{metric}_diff", v, lo, hi, len(rm)))
            with conn.cursor() as cur:
                cur.executemany(
                    """insert into nba.backtest_metrics (run_id, market, slice, metric, metric_value, ci_low, ci_high, n)
                       values (%s, %s, %s, %s, %s, %s, %s, %s)""", rows)


# ---------------------------------------------------------------- report

def _season(s: int) -> str:
    return f"{s - 1}-{s % 100:02d}"


def render(res: pd.DataFrame, models: dict[str, PropModel], start: datetime, end: datetime) -> str:
    fams = list(models)
    win = winners(res)
    out = [f"Walk-forward backtest, {start.date()} to {end.date()}, retrained every {STEP_DAYS} days. "
           f"Played rows with {MIN_GAMES}+ earlier games; Over/Under at floor(last-10 average) + 0.5.", "",
           "Best family per market (lowest CRPS): " + ", ".join(f"{m} {win[m]}" for m in MARKETS if m in win), ""]
    for market in MARKETS:
        rm = res[res.market == market]
        out += [f"### {market.capitalize()}", "",
                "Model | Rows | MAE | CRPS | 10-90% coverage | Brier | Log loss | ECE | Gap above 60% | Gap below 40%",
                "--- | --- | --- | --- | --- | --- | --- | --- | --- | ---"]
        for fam in fams:
            m = metrics(rm[rm.model == fam])
            out.append(f"{fam} | {m['n']:,} | {m['mae']:.3f} | {m['crps']:.3f} | {m['coverage_80']:.1%} | "
                       f"{m['brier']:.4f} | {m['log_loss']:.4f} | {m['ece']:.4f} | {m['gap_above_60']:+.3f} | "
                       f"{m['gap_below_40']:+.3f}")
        if "baseline" in fams:
            out += ["", "Minus baseline (negative = better), 95% interval by date:"]
            for fam in fams:
                if fam == "baseline":
                    continue
                c = compare(res, market, fam, "baseline")
                out.append(f"- {fam}: " + "; ".join(f"{k} {v:+.4f} [{lo:+.4f}, {hi:+.4f}]" for k, (v, lo, hi) in c.items()))
        best = win[market]
        others = [f for f in fams if f != best]
        if others:
            second = min(others, key=lambda f: rm[rm.model == f]["crps"].mean())
            v, lo, hi = compare(res, market, best, second)["crps"]
            out.append(f"Best {best} minus next {second}, CRPS {v:+.4f} [{lo:+.4f}, {hi:+.4f}]")
        if market != "minutes":
            out.append("Push at the nearest integer line: " + "; ".join(
                f"{fam} predicted {metrics(rm[rm.model == fam])['push_predicted']:.1%}" for fam in fams)
                + f", observed {metrics(rm[rm.model == fams[0]])['push_observed']:.1%}")
        out += ["", "By season (CRPS): " + "; ".join(
            f"{_season(s)} " + ", ".join(f"{fam} {g[g.model == fam]['crps'].mean():.3f}" for fam in fams)
            for s, g in rm.groupby("season")),
            "By role (CRPS): " + "; ".join(
            f"{'starters' if k else 'bench'} " + ", ".join(f"{fam} {g[g.model == fam]['crps'].mean():.3f}" for fam in fams)
            for k, g in rm.groupby("starter")), ""]
        out += [f"Calibration of P(Over), {best}: " + ", ".join(
            f"{r.predicted:.0%}->{r.observed:.0%} (n={int(r.n):,})" for _, r in reliability(res, market, best).iterrows()), ""]
    if "gbm" in models:
        out += ["Most used features (share of gain), last gbm:"]
        for market in MARKETS:
            out.append(f"- {market}: " + ", ".join(f"{n} {g:.0%}" for n, g in models['gbm'].importance(market, 6)))
    out += ["", "These are measures of prediction quality only. There are no betting odds here, so nothing "
                "in this report says whether any bet is profitable."]
    return "\n".join(out)


def utc(d) -> datetime:
    return datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc)   # noon UTC: before any NBA tip-off
