"""Scoring the model against bookmakers' lines (EV Engine stage 3)."""
from datetime import date

import numpy as np
import pandas as pd

from nba_engine import market as M
from nba_engine import owls


class _F:
    def __init__(self, pmf):
        self.pmf = {"points": pmf}


def _test_rows(y):
    return pd.DataFrame({"game_id": ["g1", "g2"], "player_id": ["p1", "p1"], "y_points": y, "points_l10": [20.0, 20.0], "season": [2026, 2026],
                         "tipoff_at": pd.to_datetime(["2026-01-02T00:00Z", "2026-01-04T00:00Z"])})


def test_each_line_gets_the_model_and_market_chances_the_outcome_and_ev():
    pmf = np.zeros((2, 40))
    pmf[:, 18], pmf[:, 25] = 0.25, 0.75            # P(over 20.5) = 0.75
    lines = pd.DataFrame({"game_id": ["g1", "g2", "g9"], "player_id": ["p1", "p1", "p1"], "market": "points",
                          "book": "dk", "line": [20.5, 25.0, 20.5], "over_odds": [2.0, 1.8, 2.0],
                          "under_odds": [2.0, 2.1, 2.0], "source": "t"})
    r = M.score(_test_rows([25, 25]), _F(pmf), "points", lines)
    assert len(r) == 2                              # g9 isn't a test row
    a, b = r.iloc[0], r.iloc[1]
    assert a.model_over == 0.75 and a.market_over == 0.5 and a.result == 1
    assert np.isclose(a.ev_over, 0.75 * 1 - 0.25) and np.isclose(a.ev_under, 0.25 * 1 - 0.75)
    assert b.result == 0 and b.p_push == 0.75 and b.model_over == 0     # 25 on a line of 25 is a push
    assert np.isclose(b.market_over, (1 / 1.8) / (1 / 1.8 + 1 / 2.1))


def test_bets_take_the_better_side_above_the_threshold_and_a_push_returns_the_stake():
    r = pd.DataFrame({"date": [date(2026, 1, 1)] * 3 + [date(2026, 1, 2)], "ev_over": [0.2, -0.1, 0.01, 0.3],
                      "ev_under": [-0.3, 0.15, -0.02, -0.4], "over_odds": [2.0, 1.9, 1.9, 2.5],
                      "under_odds": [1.9, 2.2, 1.9, 1.6], "result": [1, 1, -1, 0]})
    b = M.bets(r, 0.05)
    assert b["side"].tolist() == ["over", "under", "over"]
    assert b["profit"].tolist() == [1.0, -1.0, 0.0]
    x = M.roi(b)
    assert x["n"] == 3 and x["roi"] == 0 and x["hit"] == 0.5
    assert x["lo"] <= 0 <= x["hi"]


def test_a_model_no_better_than_the_market_shows_no_brier_advantage():
    rng = np.random.default_rng(1)
    n = 4000
    p = rng.uniform(0.3, 0.7, n)
    over = rng.random(n) < p
    r = pd.DataFrame({"date": pd.date_range("2025-01-01", periods=n, freq="h").date, "market_over": p,
                      "model_over": np.clip(p + rng.normal(0, 0.15, n), 0.01, 0.99),
                      "result": np.where(over, 1, -1)})
    a = M.accuracy(r)
    assert a["diff"][0] > 0 and a["diff"][1] > 0     # noise on top of the truth is worse, and the interval says so
    assert a["model"][3] == n


def test_the_main_line_is_the_marked_one_or_the_most_even_two_sided_rung():
    base = dict(game_id="e", player_name="A", market="points", book="dk")
    rows = pd.DataFrame([{**base, "line": 20.5, "over_price": -110, "under_price": -110, "is_main": None},
                         {**base, "line": 22.5, "over_price": 140, "under_price": -175, "is_main": None},
                         {**base, "book": "fd", "line": 30.5, "over_price": 400, "under_price": -600, "is_main": None},
                         {**base, "book": "pin", "line": 19.5, "over_price": -150, "under_price": 120, "is_main": False},
                         {**base, "book": "pin", "line": 18.5, "over_price": -400, "under_price": 280, "is_main": True}])
    m = owls.main_rungs(rows).set_index("book")["line"].to_dict()
    assert m == {"dk": 20.5, "pin": 18.5}           # fd had only an alternate rung priced


def test_the_model_that_reads_the_market_learns_only_from_earlier_windows():
    rng = np.random.default_rng(5)
    n = 9000
    w = np.repeat(pd.to_datetime(["2025-01-01", "2025-02-01", "2025-03-01"]), n // 3)
    truth = rng.uniform(0.35, 0.65, n)
    r = pd.DataFrame({"game_id": [f"g{i // 6}" for i in range(n)], "player_id": [f"p{i // 3}" for i in range(n)],
                      "market": "points", "book": np.tile(["a", "b", "c"], n // 3), "window": w,
                      "date": w.date, "line": 20.5, "mean": 20.0, "l10": 20.0,
                      "market_over": truth, "model_over": rng.uniform(0.1, 0.9, n), "p_push": 0.0,
                      "over_odds": 1.9, "under_odds": 1.9})
    r["result"] = np.where(rng.random(n) < truth, 1, -1)
    st = M.stacked(r, min_lines=2000)
    assert set(st["window"]) == {w[n // 3], w[-1]}      # the first window has nothing earlier to learn from
    a = M.accuracy(st)
    # the model here is noise: the stacked model learns to follow the market, so it is about as good
    assert abs(a["diff"][0]) < 0.003
    assert np.allclose(st["p_over"] + st["p_under"], 1)


def test_an_agent_per_market_learns_the_context_the_market_misses():
    rng = np.random.default_rng(6)
    n = 12000
    w = np.repeat(pd.to_datetime(["2025-01-01", "2025-02-01", "2025-03-01", "2025-04-01"]), n // 4)
    market = np.tile(["rebounds", "assists"], n // 2)
    allowed = rng.uniform(0.85, 1.15, n)                       # the rival's rebounds allowed, relative
    mkt = rng.uniform(0.35, 0.65, n)
    # The truth: the market plus the rival's allowance, for rebounds only.
    lo = np.log(mkt / (1 - mkt)) + np.where(market == "rebounds", 6 * np.log(allowed), 0.0)
    truth = 1 / (1 + np.exp(-lo))
    r = pd.DataFrame({"game_id": [f"g{i // 6}" for i in range(n)], "player_id": [f"p{i // 3}" for i in range(n)],
                      "market": market, "book": np.tile(["a", "b", "c"], n // 3), "window": w, "date": w.date,
                      "line": 4.5, "mean": 4.5, "l10": 4.5, "market_over": mkt, "model_over": mkt, "p_push": 0.0,
                      "over_odds": 1.9, "under_odds": 1.9, "opp_reb_allowed_rel": allowed,
                      "opp_ast_allowed_rel": 1.0})
    r["result"] = np.where(rng.random(n) < truth, 1, -1)
    plain = M.stacked(r, min_lines=3000)
    agents = M.stacked(r, min_lines=3000, agents=True)
    reb = lambda st: M.accuracy(st[st["market"] == "rebounds"])["diff"][0]
    assert reb(agents) < reb(plain) - 0.002                    # the rebounds agent reads the rival; the shared model can't
    assert set(agents["market"]) == {"rebounds", "assists"}
    assert np.allclose(agents["p_over"] + agents["p_under"], 1)
    assert list(M.agent_features(r, "assists").columns)[-4:] == list(M.CONTEXT["assists"])


def test_a_line_far_from_every_other_book_is_left_out_as_a_data_error():
    l = pd.DataFrame({"game_id": "g", "player_id": "p", "market": "points", "book": list("abcde"),
                      "line": [10.5, 10.5, 11.5, 20.5, 10.5]})
    kept, dropped = M.clean(l)
    assert dropped == 1 and kept["book"].tolist() == ["a", "b", "c", "e"]
    two = l.iloc[:4:3]                              # with two books there is no majority to go by
    assert M.clean(two)[1] == 0


def test_picks_take_the_line_most_books_quote_not_the_one_that_stands_out():
    import pandas as pd
    from nba_engine import picks as P
    row = dict(game_id="g", player_id="p", market="rebounds", p_push=0.0, model_over=0.5, prediction_id=1,
               fetched_at=None)
    r = pd.DataFrame([
        {**row, "book": "a", "line": 6.5, "over_odds": 1.9, "under_odds": 1.9, "market_over": 0.5, "q_over": 0.42},
        {**row, "book": "b", "line": 6.5, "over_odds": 1.85, "under_odds": 2.0, "market_over": 0.52, "q_over": 0.44},
        # One book a point higher: its under looks far likelier and its EV large, but it is not the line to beat.
        {**row, "book": "c", "line": 7.5, "over_odds": 1.9, "under_odds": 1.9, "market_over": 0.5, "q_over": 0.25},
    ])
    old = P.choose_best_ev(r).iloc[0]
    assert (old["line"], old["side"]) == (7.5, "under") and old["ev"] > 0.4
    p = P.choose(r).iloc[0]
    assert (p["line"], p["side"], p["book"], p["books"]) == (6.5, "under", "b", 2)
    assert abs(p["prob"] - 0.57) < 1e-9 and abs(p["min_odds"] - 1 / 0.57) < 1e-9
    assert abs(p["ev"] - (0.57 * 1.0 - 0.43)) < 1e-9
