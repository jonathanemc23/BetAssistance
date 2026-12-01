"""Distributions for one player in one game, and what a line means for them.

Minutes (if he plays) are kept as a grid of quantiles: N_Q values at the
levels (i + 0.5) / N_Q. A count stat (points, rebounds, assists) is a
negative binomial given the minutes, mixed over that grid, which gives its
probabilities P(X = k) for k = 0..K_MAX.

Over/Under/Push for a line L: Over is X > L, Under is X < L, and Push is
X = L, which only an integer line can give.
"""
from __future__ import annotations

import numpy as np
from scipy import optimize, special, stats

N_Q = 40
LEVELS = (np.arange(N_Q) + 0.5) / N_Q
K_MAX = {"points": 90, "rebounds": 35, "assists": 30}
MAX_MINUTES = 58.0


def nb_pmf(mu: np.ndarray, r: float, k_max: int) -> np.ndarray:
    """P(X = k), k = 0..k_max, for negative binomials with means mu and
    size r (variance mu + mu²/r). mu has any shape; a last axis is added."""
    mu = np.maximum(np.asarray(mu, dtype=float), 1e-9)
    k = np.arange(k_max + 1)
    p = r / (r + mu[..., None])
    return stats.nbinom.pmf(k, r, p)


def mixed_pmf(rate: np.ndarray, minutes_q: np.ndarray, r: float, k_max: int, chunk: int = 4000) -> np.ndarray:
    """A count stat mixed over the minutes grid: rows x (k_max + 1).
    rate: per-minute mean (rows); minutes_q: rows x N_Q."""
    out = np.empty((len(rate), k_max + 1))
    for i in range(0, len(rate), chunk):
        mu = rate[i:i + chunk, None] * minutes_q[i:i + chunk]
        out[i:i + chunk] = nb_pmf(mu, r, k_max).mean(axis=1)
    out[:, -1] += np.clip(1 - out.sum(axis=1), 0, None)   # the tail beyond k_max
    return out


def fit_nb_size(y: np.ndarray, mu: np.ndarray) -> float:
    """The size r that maximises the likelihood of counts y with means mu."""
    y = np.asarray(y, dtype=float)
    mu = np.maximum(np.asarray(mu, dtype=float), 1e-6)

    def nll(log_r):
        r = np.exp(log_r)
        return -np.sum(special.gammaln(y + r) - special.gammaln(r) - special.gammaln(y + 1)
                       + r * np.log(r / (r + mu)) + y * np.log(mu / (r + mu)))
    res = optimize.minimize_scalar(nll, bounds=(np.log(0.3), np.log(1e4)), method="bounded")
    return float(np.exp(res.x))


def pmf_mean(pmf: np.ndarray) -> np.ndarray:
    return pmf @ np.arange(pmf.shape[1])


def pmf_quantile(pmf: np.ndarray, q: float) -> np.ndarray:
    """The smallest k with P(X <= k) >= q."""
    return (np.cumsum(pmf, axis=1) < q - 1e-12).sum(axis=1).astype(float)


def over_under_push(pmf: np.ndarray, line: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """P(over), P(under), P(push) for each row's line."""
    line = np.asarray(line, dtype=float)
    k = np.arange(pmf.shape[1])
    over = (pmf * (k[None, :] > line[:, None])).sum(axis=1)
    push = (pmf * (k[None, :] == line[:, None])).sum(axis=1)
    return over, 1 - over - push, push


def grid_over_under(minutes_q: np.ndarray, line: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """P(over), P(under) for minutes (continuous: no push)."""
    over = (minutes_q > np.asarray(line, dtype=float)[:, None]).mean(axis=1)
    return over, 1 - over


def crps_pmf(pmf: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Ranked probability score of a count forecast (CRPS for integers)."""
    cdf = np.cumsum(pmf, axis=1)
    k = np.arange(pmf.shape[1])
    step = (k[None, :] >= np.asarray(y)[:, None]).astype(float)
    return ((cdf - step) ** 2).sum(axis=1)


def crps_grid(minutes_q: np.ndarray, y: np.ndarray) -> np.ndarray:
    """CRPS of a quantile grid: twice the mean pinball loss over the levels."""
    d = np.asarray(y)[:, None] - minutes_q
    return 2 * np.mean(np.maximum(LEVELS * d, (LEVELS - 1) * d), axis=1)



class CdfCalibration:
    """Recalibrates a forecast's cumulative probabilities: fitted where the
    outcomes are known, it maps each predicted P(X <= k) to how often
    X <= k actually happened (isotonic, so order is kept). It corrects the
    shape and level of the distribution, so P(Over) is calibrated at any
    line, not only at one."""

    def fit(self, cdf: np.ndarray, y: np.ndarray, max_rows: int = 8000, seed: int = 0) -> "CdfCalibration":
        from sklearn.isotonic import IsotonicRegression
        if len(y) > max_rows:
            i = np.random.default_rng(seed).choice(len(y), max_rows, replace=False)
            cdf, y = cdf[i], np.asarray(y)[i]
        k = np.arange(cdf.shape[1])
        hit = (np.asarray(y)[:, None] <= k[None, :]).astype(float)
        keep = (cdf > 1e-4) & (cdf < 1 - 1e-4)
        self.iso = IsotonicRegression(y_min=0, y_max=1, out_of_bounds="clip").fit(cdf[keep], hit[keep])
        return self

    def pmf(self, pmf: np.ndarray) -> np.ndarray:
        cdf = np.cumsum(pmf, axis=1)
        g = self.iso.predict(cdf.ravel()).reshape(cdf.shape)
        g = np.maximum.accumulate(g, axis=1)
        g[:, -1] = 1.0
        return np.diff(g, axis=1, prepend=0.0)


class GridCalibration:
    """The same for a quantile grid (minutes): the level whose quantile the
    outcomes actually fall below, then the grid read at corrected levels."""

    def fit(self, grid: np.ndarray, y: np.ndarray) -> "GridCalibration":
        from sklearn.isotonic import IsotonicRegression
        hit = (np.asarray(y)[:, None] <= grid).astype(float)
        lv = np.broadcast_to(LEVELS, grid.shape)
        iso = IsotonicRegression(y_min=0, y_max=1, out_of_bounds="clip").fit(lv.ravel(), hit.ravel())
        observed = np.maximum.accumulate(iso.predict(LEVELS))
        # For each wanted level, the original level that reaches it.
        self.source = np.interp(LEVELS, observed + np.arange(N_Q) * 1e-9, LEVELS)
        return self

    def grid(self, grid: np.ndarray) -> np.ndarray:
        pos = np.clip(self.source * N_Q - 0.5, 0, N_Q - 1)
        lo = np.floor(pos).astype(int)
        hi = np.minimum(lo + 1, N_Q - 1)
        w = pos - lo
        return grid[:, lo] * (1 - w) + grid[:, hi] * w
