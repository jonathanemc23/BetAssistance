from datetime import date

import pytest
import requests

from nba_engine.config import Settings, season_of
from nba_engine.db import EXPECTED_TABLES, normalize_url
from nba_engine.http import FetchError, PoliteGetter
from nba_engine.providers import make_provider


def test_settings_from_env_and_defaults():
    s = Settings.from_env({})
    assert s.provider == "espn" and s.first_season == 2023 and s.database_url is None
    s = Settings.from_env({"DATABASE_URL": "postgresql://x", "NBA_FIRST_SEASON": "2024", "NBA_LOG_LEVEL": "debug"})
    assert s.database_url == "postgresql://x" and s.first_season == 2024 and s.log_level == "DEBUG"


def test_season_is_named_by_the_year_it_ends():
    assert season_of(date(2025, 10, 21)) == 2026
    assert season_of(date(2026, 4, 12)) == 2026
    assert season_of(date(2026, 6, 15)) == 2026


def test_database_url_accepts_neon_and_jdbc_forms():
    assert normalize_url("postgres://u:p@h/db?sslmode=require") == "postgresql://u:p@h/db?sslmode=require"
    assert normalize_url("jdbc:postgresql://h/db?sslmode=require&channelBinding=require") == "postgresql://h/db?sslmode=require"


def test_unknown_provider_is_refused():
    with pytest.raises(ValueError):
        make_provider("nope", lambda u: "")


class _Resp:
    def __init__(self, code, text=""):
        self.status_code, self.text = code, text


class _Session:
    def __init__(self, answers):
        self.answers, self.headers, self.urls = list(answers), {}, []

    def get(self, url, timeout):
        self.urls.append(url)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def test_getter_retries_busy_answers_and_network_errors():
    s = _Session([_Resp(503), requests.ConnectionError("reset"), _Resp(200, "ok")])
    slept = []
    g = PoliteGetter(pause=0, retries=3, session=s, sleep=slept.append, clock=lambda: 0.0)
    assert g("http://x") == "ok"
    assert len(s.urls) == 3 and slept == [1.0, 2.0]
    assert "nba-engine" in s.headers["User-Agent"]


def test_getter_stops_on_a_not_found_and_after_its_retries():
    g = PoliteGetter(pause=0, retries=3, session=_Session([_Resp(404)]), sleep=lambda s: None, clock=lambda: 0.0)
    with pytest.raises(FetchError):
        g("http://x")
    g = PoliteGetter(pause=0, retries=1, session=_Session([_Resp(500), _Resp(500)]), sleep=lambda s: None, clock=lambda: 0.0)
    with pytest.raises(FetchError):
        g("http://x")


def test_expected_tables_match_the_migration():
    from pathlib import Path
    mig = Path(__file__).resolve().parents[2] / "backend/src/main/resources/db/migration"
    sql = "".join(f.read_text() for f in sorted(mig.glob("V*__nba*.sql")))
    for t in EXPECTED_TABLES:
        assert f"create table nba.{t} (" in sql, t


def test_pregame_reruns_the_near_games_every_half_hour_until_the_last_tipoff(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from nba_engine import cli
    t0 = datetime(2026, 12, 15, 22, tzinfo=timezone.utc)
    tips = [t0 + timedelta(hours=2), t0 + timedelta(hours=3)]
    now = [t0]
    calls = []
    monkeypatch.setattr(cli, "_need_db", lambda s, log: True)
    monkeypatch.setattr(cli, "_next_tipoffs", lambda s, n, h: [t for t in tips if n < t <= n + timedelta(hours=h)])
    for name in ("cmd_injuries", "cmd_predict", "cmd_odds", "cmd_picks"):
        monkeypatch.setattr(cli, name, lambda s, log, run_id, hours, _n=name: calls.append((now[0], _n, hours)))

    def boom(*a):
        raise RuntimeError("odds down")
    monkeypatch.setattr(cli, "cmd_odds", boom)                    # a failing step doesn't stop the rounds
    sleep = lambda sec: now.__setitem__(0, now[0] + timedelta(seconds=sec))
    import logging
    assert cli.cmd_pregame(None, logging.getLogger("t"), "r", 30, 270, sleep=sleep, clock=lambda: now[0]) == 0
    rounds = sorted({t for t, _, _ in calls})
    # Rounds start once a game is within 2 hours and stop when the last one has tipped off.
    assert rounds[0] == t0 and rounds[-1] == t0 + timedelta(hours=2, minutes=30)
    assert len(rounds) == 6 and {n for _, n, _ in calls} == {"cmd_injuries", "cmd_predict", "cmd_picks"}
    assert {h for _, _, h in calls} == {cli.PREGAME_HOURS}


def test_pregame_stops_at_its_time_limit(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from nba_engine import cli
    t0 = datetime(2026, 12, 15, 22, tzinfo=timezone.utc)
    now = [t0]
    monkeypatch.setattr(cli, "_need_db", lambda s, log: True)
    monkeypatch.setattr(cli, "_next_tipoffs", lambda s, n, h: [n + timedelta(minutes=1)])   # always a game
    for name in ("cmd_injuries", "cmd_predict", "cmd_odds", "cmd_picks"):
        monkeypatch.setattr(cli, name, lambda *a: None)
    sleeps = []
    sleep = lambda sec: (sleeps.append(sec), now.__setitem__(0, now[0] + timedelta(seconds=sec)))
    import logging
    assert cli.cmd_pregame(None, logging.getLogger("t"), "r", 30, 100, sleep=sleep, clock=lambda: now[0]) == 0
    assert len(sleeps) == 3                                      # rounds at 0, 30, 60 and 90 minutes
