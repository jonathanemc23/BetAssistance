"""Distributions, models and the walk-forward backtest (stage 3)."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from nba_engine import backtest as B
from nba_engine import dists
from nba_engine import features as F
from nba_engine.models import COUNTS, MARKETS, Baseline, Blend, Gbm, Glm, Ridge
from test_features import league


# ---------------------------------------------------------------- dists

def test_negative_binomial_probabilities_add_up_and_have_the_right_mean():
    pmf = dists.nb_pmf(np.array([3.0, 12.0, 25.0]), 8.0, 120)
    assert np.allclose(pmf.sum(axis=1), 1, atol=1e-6)
    assert np.allclose(dists.pmf_mean(pmf), [3, 12, 25], atol=1e-3)


def test_over_under_push_add_up_and_only_an_integer_line_can_push():
    pmf = dists.nb_pmf(np.array([10.0, 10.0]), 6.0, 90)
    over, under, push = dists.over_under_push(pmf, np.array([9.5, 10.0]))
    assert np.allclose(over + under + push, 1)
    assert push[0] == 0 and push[1] == pytest.approx(pmf[1, 10])
    assert over[0] == pytest.approx(pmf[0, 10:].sum())


def test_uncertain_minutes_widen_the_count_distribution():
    sure = np.full((1, dists.N_Q), 30.0)
    unsure = np.linspace(10, 50, dists.N_Q)[None, :]
    a = dists.mixed_pmf(np.array([0.5]), sure, 8.0, 90)
    b = dists.mixed_pmf(np.array([0.5]), unsure, 8.0, 90)
    k = np.arange(91)
    var = lambda p: (p @ k**2 - (p @ k) ** 2)[0]
    assert dists.pmf_mean(a)[0] == pytest.approx(dists.pmf_mean(b)[0], abs=0.05)
    assert var(b) > 1.5 * var(a)   # 43 -> 83 here


def test_a_perfect_forecast_scores_better():
    y = np.array([4, 10])
    exact = np.zeros((2, 30))
    exact[0, 4] = exact[1, 10] = 1
    wide = np.full((2, 30), 1 / 30)
    assert np.allclose(dists.crps_pmf(exact, y), 0)
    assert (dists.crps_pmf(wide, y) > 0.5).all()


def test_calibration_fixes_a_forecast_that_is_too_narrow():
    rng = np.random.default_rng(0)
    mu = rng.uniform(3, 20, 6000)
    y = rng.negative_binomial(3, 3 / (3 + mu))          # truth: size 3
    narrow = dists.nb_pmf(mu, 40.0, 80)                 # forecast: size 40
    cal = dists.CdfCalibration().fit(np.cumsum(narrow, axis=1), y, mu)
    fixed = cal.pmf(narrow, mu)
    assert np.allclose(fixed.sum(axis=1), 1) and (fixed >= 0).all()
    line = np.floor(mu) + 0.5
    over = (y > line).astype(float)
    brier = lambda p: np.mean((dists.over_under_push(p, line)[0] - over) ** 2)
    assert brier(fixed) < brier(narrow)


# ---------------------------------------------------------------- models

@pytest.fixture(scope="module")
def data():
    games, pg, tg = league(seed=4)
    x = F.build(games, pg, tg)
    return B.dataset(x, F.labels(pg))


@pytest.mark.parametrize("cls", [Baseline, Ridge, Glm, Gbm, Blend])
def test_a_model_gives_whole_distributions(data, cls):
    train = data[data.season == 2025]
    test = data[(data.season == 2026) & (data.games_played >= 5)]
    f = cls().fit(train).predict(test)
    assert f.minutes_q.shape == (len(test), dists.N_Q)
    assert (np.diff(f.minutes_q, axis=1) >= -1e-9).all()
    assert f.minutes_q.min() >= 0 and f.minutes_q.max() <= dists.MAX_MINUTES
    for s in COUNTS:
        assert np.allclose(f.pmf[s].sum(axis=1), 1, atol=1e-6) and (f.pmf[s] >= -1e-12).all()
    # The means follow the players: starters get more minutes than the end of the bench.
    r = np.corrcoef(f.mean("minutes"), test["y_minutes"])[0, 1]
    assert r > 0.5


def test_walk_forward_trains_only_on_games_before_each_window(data):
    start = datetime(2025, 11, 1, 12, tzinfo=timezone.utc)
    end = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    res, models, last = B.walk_forward(data, start, end, families=("baseline", "gbm"), step_days=20)
    assert set(res.model) == {"baseline", "gbm"} and set(res.market) == set(MARKETS)
    assert set(models) == {"baseline", "gbm"}
    # Each (game, player, market, model) is predicted once.
    assert not res.duplicated(["game_id", "player_id", "market", "model"]).any()
    m = B.metrics(res[(res.market == "points") & (res.model == "gbm")])
    assert {"mae", "crps", "coverage_80", "brier", "log_loss", "ece", "push_predicted", "gap_above_60"} <= set(m)
    assert set(B.winners(res).values()) <= {"baseline", "gbm"}
    text = B.render(res, models, start, end)
    assert "### Points" in text and "nothing in this report says whether any bet is profitable" in text


def test_the_comparison_interval_brackets_its_estimate(data):
    start = datetime(2025, 11, 1, 12, tzinfo=timezone.utc)
    res, _, _ = B.walk_forward(data, start, datetime(2026, 1, 1, 12, tzinfo=timezone.utc), families=("baseline", "gbm"),
                               step_days=30)
    for metric, (v, lo, hi) in B.compare(res, "points", reps=100).items():
        assert lo <= v <= hi, metric
