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


def _pregame(monkeypatch, t0, tips, fail_odds=False):
    from datetime import timedelta
    from nba_engine import cli
    now, calls, sleeps = [t0], [], []
    monkeypatch.setattr(cli, "_need_db", lambda s, log: True)
    monkeypatch.setattr(cli, "_next_tipoffs", lambda s, n, h: [t for t in tips if n < t <= n + timedelta(hours=h)])
    for name in ("cmd_injuries", "cmd_predict", "cmd_odds", "cmd_picks"):
        monkeypatch.setattr(cli, name, lambda s, log, run_id, hours, _n=name: calls.append((now[0], _n, hours)))
    if fail_odds:
        def boom(*a):
            raise RuntimeError("odds down")
        monkeypatch.setattr(cli, "cmd_odds", boom)

    def sleep(sec):
        sleeps.append(sec)
        now[0] += timedelta(seconds=sec)
    return cli, now, calls, sleeps, sleep


def test_pregame_reruns_the_near_games_every_half_hour_and_just_before_each_tipoff(monkeypatch):
    import logging
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 12, 15, 22, tzinfo=timezone.utc)
    tips = [t0 + timedelta(hours=2), t0 + timedelta(hours=3, minutes=15)]
    cli, now, calls, _, sleep = _pregame(monkeypatch, t0, tips, fail_odds=True)
    more = []
    assert cli.cmd_pregame(None, logging.getLogger("t"), "r", 30, 320, sleep=sleep, clock=lambda: now[0],
                           more=lambda: more.append(1)) == 0
    rounds = sorted({t for t, _, _ in calls})
    m = lambda h, mi=0: t0 + timedelta(hours=h, minutes=mi)
    # Every 30 minutes, plus 10 minutes before each tip-off; a failing step doesn't stop the rounds.
    assert rounds == [m(0), m(0, 30), m(1), m(1, 30), m(1, 50), m(2, 20), m(2, 50), m(3, 5)]
    assert {n for _, n, _ in calls} == {"cmd_injuries", "cmd_predict", "cmd_picks"}
    assert {h for _, _, h in calls} == {cli.PREGAME_HOURS} and not more


def test_pregame_waits_for_the_first_game_and_hands_over_at_its_time_limit(monkeypatch):
    import logging
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 12, 15, 21, 30, tzinfo=timezone.utc)
    tips = [t0 + timedelta(hours=3), t0 + timedelta(hours=7)]
    cli, now, calls, sleeps, sleep = _pregame(monkeypatch, t0, tips)
    more = []
    assert cli.cmd_pregame(None, logging.getLogger("t"), "r", 30, 320, sleep=sleep, clock=lambda: now[0],
                           more=lambda: more.append(1)) == 0
    assert sleeps[0] == 3600                                     # nothing to do until 2 hours before
    assert min(t for t, _, _ in calls) == t0 + timedelta(hours=1)
    assert max(t for t, _, _ in calls) - t0 <= timedelta(minutes=320) and more == [1]


def test_pregame_started_after_the_night_stops_without_handing_over(monkeypatch):
    import logging
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 12, 18, 5, 45, tzinfo=timezone.utc)          # GitHub started it hours late
    cli, now, calls, sleeps, sleep = _pregame(monkeypatch, t0, [datetime(2026, 12, 19, 0, tzinfo=timezone.utc)])
    more = []
    assert cli.cmd_pregame(None, logging.getLogger("t"), "r", 30, 320, sleep=sleep, clock=lambda: now[0],
                           more=lambda: more.append(1)) == 0
    assert not calls and not sleeps and not more


def test_pregame_started_in_the_morning_waits_and_hands_over_until_tonight(monkeypatch):
    import logging
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 12, 18, 14, tzinfo=timezone.utc)
    cli, now, calls, sleeps, sleep = _pregame(monkeypatch, t0, [datetime(2026, 12, 19, 0, tzinfo=timezone.utc)])
    more = []
    assert cli.cmd_pregame(None, logging.getLogger("t"), "r", 30, 320, sleep=sleep, clock=lambda: now[0],
                           more=lambda: more.append(1)) == 0
    assert not calls and not sleeps and more == [1]                  # 8 hours to wait: the next run waits on
