"""Loading into a real Postgres with the server's migrations applied.

Runs when TEST_DATABASE_URL is set (CI sets it); the tables of schema nba
are emptied first, so never point it at a database whose data you need.
"""
import os
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from conftest import FIXTURES
from nba_engine import store
from nba_engine.http import NotFound
from nba_engine.ingest import backfill_resume_day, ingest_range
from nba_engine.providers.base import Fetched
from nba_engine.providers.espn import ParseError, parse_scoreboard, parse_summary
from nba_engine.report import render, season_report

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")

DAY = date(2025, 11, 20)
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeEspn:
    """Real ESPN responses from tests/fixtures; game 401810121 has none and fails to parse."""
    name = "espn"

    def __init__(self, missing=ParseError):
        self.box_calls = []
        self.missing = missing

    def scoreboard(self, day):
        body = (FIXTURES / "espn_scoreboard_20251120.json").read_text() if day == DAY else '{"events": []}'
        return parse_scoreboard(body), Fetched("espn", "scoreboard", day.isoformat(), "u", body, NOW)

    def box_score(self, gid):
        self.box_calls.append(gid)
        f = FIXTURES / f"espn_summary_{gid}.json"
        if not f.exists():
            raise self.missing("no fixture")
        body = f.read_text()
        return parse_summary(body), Fetched("espn", "summary", gid, "u", body, NOW)


def connect():
    import psycopg
    return psycopg.connect(URL)


@pytest.fixture(autouse=True)
def empty():
    with connect() as c:
        tables = [r[0] for r in c.execute(
            "select table_name from information_schema.tables where table_schema = 'nba'").fetchall()]
        c.execute("truncate " + ", ".join(f"nba.{t}" for t in tables) + " cascade")


_runs = iter(range(10**6))


def load(provider, start=DAY, end=DAY, **kw):
    return ingest_range(provider, connect, start, end, f"test-{next(_runs)}", now=lambda: NOW, **kw)


def q(sql, *args):
    with connect() as c:
        return c.execute(sql, args).fetchall()


def test_a_day_loads_games_players_and_team_lines_under_our_ids():
    r = load(FakeEspn())[0]
    assert (r.games, r.final, r.loaded, r.errors) == (3, 3, 2, 1)
    assert sorted(x[0] for x in q("select game_id from nba.games")) == [
        "g_20251120_lac_orl", "g_20251120_phi_mil", "g_20251120_sac_mem"]
    n = q("select count(*) from nba.player_games where game_id = 'g_20251120_sac_mem'")[0][0]
    assert n == len(parse_summary((FIXTURES / "espn_summary_401810120.json").read_text()).players)
    assert q("select count(*) from nba.team_games")[0][0] == 4
    # Provider ids only live in external_ids.
    assert q("select count(*) from nba.players where player_id not like 'p\\_%%'")[0][0] == 0
    assert q("select count(*) from nba.external_ids where entity = 'player'")[0][0] == q(
        "select count(*) from nba.players")[0][0]


def test_a_box_score_that_cant_be_read_is_logged_and_the_rest_still_loads():
    load(FakeEspn())
    log = q("select level, source_key, message from nba.import_log")
    assert ("error", "401810121") == log[0][:2] and "unreadable" in log[0][2]
    # Its game is kept, final but without a box score, and the report says so.
    assert season_report(connect())[0]["final_without_box"] == 1


def test_loading_again_fetches_nothing_and_changes_nothing():
    p = FakeEspn()
    load(p)
    before = q("select count(*), sum(coalesce(points, 0)) from nba.player_games")
    p.box_calls.clear()
    r = load(p)[0]
    assert p.box_calls == ["401810121"]  # only the one still missing
    assert r.loaded == 0
    assert q("select count(*), sum(coalesce(points, 0)) from nba.player_games") == before
    # The same responses are stored once.
    assert q("select count(*) from nba.raw_payloads")[0][0] == 3


def test_force_reloads_stored_games_with_the_same_rows():
    p = FakeEspn()
    load(p)
    before = q("select game_id, player_id, minutes, points from nba.player_games order by 1, 2")
    load(p, force=True)
    assert q("select game_id, player_id, minutes, points from nba.player_games order by 1, 2") == before


def test_rows_are_available_only_after_the_game_and_missing_is_not_zero():
    load(FakeEspn())
    tip, fin = q("select tipoff_at, final_at from nba.games where game_id = 'g_20251120_sac_mem'")[0]
    assert fin == tip + timedelta(hours=4)
    assert {r[0] for r in q("select available_at from nba.player_games where game_id = 'g_20251120_sac_mem'")} == {fin}
    dnp = q("select minutes, points, rebounds, assists from nba.player_games where did_not_play")
    assert dnp and all(row == (None, None, None, None) for row in dnp)


def test_raw_responses_are_kept_compressed_and_come_back_as_sent():
    load(FakeEspn())
    body, enc, sha = q("select body, body_encoding, sha256 from nba.raw_payloads where source_key = '401810120'")[0]
    assert enc == "gzip+base64"
    text = store.decode(body, enc)
    import hashlib
    import json
    assert hashlib.sha256(text.encode()).hexdigest() == sha
    original = json.loads((FIXTURES / "espn_summary_401810120.json").read_text())
    assert json.loads(text) == {k: original[k] for k in store.SUMMARY_KEEP if k in original}


def test_a_player_changing_teams_closes_one_spell_and_opens_another():
    load(FakeEspn())
    with connect() as c:
        pid = c.execute("select player_id from nba.player_games where team_id = 't_sac' limit 1").fetchone()[0]
        store.note_team(c, pid, "t_mem", DAY + timedelta(days=10))
        spells = c.execute("select team_id, from_date, to_date from nba.player_team_spells where player_id = %s"
                           " order by from_date", (pid,)).fetchall()
    assert spells == [("t_sac", DAY, DAY + timedelta(days=9)), ("t_mem", DAY + timedelta(days=10), None)]


def test_runs_are_recorded_and_the_historical_load_resumes_where_it_stopped():
    load(FakeEspn(), DAY - timedelta(days=2), DAY + timedelta(days=1), kind="backfill")
    load(FakeEspn(), DAY + timedelta(days=30), DAY + timedelta(days=31))  # a daily update
    runs = q("select kind, status from nba.pipeline_runs order by started_at, kind")
    assert sorted(runs) == [("backfill", "ok"), ("ingest", "ok")]
    with connect() as c:
        assert backfill_resume_day(c) == DAY + timedelta(days=1)


def test_the_report_counts_by_season():
    load(FakeEspn())
    text = render(connect())
    assert "2025-26 | 3 | 0 | 0 | 1 |" in text  # final games: 3 regular, 1 without a box score
    assert "final games without a box score" in text


def test_a_box_score_the_provider_doesnt_have_is_logged_and_the_rest_still_loads():
    r = load(FakeEspn(missing=NotFound))[0]
    assert (r.loaded, r.errors) == (2, 1)
    assert "not found at the provider" in q("select message from nba.import_log where level = 'error'")[0][0]
    assert "- error x1: box score not found" in render(connect())


def test_features_build_from_the_database_for_every_stored_line():
    from nba_engine import features as F
    from nba_engine.feature_report import leaks
    load(FakeEspn())
    with connect() as c:
        games, pg, tg = F.load(c)
    x = F.build(games, pg, tg)
    assert len(x) == q("select count(*) from nba.player_games")[0][0]
    assert leaks(x) == 0
    # One day loaded: nobody has an earlier game yet.
    assert (x["games_played"] == 0).all() and x["points_l5"].isna().all()
    from nba_engine.feature_report import render
    assert "0 rows use information from tip-off or later (ok)" in render(x, F.labels(pg))


def test_a_backtest_is_stored_as_candidate_models_runs_and_metrics():
    from nba_engine import backtest as B
    from nba_engine import features as F
    from test_features import league
    games, pg, tg = league(seed=5)
    d = B.dataset(F.build(games, pg, tg), F.labels(pg))
    start, end = datetime(2025, 11, 1, 12, tzinfo=timezone.utc), datetime(2025, 12, 1, 12, tzinfo=timezone.utc)
    res, models, trained_to = B.walk_forward(d, start, end, families=("baseline", "gbm"))
    with connect() as c:
        c.autocommit = True
        B.store(c, "bt-test", res, models, start, end, trained_to, NOW)
    assert q("select count(*), min(status) from nba.models") == [(8, "candidate")]
    assert sorted(r[0] for r in q("select run_id from nba.backtest_runs")) == ["bt-test-baseline", "bt-test-gbm"]
    lo, v, hi = q("""select ci_low, metric_value, ci_high from nba.backtest_metrics
                     where run_id = 'bt-test-gbm' and market = 'points' and metric = 'crps_diff'""")[0]
    assert lo <= v <= hi
    assert q("select count(*) from nba.backtest_metrics where slice = 'all' and metric = 'mae'")[0][0] == 8
    # Calibration bins: the observed rate of Over is a share, beside the predicted one.
    bins = q("""select metric_value from nba.backtest_metrics
                where run_id = 'bt-test-gbm' and market = 'points' and slice like 'p_over_bin=%%'
                  and metric = 'observed'""")
    assert bins and all(0 <= v <= 1 for (v,) in bins)


def test_predictions_for_an_upcoming_game_are_stored_once_with_their_report():
    from nba_engine.predict import run
    load(FakeEspn())
    tip = datetime(2025, 11, 22, 0, 30, tzinfo=timezone.utc)
    now = datetime(2025, 11, 21, 15, tzinfo=timezone.utc)
    with connect() as c:
        c.autocommit = True
        c.execute("""insert into nba.games (game_id, season, season_type, home_team_id, away_team_id, tipoff_at,
                         status, source, fetched_at)
                     values ('g_next', 2026, 'regular', 't_mem', 't_sac', %s, 'scheduled', 'test', %s)""", (tip, now))
        sac = c.execute("select player_id from nba.player_games where team_id = 't_sac' and not did_not_play"
                        " order by minutes desc limit 2").fetchall()
        c.execute("""insert into nba.player_availability (player_id, game_id, status, source, reported_at)
                     values (%s, 'g_next', 'out', 'manual', %s)""", (sac[0][0], now - timedelta(hours=1)))
        c.execute("""insert into nba.player_availability (player_id, game_id, status, minutes_cap, source, reported_at)
                     values (%s, 'g_next', 'restricted', 12, 'manual', %s)""", (sac[1][0], now - timedelta(hours=1)))
        first = run(c, now, "pred-1")
        again = run(c, now + timedelta(hours=1), "pred-2")
    assert first["games"] == 1 and first["out"] == 1 and first["predictions"] == 4 * first["players"]
    assert again["predictions"] == 0 and again["skipped"] == first["predictions"]
    rows = q("select market, bool_and(predicted_at < g.tipoff_at and as_of < g.tipoff_at) from nba.predictions p"
             " join nba.games g using (game_id) group by market")
    assert sorted(rows) == [("assists", True), ("minutes", True), ("points", True), ("rebounds", True)]
    assert q("select count(*) from nba.predictions where player_id = %s", sac[0][0])[0][0] == 0
    p10, p90, rep = q("select p10, p90, availability_id from nba.predictions where player_id = %s and market = 'minutes'",
                      sac[1][0])[0]
    assert p90 <= 12 and rep is not None
    import json
    pmf = json.loads(q("select pmf_json from nba.predictions where market = 'points' limit 1")[0][0])
    assert abs(sum(pmf["p"]) - 1) < 0.01
    assert sorted(q("select name, status from nba.models")) == [(m, "production") for m in
                                                                ("assists", "minutes", "points", "rebounds")]


def test_odds_are_stored_matched_and_only_when_they_change():
    from nba_engine import odds as O
    load(FakeEspn())
    tip = datetime(2025, 11, 22, 0, 30, tzinfo=timezone.utc)
    now = datetime(2025, 11, 21, 15, tzinfo=timezone.utc)
    with connect() as c:
        c.autocommit = True
        c.execute("""insert into nba.games (game_id, season, season_type, home_team_id, away_team_id, tipoff_at,
                         status, source, fetched_at)
                     values ('g_next', 2026, 'regular', 't_mem', 't_sac', %s, 'scheduled', 'test', %s)""", (tip, now))
        (name,) = c.execute("select p.name from nba.player_games pg join nba.players p using (player_id)"
                            " where pg.team_id = 't_mem' and not did_not_play order by minutes desc limit 1").fetchone()
        teams = dict(c.execute("select team_id, name from nba.teams where team_id in ('t_mem', 't_sac')").fetchall())

        class Fake:
            price = -110

            def events(self):
                return [{"id": 77, "home_team": teams["t_mem"], "away_team": "Sacramento " + teams["t_sac"].split()[-1],
                         "commence_time": "2025-11-22T00:40:00Z"},
                        {"id": 78, "home_team": "Nowhere Ghosts", "away_team": teams["t_mem"],
                         "commence_time": "2025-11-22T01:00:00Z"}]

            def event_odds(self, event_id):
                o = lambda who, side: {"name": side, "description": who, "point": 20.5, "price": self.price}
                return {"bookmakers": [{"key": "draftkings", "markets": [
                    {"key": "player_points", "line_type": "main",
                     "outcomes": [o(name.upper() + " (MEM)", "Over"), o(name.upper() + " (MEM)", "Under"),
                                  o("Somebody Unknown", "Over")]}]}]}

        fake = Fake()
        first = O.run(c, fake, now, "odds-1")
        again = O.run(c, fake, now + timedelta(hours=1), "odds-2")
        fake.price = -125
        moved = O.run(c, fake, now + timedelta(hours=2), "odds-3")
    assert first["games"] == 1 and first["unmatched_events"] == 1 and first["stored"] == 2
    assert again["stored"] == 0 and moved["stored"] == 2
    rows = q("select player_id is not null, market, line, over_price from nba.odds_snapshots"
             " where game_id = 'g_next' order by id")
    assert rows[0] == (True, "points", 20.5, O.decimal(-110)) and rows[1][0] is False
    assert rows[-1][3] == O.decimal(-125)
    with connect() as c:  # a row stored before its name matched gets the id on a later run
        c.autocommit = True
        c.execute("update nba.odds_snapshots set player_id = null where game_id = 'g_next'")
        O.run(c, fake, now + timedelta(hours=3), "odds-4")
    assert q("select count(*) from nba.odds_snapshots where game_id = 'g_next' and player_id is not null")[0][0] == 2


def test_owls_closing_lines_are_matched_to_our_games_and_box_score_players(tmp_path):
    import pandas as pd
    from nba_engine import owls
    load(FakeEspn())
    gid, tip, home, away = q("""select g.game_id, g.tipoff_at, h.name, a.name from nba.games g
                                join nba.teams h on h.team_id = g.home_team_id join nba.teams a on a.team_id = g.away_team_id
                                where g.status = 'final' order by g.game_id limit 1""")[0]
    (name,) = q("""select p.name from nba.player_games pg join nba.players p using (player_id)
                   where pg.game_id = %s and not did_not_play order by minutes desc limit 1""", gid)[0]
    eid = f"nba:{away}@{home}-{tip:%Y%m%d}"
    pd.DataFrame({"event_id": [eid], "event_date": [pd.Timestamp(tip.date())], "home_team": [home],
                  "away_team": [away]}).to_parquet(tmp_path / "games__nba__2025-11.parquet")
    row = dict(game_id=eid, player_name=name.upper(), player_key="x", prop_type="points", book="draftkings",
               is_main=None, captured_at_utc=pd.NaT, quality_flags=[])
    pd.DataFrame([{**row, "line": 20.5, "over_price": -110, "under_price": -110},
                  {**row, "line": 25.5, "over_price": 150, "under_price": -190},   # an alternate rung
                  {**row, "line": 15.5, "over_price": -400, "under_price": None},  # one side only
                  {**row, "prop_type": "steals", "line": 1.5, "over_price": -110, "under_price": -110},
                  {**row, "book": "kalshi", "line": 20.5, "over_price": -110, "under_price": -110},
                  {**row, "player_name": "Somebody Else", "line": 9.5, "over_price": -110, "under_price": -110,
                   "quality_flags": ["captured_after_start"]},
                  {**row, "book": "fanduel", "line": 20.5, "over_price": -110, "under_price": -110,
                   "quality_flags": ["capture_clock_unknown"]},                    # quoted at an unknown time
                  {**row, "book": "caesars", "line": 20.0, "over_price": -110, "under_price": -110}])  \
        .to_parquet(tmp_path / "player_props_closing__nba__2025-11.parquet")
    with connect() as c:
        c.autocommit = True
        first = owls.run(c, tmp_path, "owls-1")
        again = owls.run(c, tmp_path, "owls-2")
    assert first["games"] == 1 and first["stored"] == 1 and first["unmatched_players"] == 0
    assert again["stored"] == 1                      # loading again replaces, never doubles
    rows = q("select game_id, player_id is not null, line, source, fetched_at from nba.odds_snapshots where source = 'owls'")
    assert rows == [(gid, True, 20.5, "owls", tip)]


def test_the_market_backtest_reads_the_last_line_before_tip_off():
    from nba_engine import market as M
    load(FakeEspn())
    gid, tip = q("select game_id, tipoff_at from nba.games where status = 'final' order by game_id limit 1")[0]
    (pid,) = q("select player_id from nba.player_games where game_id = %s limit 1", gid)[0]
    with connect() as c:
        c.autocommit = True
        for line, at in ((20.5, tip - timedelta(hours=3)), (21.5, tip - timedelta(minutes=5)), (30.5, tip + timedelta(hours=1))):
            c.execute("""insert into nba.odds_snapshots (game_id, player_id, player_name, market, bookmaker, line,
                             over_price, under_price, source, source_event_id, fetched_at, run_id)
                         values (%s, %s, 'x', 'points', 'draftkings', %s, 1.9, 1.9, 'test', 'e', %s, 'r')""", (gid, pid, line, at))
        # A pick'em site's even-money line is not a book's price: never in the backtest.
        c.execute("""insert into nba.odds_snapshots (game_id, player_id, player_name, market, bookmaker, line,
                         over_price, under_price, source, source_event_id, fetched_at, run_id)
                     values (%s, %s, 'x', 'points', 'dabble', 19.5, 2.0, 2.0, 'test', 'e', %s, 'r')""",
                  (gid, pid, tip - timedelta(minutes=5)))
        lines = M.closing_lines(c)
    assert lines[["game_id", "line"]].values.tolist() == [[gid, 21.5]]


def test_picks_take_the_best_side_and_book_for_each_prop_with_its_chance_and_minimum_odds():
    import json
    from nba_engine import market as M
    from nba_engine import picks as P
    from nba_engine.predict import run
    load(FakeEspn())
    tip = datetime(2025, 11, 22, 0, 30, tzinfo=timezone.utc)
    now = datetime(2025, 11, 21, 15, tzinfo=timezone.utc)
    with connect() as c:
        c.autocommit = True
        c.execute("""insert into nba.games (game_id, season, season_type, home_team_id, away_team_id, tipoff_at,
                         status, source, fetched_at)
                     values ('g_next', 2026, 'regular', 't_mem', 't_sac', %s, 'scheduled', 'test', %s)""", (tip, now))
        run(c, now, "pred-1")
        assert P.run(c, now, "picks-0")["picks"] == 0          # no stacker yet: nothing to pick with
        pid, mean = c.execute("select player_id, mean from nba.predictions where game_id = 'g_next'"
                              " and market = 'points' order by mean desc limit 1").fetchone()
        line = float(np.floor(mean)) + 0.5
        for book, lo, o, u in (("dk", line, 1.9, 1.9), ("fd", line, 2.05, 1.75), ("mgm", line + 30, 1.9, 1.9),
                               # a prediction market: left out even where the stacker's lines had it
                               ("polymarket_us", line - 5, 6.0, 6.0)):
            c.execute("""insert into nba.odds_snapshots (game_id, player_id, player_name, market, bookmaker, line,
                             over_price, under_price, source, source_event_id, fetched_at, run_id)
                         values ('g_next', %s, 'x', 'points', %s, %s, %s, %s, 'propline', 'e', %s, 'r')""",
                      (pid, book, lo, o, u, now - timedelta(minutes=5)))
        # A stacker that follows the model alone (only model_lo matters).
        feats = ["market_lo", "model_lo", "mean_gap", "l10_gap", "book_line_gap", "book_chance_gap", "books",
                 "is_points", "is_rebounds", "is_assists"]
        st = {"features": feats, "coef": [1.0 if f == "model_lo" else 0.0 for f in feats], "intercept": 0.0,
              "books": ["dk", "fd", "mgm", "polymarket_us"]}
        M.store_stacker(c, st, now - timedelta(days=1))
        # dk and fd quote the main line: two books, fewer than the six a pick needs.
        few = P.run(c, now, "picks-few")
        assert few["picks"] == 0 and few["few_books"] == 1 and not q("select 1 from nba.picks")
        dry = P.run(c, now, "picks-dry", dry=True, min_books=2)
        assert dry["picks"] == 1 and dry["stored"] == 0 and not q("select 1 from nba.picks")
        res = P.run(c, now, "picks-1", min_books=2)
        assert "first pick of each prop" in P.clv(c, days=100000)
        assert P.timing(c, days=100000).startswith("Timing")
    assert res["picks"] == 1 and res["left_out"] == 1                # mgm's line is a data error
    side, ln, prob, model_prob, mn, book, odds, ev = q(
        "select side, line, prob, model_prob, min_odds, book, odds, ev from nba.picks")[0]
    assert ln == line and abs(prob - model_prob) < 1e-6 and abs(mn - 1 / prob) < 1e-9
    assert (side, book) in {("over", "fd"), ("under", "dk")}         # the better price for the side taken
    assert abs(ev - ((prob * (odds - 1) - (1 - prob)) * (1 - q("select prob_push from nba.picks")[0][0]))) < 1e-9


def test_the_injury_report_becomes_availability_reports_and_keeps_out_players_off_the_picks():
    import json
    from nba_engine import injuries as I
    from nba_engine import market as M
    from nba_engine import picks as P
    from nba_engine.predict import run
    load(FakeEspn())
    tip = datetime(2025, 11, 22, 0, 30, tzinfo=timezone.utc)
    now = datetime(2025, 11, 21, 15, tzinfo=timezone.utc)
    with connect() as c:
        c.autocommit = True
        c.execute("""insert into nba.games (game_id, season, season_type, home_team_id, away_team_id, tipoff_at,
                         status, source, fetched_at)
                     values ('g_next', 2026, 'regular', 't_mem', 't_sac', %s, 'scheduled', 'test', %s)""", (tip, now))
        team_sid = c.execute("select source_id from nba.external_ids where entity = 'team' and source = 'espn'"
                             " and internal_id = 't_mem'").fetchone()[0]
        (a, a_sid), (b, b_sid), (d, d_sid) = c.execute(
            """select pg.player_id, x.source_id from nba.player_games pg
               join nba.external_ids x on x.entity = 'player' and x.source = 'espn' and x.internal_id = pg.player_id
               where pg.team_id = 't_mem' group by 1, 2 order by 1 limit 3""").fetchall()

        def entry(sid, status, note, when=now):
            return {"status": status, "shortComment": note, "date": when.strftime("%Y-%m-%dT%H:%MZ"),
                    "athlete": {"displayName": "x", "links": [{"href": f"https://www.espn.com/nba/player/_/id/{sid}/x"}]}}
        body = json.dumps({"injuries": [{"id": team_sid, "injuries": [
            entry(a_sid, "Out", "He won't play Friday."),
            entry(b_sid, "Day-To-Day", "He is doubtful for Friday's game."),
            entry(d_sid, "Day-To-Day", "He is doubtful.", now - timedelta(days=5)),     # old note: not read
            entry("999999", "Out", "Unknown player."),
        ]}]})
        listed = I.parse(body, now)
        assert [(x.status, x.play_probability) for x in listed] == [
            ("out", None), ("questionable", 0.25), ("questionable", None), ("out", None)]
        res = I.store(c, listed, now)
        assert (res["written"], res["unknown_players"]) == (3, 1)
        assert I.store(c, listed, now + timedelta(minutes=30))["written"] == 0        # nothing changed
        # Off the report later: available again.
        res = I.store(c, listed[1:3], now + timedelta(hours=1))
        assert (res["written"], res["cleared"]) == (0, 1)
        st = q("""select status from nba.player_availability where player_id = %s and game_id = 'g_next'
                  order by reported_at desc limit 1""", a)[0][0]
        assert st == "available"
        # Back out before the picks: a and b get no pick, d (questionable, default chance) does.
        I.store(c, listed, now + timedelta(hours=2))
        run(c, now + timedelta(hours=2, minutes=5), "pred-1")
        later = now + timedelta(hours=3)
        c.execute("""insert into nba.models (name, version, family, params_json, code_hash, trained_at, status)
                     values ('points', 'v-inj', 'gbm', '{}', 'h', %s, 'retired')""", (now,))
        for pid in (a, b, d):
            c.execute("""insert into nba.predictions (player_id, game_id, market, model_name, model_version,
                             predicted_at, as_of, mean, median, distribution, dist_params_json, pmf_json,
                             features_json, data_quality, run_id)
                         values (%s, 'g_next', 'points', 'points', 'v-inj', %s, %s, 10, 10, 'negbin_mixture', '{}',
                                 '{"from":0,"p":[0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.1,0.1,0.1,0.1,0.1]}',
                                 '{}', 'high', 'r')""", (pid, later - timedelta(minutes=30), later - timedelta(minutes=30)))
            for book, o, u in (("dk", 1.9, 1.9), ("fd", 1.95, 1.85)):
                c.execute("""insert into nba.odds_snapshots (game_id, player_id, player_name, market, bookmaker, line,
                                 over_price, under_price, source, source_event_id, fetched_at, run_id)
                             values ('g_next', %s, 'x', 'points', %s, 9.5, %s, %s, 'propline', 'e', %s, 'r')""",
                          (pid, book, o, u, later - timedelta(minutes=5)))
        feats = ["market_lo", "model_lo", "mean_gap", "l10_gap", "book_line_gap", "book_chance_gap", "books",
                 "is_points", "is_rebounds", "is_assists"]
        M.store_stacker(c, {"features": feats, "coef": [1.0 if f == "model_lo" else 0.0 for f in feats],
                            "intercept": 0.0, "books": ["dk", "fd"]}, now)
        cands = P.candidates(c, later)
    assert set(cands["player_id"]) & {a, b, d} == {d}
