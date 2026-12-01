"""Probabilistic models for one player's minutes, points, rebounds and
assists in one game, if he plays (stage 3).

Three layers:

1. Means. Minutes, and points, rebounds and assists per minute. The
   baseline uses the player's own averages (exponentially weighted minutes,
   per-minute rates over his last 20 games); the gbm model learns them from
   all the stage 2 features with LightGBM.
2. Spread, the same for both. Minutes: the model's errors in the
   calibration period, by range of predicted minutes, added to the
   prediction (a grid of quantiles). Counts: a negative binomial around
   rate x minutes, with its size fitted per stat, mixed over the minutes
   grid, so a player whose minutes are uncertain gets a wider points
   distribution.
3. Calibration. On the same unseen games, the forecast's cumulative
   probabilities are mapped to observed frequencies (isotonic), which
   fixes the shape and level of each distribution, so P(Over) is
   calibrated at any line.

The spread and calibration are fitted on games the means never saw: the
means are trained on the first CALIBRATION_SPLIT of the training period,
the rest calibrates them, and then the means are trained again on all of
it. (Not training again leaves the calibration measuring exactly the
model it corrects, but on the full backtest it cost accuracy and still
left P(Over) about 5 points too high above 60%; reports/stage-4.md.)

Mean models (families): `baseline` (the player's averages), `ridge` (linear,
every feature), `glm` (Ridge for minutes, Poisson regression with a log
link for the per-minute rates), `gbm` (LightGBM) and `blend` (the average
of glm and gbm). The backtest picks the best family per market.

Everything is conditional on playing; whether he plays comes from the
availability reports (availability.py), and books usually void a prop when
the player doesn't play.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import dists
from . import features as F

COUNTS = ("points", "rebounds", "assists")
MARKETS = ("minutes",) + COUNTS
CALIBRATION_SPLIT = 0.8
MIN_RATE_MINUTES = 3.0        # rows below this teach per-minute rates nothing
MINUTE_BINS = (0, 8, 14, 19, 23, 27, 30, 33, 36, 99)
MIN_BIN_ROWS = 300


def code_hash() -> str:
    h = hashlib.sha256()
    for f in ("features.py", "dists.py", "models.py"):
        h.update((Path(__file__).parent / f).read_bytes())
    return h.hexdigest()


@dataclass
class Forecast:
    """Distributions for each row, if the player plays."""
    minutes_q: np.ndarray                       # rows x N_Q
    pmf: dict[str, np.ndarray] = field(default_factory=dict)   # stat -> rows x (K+1)
    rate: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def minutes_mean(self) -> np.ndarray:
        return self.minutes_q.mean(axis=1)

    def mean(self, market: str) -> np.ndarray:
        return self.minutes_mean if market == "minutes" else dists.pmf_mean(self.pmf[market])

    def quantile(self, market: str, q: float) -> np.ndarray:
        if market == "minutes":
            return np.quantile(self.minutes_q, q, axis=1)
        return dists.pmf_quantile(self.pmf[market], q)


class MinutesSpread:
    """Errors of predicted minutes, by range of the prediction."""

    def fit(self, pred: np.ndarray, actual: np.ndarray) -> "MinutesSpread":
        err = actual - pred
        b = np.digitize(pred, MINUTE_BINS[1:-1])
        overall = np.quantile(err, dists.LEVELS)
        self.q = np.array([np.quantile(err[b == i], dists.LEVELS) if (b == i).sum() >= MIN_BIN_ROWS else overall
                           for i in range(len(MINUTE_BINS) - 1)])
        return self

    def grid(self, pred: np.ndarray) -> np.ndarray:
        b = np.digitize(pred, MINUTE_BINS[1:-1])
        g = np.clip(pred[:, None] + self.q[b], 0, dists.MAX_MINUTES)
        return np.sort(g, axis=1)


def _cap(grid: np.ndarray, cap: np.ndarray) -> np.ndarray:
    cap = np.asarray(cap, dtype=float)
    return np.where(np.isnan(cap)[:, None], grid, np.minimum(grid, np.nan_to_num(cap, nan=np.inf)[:, None]))


def _fit_stack(y, pred, l10) -> tuple[float, float, float]:
    """y ~ a + b * pred + c * last-10 average, least squares. Pulls a
    model's mean back toward the player's recent average as much as unseen
    games say it should (a model tends to overstate how far a player will
    move from it)."""
    pred = np.asarray(pred, dtype=float)
    l10 = np.asarray(l10, dtype=float)
    l10 = np.where(np.isnan(l10), pred, l10)
    X = np.column_stack([np.ones_like(pred), pred, l10])
    coef, *_ = np.linalg.lstsq(X, np.asarray(y, dtype=float), rcond=None)
    return tuple(float(c) for c in coef)


class PropModel:
    """Means (subclass) plus the shared spread."""
    family = "base"

    def __init__(self):
        self.spread = MinutesSpread()
        self.size: dict[str, float] = {}

    # -- means, by the subclass
    def fit_means(self, d: pd.DataFrame) -> None:
        raise NotImplementedError

    def minutes(self, x: pd.DataFrame) -> np.ndarray:
        raise NotImplementedError

    def rate(self, x: pd.DataFrame, stat: str) -> np.ndarray:
        raise NotImplementedError

    def params(self) -> dict:
        return {}

    # -- the whole model
    def fit(self, d: pd.DataFrame) -> "PropModel":
        """d: played rows with features and outcomes y_<stat>, in time order."""
        d = d.sort_values("tipoff_at", kind="stable")
        cut = int(len(d) * CALIBRATION_SPLIT)
        early, late = d.iloc[:cut], d.iloc[cut:]
        self.fit_means(early)
        # Everything below is fitted on games the means never saw.
        self.stack = {}
        raw_m = self.minutes(late)
        self.stack["minutes"] = _fit_stack(late["y_minutes"], raw_m, late["minutes_l10"])
        m = self._stacked("minutes", raw_m, late)
        self.spread.fit(m, late["y_minutes"].to_numpy())
        for s in COUNTS:
            self.stack[s] = _fit_stack(late[f"y_{s}"], self.rate(late, s) * m, late[f"{s}_l10"])
        ok = late["y_minutes"].to_numpy() > 0
        means = self._means(late)
        for s in COUNTS:
            mu = (means[s] / np.maximum(means["minutes"], 1e-6))[ok] * late["y_minutes"].to_numpy()[ok]
            self.size[s] = dists.fit_nb_size(late[f"y_{s}"].to_numpy()[ok], mu)
        raw = self._forecast(late)
        self.cal_minutes = dists.GridCalibration().fit(raw.minutes_q, late["y_minutes"].to_numpy())
        self.cal = {s: dists.CdfCalibration().fit(np.cumsum(raw.pmf[s], axis=1), late[f"y_{s}"].to_numpy(),
                                                  late[f"{s}_l10"].to_numpy())
                    for s in COUNTS}
        self.fit_means(d)
        return self

    def _stacked(self, market: str, pred: np.ndarray, x: pd.DataFrame) -> np.ndarray:
        a, b, c = self.stack[market]
        l10 = x[f"{market}_l10"].to_numpy()
        l10 = np.where(np.isnan(l10), pred, l10)
        hi = dists.MAX_MINUTES if market == "minutes" else np.inf
        return np.clip(a + b * pred + c * l10, 0, hi)

    def _means(self, x: pd.DataFrame) -> dict[str, np.ndarray]:
        """Mean minutes and mean counts, after the stacking step."""
        m = self._stacked("minutes", self.minutes(x), x)
        out = {"minutes": m}
        for s in COUNTS:
            out[s] = self._stacked(s, self.rate(x, s) * m, x)
        return out

    def _forecast(self, x: pd.DataFrame, minutes_cap: np.ndarray | None = None) -> Forecast:
        means = self._means(x)
        g = self.spread.grid(means["minutes"])
        f = Forecast(g)
        mix = g if minutes_cap is None else _cap(g, minutes_cap)
        for s in COUNTS:
            # The count's mean spread over the minutes grid: rate = mean / mean minutes.
            f.rate[s] = means[s] / np.maximum(means["minutes"], 1e-6)
            f.pmf[s] = dists.mixed_pmf(f.rate[s], mix, self.size[s], dists.K_MAX[s])
        return f

    def predict(self, x: pd.DataFrame, minutes_cap: np.ndarray | None = None) -> Forecast:
        """minutes_cap: most minutes expected, per row (NaN = none), from a
        restricted player's availability report; it caps the minutes and,
        through them, the counts."""
        f = self._forecast(x, minutes_cap)
        f.minutes_q = self.cal_minutes.grid(f.minutes_q)
        if minutes_cap is not None:
            f.minutes_q = _cap(f.minutes_q, minutes_cap)
        for s in COUNTS:
            f.pmf[s] = self.cal[s].pmf(f.pmf[s], x[f"{s}_l10"].to_numpy())
        return f

    def describe_means(self) -> dict:
        return {"family": self.family, **self.params()}

    def describe(self) -> dict:
        return {"family": self.family, "nb_size": self.size, "stack": self.stack, "minute_bins": MINUTE_BINS,
                **self.params()}


class Baseline(PropModel):
    """The player's own recent averages."""
    family = "baseline"

    def fit_means(self, d: pd.DataFrame) -> None:
        m = d["y_minutes"].to_numpy()
        self.global_minutes = float(m.mean())
        self.global_rate = {s: float(d[f"y_{s}"].sum() / m.sum()) for s in COUNTS}

    def minutes(self, x: pd.DataFrame) -> np.ndarray:
        return x["minutes_ewm"].fillna(x["minutes_season_blend"]).fillna(self.global_minutes).to_numpy()

    def rate(self, x: pd.DataFrame, stat: str) -> np.ndarray:
        season = x[f"{stat}_season_blend"] / x["minutes_season_blend"]
        r = x[f"{stat}_per_min_l20"].fillna(season.where(np.isfinite(season)))
        return r.fillna(self.global_rate[stat]).clip(lower=0).to_numpy()

    def params(self) -> dict:
        return {"minutes": "minutes_ewm", "rates": "per_min_l20"}


GBM_PARAMS = dict(n_estimators=400, learning_rate=0.04, num_leaves=31, min_child_samples=80,
                  subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0,
                  random_state=7, n_jobs=4, verbose=-1)


class Gbm(PropModel):
    """LightGBM on every stage 2 feature."""
    family = "gbm"

    def fit_means(self, d: pd.DataFrame) -> None:
        import lightgbm as lgb
        X = d[F.FEATURE_NAMES]
        self.m_model = lgb.LGBMRegressor(**GBM_PARAMS).fit(X, d["y_minutes"])
        ok = d["y_minutes"] >= MIN_RATE_MINUTES
        self.r_model = {}
        for s in COUNTS:
            y = d.loc[ok, f"y_{s}"] / d.loc[ok, "y_minutes"]
            self.r_model[s] = lgb.LGBMRegressor(**GBM_PARAMS).fit(X[ok], y, sample_weight=d.loc[ok, "y_minutes"])

    def minutes(self, x: pd.DataFrame) -> np.ndarray:
        return np.clip(self.m_model.predict(x[F.FEATURE_NAMES]), 0, dists.MAX_MINUTES)

    def rate(self, x: pd.DataFrame, stat: str) -> np.ndarray:
        return np.clip(self.r_model[stat].predict(x[F.FEATURE_NAMES]), 0, None)

    def params(self) -> dict:
        return {"lightgbm": GBM_PARAMS, "min_rate_minutes": MIN_RATE_MINUTES}

    def importance(self, market: str, top: int = 10) -> list[tuple[str, float]]:
        m = self.m_model if market == "minutes" else self.r_model[market]
        gain = m.booster_.feature_importance("gain")
        order = np.argsort(gain)[::-1][:top]
        return [(F.FEATURE_NAMES[i], float(gain[i] / gain.sum())) for i in order]


def _linear_inputs():
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return [SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True), StandardScaler()]


class Ridge(PropModel):
    """Linear regression with an L2 penalty on every feature (missing
    values: the median plus a flag)."""
    family = "ridge"
    alpha = 10.0

    def _fit(self, X, y, w=None):
        from sklearn.linear_model import Ridge as R
        from sklearn.pipeline import make_pipeline
        m = make_pipeline(*_linear_inputs(), R(alpha=self.alpha))
        return m.fit(X, y, ridge__sample_weight=w) if w is not None else m.fit(X, y)

    def fit_means(self, d: pd.DataFrame) -> None:
        X = d[F.FEATURE_NAMES]
        self.m_model = self._fit(X, d["y_minutes"])
        ok = d["y_minutes"] >= MIN_RATE_MINUTES
        self.r_model = {s: self._fit_rate(X[ok], d.loc[ok, f"y_{s}"], d.loc[ok, "y_minutes"]) for s in COUNTS}

    def _fit_rate(self, X, y, minutes):
        return self._fit(X, y / minutes, minutes)

    def minutes(self, x: pd.DataFrame) -> np.ndarray:
        return np.clip(self.m_model.predict(x[F.FEATURE_NAMES]), 0, dists.MAX_MINUTES)

    def rate(self, x: pd.DataFrame, stat: str) -> np.ndarray:
        return np.clip(self.r_model[stat].predict(x[F.FEATURE_NAMES]), 0, None)

    def params(self) -> dict:
        return {"alpha": self.alpha}


class Glm(Ridge):
    """Ridge for minutes; Poisson regression (log link) for points,
    rebounds and assists per minute, weighted by minutes, which is a
    Poisson count model with minutes as exposure."""
    family = "glm"
    poisson_alpha = 1e-3

    def _fit_rate(self, X, y, minutes):
        from sklearn.linear_model import PoissonRegressor
        from sklearn.pipeline import make_pipeline
        m = make_pipeline(*_linear_inputs(), PoissonRegressor(alpha=self.poisson_alpha, max_iter=500))
        return m.fit(X, y / minutes, poissonregressor__sample_weight=minutes)

    def params(self) -> dict:
        return {"minutes": "ridge", "ridge_alpha": self.alpha, "rates": "poisson", "poisson_alpha": self.poisson_alpha}


class Blend(PropModel):
    """The average of glm (principal) and gbm (complement)."""
    family = "blend"

    def fit_means(self, d: pd.DataFrame) -> None:
        self.parts = [Glm(), Gbm()]
        for p in self.parts:
            p.fit_means(d)

    def minutes(self, x: pd.DataFrame) -> np.ndarray:
        return np.mean([p.minutes(x) for p in self.parts], axis=0)

    def rate(self, x: pd.DataFrame, stat: str) -> np.ndarray:
        return np.mean([p.rate(x, stat) for p in self.parts], axis=0)

    def params(self) -> dict:
        return {"parts": [p.describe_means() for p in self.parts]}


FAMILIES = {"baseline": Baseline, "ridge": Ridge, "glm": Glm, "gbm": Gbm, "blend": Blend}


def version(family: str) -> str:
    return f"{family}-{F.VERSION}-{code_hash()[:8]}"


def params_json(model: PropModel) -> str:
    return json.dumps(model.describe(), default=str, sort_keys=True)
