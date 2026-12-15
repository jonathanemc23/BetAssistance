"""Features use only games finished before tip-off.

A synthetic league (no database): 6 teams over two seasons, with players
who miss games, change teams and play back-to-backs.
"""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from nba_engine import features as F

TEAMS = [f"t_{c}" for c in "abcdef"]


def league(seed=0):
    rng = np.random.default_rng(seed)
    games, pg, tg = [], [], []
    players = {t: [f"p_{t[-1]}{i}" for i in range(8)] for t in TEAMS}
    gid = 0
    for season, start in ((2025, datetime(2024, 10, 22, 23, tzinfo=timezone.utc)),
                          (2026, datetime(2025, 10, 21, 23, tzinfo=timezone.utc))):
        if season == 2026:  # a trade between seasons
            players["t_a"][0], players["t_b"][0] = players["t_b"][0], players["t_a"][0]
        day = 0
        for rnd in range(30):
            day += 1 if rnd % 5 == 4 else 2          # some back-to-backs
            order = rng.permutation(TEAMS)
            for k in range(3):
                home, away = order[2 * k], order[2 * k + 1]
                tip = start + timedelta(days=day, hours=k)
                g = f"g{gid}"
                gid += 1
                fin = tip + timedelta(hours=2, minutes=30)
                games.append(dict(game_id=g, season=season, season_type="playoffs" if rnd >= 28 else "regular",
                                  home_team_id=home, away_team_id=away, tipoff_at=tip, status="final",
                                  final_at=fin))
                for team, opp, is_home in ((home, away, True), (away, home, False)):
                    tot = dict(points=0, rebounds=0, assists=0)
                    for i, p in enumerate(players[team]):
                        dnp = rng.random() < (0.05 if i < 6 else 0.4)
                        row = dict(game_id=g, player_id=p, team_id=team, opponent_id=opp, home=is_home,
                                   starter=i < 5, did_not_play=dnp, flags="", available_at=fin)
                        if dnp:
                            row.update(minutes=None, points=None, rebounds=None, assists=None)
                        else:
                            m = float(max(1, rng.normal(34 - 3 * i, 4)))
                            row.update(minutes=m, points=int(rng.poisson(m * 0.5)),
                                       rebounds=int(rng.poisson(m * 0.2)), assists=int(rng.poisson(m * 0.1)))
                            for s in tot:
                                tot[s] += row[s]
                        pg.append(row)
                    tg.append(dict(game_id=g, team_id=team, opponent_id=opp, minutes=48.0,
                                   possessions=float(rng.normal(100, 4)), available_at=fin, **tot))
    return F._types(pd.DataFrame(games)), F._types(pd.DataFrame(pg)), F._types(pd.DataFrame(tg))


@pytest.fixture(scope="module")
def data():
    games, pg, tg = league()
    return games, pg, tg, F.build(games, pg, tg)


def test_one_row_per_player_line_with_every_feature(data):
    games, pg, tg, x = data
    assert len(x) == len(pg)
    assert list(x.columns) == F.KEYS + F.FEATURE_NAMES
    assert not x.duplicated(["game_id", "player_id"]).any()


def test_nothing_used_is_from_the_game_itself_or_later(data):
    x = data[3]
    known = x["as_of"].notna()
    assert known.mean() > 0.9
    assert (x.loc[known, "as_of"] < x.loc[known, "tipoff_at"]).all()


def test_changing_the_future_changes_no_earlier_feature(data):
    games, pg, tg, x = data
    cut = games["tipoff_at"].sort_values().iloc[len(games) // 2]
    rng = np.random.default_rng(9)
    later = pg["available_at"] > cut
    pg2 = pg.copy()
    for s in ("minutes", "points", "rebounds", "assists"):
        pg2.loc[later & pg2[s].notna(), s] = rng.integers(0, 60, int((later & pg2[s].notna()).sum()))
    pg2.loc[later, "did_not_play"] = rng.random(int(later.sum())) < 0.5
    tg2 = tg.copy()
    tl = tg["available_at"] > cut
    tg2.loc[tl, "possessions"] = rng.normal(130, 10, int(tl.sum()))
    tg2.loc[tl, "points"] = rng.integers(60, 160, int(tl.sum()))
    x2 = F.build(games, pg2, tg2)
    before = x["tipoff_at"] <= cut
    rest = [c for c in x.columns if c not in F.ABSENCE_FEATURES]
    pd.testing.assert_frame_equal(x.loc[before, rest].reset_index(drop=True), x2.loc[before, rest].reset_index(drop=True))
    # The one exception: who sits out tonight is known before tipoff (the injury report), so the
    # absence features read the same game's absences. With those kept, nothing earlier moves.
    tip = pg2["game_id"].map(games.set_index("game_id")["tipoff_at"])
    pg3 = pg2.copy()
    pg3.loc[tip <= cut, "did_not_play"] = pg.loc[tip <= cut, "did_not_play"]
    x3 = F.build(games, pg3, tg2)
    pd.testing.assert_frame_equal(x[before].reset_index(drop=True), x3[before].reset_index(drop=True))
    # ...and the later rows did change, so the test can see a leak.
    assert not x[~before]["points_l5"].equals(x2[~before]["points_l5"])


def test_recent_averages_match_a_direct_count(data):
    games, pg, tg, x = data
    tip = pg.merge(games[["game_id", "tipoff_at", "season"]], on="game_id")
    rng = np.random.default_rng(1)
    for i in rng.choice(len(x), 40, replace=False):
        r = x.iloc[i]
        h = tip[(tip.player_id == r.player_id) & (tip.available_at < r.tipoff_at) & ~tip.did_not_play]
        h = h.sort_values("tipoff_at")
        if h.empty:
            assert np.isnan(r.points_l5) and r.games_played == 0
            continue
        assert r.points_l5 == pytest.approx(h.points.tail(5).mean())
        assert r.minutes_l20 == pytest.approx(h.minutes.tail(20).mean())
        assert r.assists_per_min_l10 == pytest.approx(h.assists.tail(10).sum() / h.minutes.tail(10).sum())
        assert r.games_played == len(h)
        cur = h[h.season == r.season]
        assert r.season_games == len(cur)
        if len(cur):
            assert r.rebounds_season == pytest.approx(cur.rebounds.mean())
        else:
            assert np.isnan(r.rebounds_season)
        last = h.iloc[-1]
        assert r.days_since_last_game == pytest.approx((r.tipoff_at - last.tipoff_at) / pd.Timedelta(days=1))
        assert r.team_changed == float(last.team_id != r.team_id)


def test_a_new_season_starts_from_last_season_not_zero(data):
    x = data[3]
    first = x[(x.season == 2026) & (x.season_games == 0) & x.points_prev.notna()]
    assert len(first)
    assert first.points_season.isna().all()
    assert (first.points_season_blend == first.points_prev).all()
    # Later, the blend sits between this season and last.
    later = x[(x.season == 2026) & (x.season_games >= 5) & x.points_prev.notna()]
    lo = np.minimum(later.points_season, later.points_prev) - 1e-9
    hi = np.maximum(later.points_season, later.points_prev) + 1e-9
    assert ((later.points_season_blend >= lo) & (later.points_season_blend <= hi)).all()


def test_the_traded_player_shows_a_team_change(data):
    x = data[3]
    p = x[(x.player_id == "p_b0") & (x.season == 2026)].sort_values("tipoff_at")
    assert p.iloc[0].team_id == "t_a" and p.iloc[0].team_changed == 1
    assert (p.iloc[3:].team_changed == 0).all()


def test_rest_and_back_to_backs_follow_the_schedule(data):
    games, pg, tg, x = data
    assert set(x.back_to_back.dropna().unique()) == {0.0, 1.0}
    b2b = x[x.back_to_back == 1]
    assert (b2b.rest_days < 1.6).all()
    assert (x.games_last_7d.dropna() <= 4).all()


def test_pace_and_ratings_are_on_the_usual_scale(data):
    x = data[3].dropna(subset=["team_pace"])
    assert x.team_pace.between(85, 115).all()
    assert x.opp_def_rtg.between(20, 200).all()
    assert x.game_pace_rel.between(0.85, 1.15).all()


def test_a_players_first_game_has_no_history(data):
    x = data[3]
    first = x[x.games_played == 0]
    assert len(first)
    assert first[["minutes_l5", "points_season", "days_since_last_game"]].isna().all().all()


def test_absences_add_up_rotation_players_out_of_tonight_on_both_sides():
    x = pd.DataFrame({
        "game_id": ["g"] * 5 + ["h"], "team_id": ["A", "A", "A", "B", "A", "A"],
        "opponent_id": ["B", "B", "B", "A", "B", "C"],
        "absent": [True, True, False, True, True, False],
        "minutes_ewm": [30.0, 10.0, 25.0, 35.0, 28.0, 30.0],
        "missed_team_games": [0, 0, 0, 0, 12, 0],
        "points_l10": [20.0, 5.0, 12.0, 25.0, 18.0, 20.0], "rebounds_l10": [8.0, 2.0, 4.0, 9.0, 6.0, 8.0],
        "assists_l10": [3.0, 1.0, 5.0, 7.0, 2.0, 3.0], "starter_l10": [1.0, 0.0, 1.0, 1.0, 1.0, 1.0]})
    a = F.absences(x)
    team, opp = F.ABSENCE_FEATURES[:5], F.ABSENCE_FEATURES[5:]
    # Team A in game g misses only the 30-minute starter: the 10-minute man is not in the rotation,
    # and the one out for 12 games is already priced into everyone's recent numbers.
    assert a.loc[0, team].tolist() == [30.0, 20.0, 8.0, 3.0, 1.0] == a.loc[2, team].tolist()
    assert a.loc[3, team].tolist() == [35.0, 25.0, 9.0, 7.0, 1.0]
    # ...and each side sees what the other one misses.
    assert a.loc[0, opp].tolist() == [35.0, 25.0, 9.0, 7.0, 1.0]
    assert a.loc[3, opp].tolist() == [30.0, 20.0, 8.0, 3.0, 1.0]
    assert a.loc[5].tolist() == [0.0] * 10
