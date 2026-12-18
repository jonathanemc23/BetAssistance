"""Command line: python -m nba_engine <command>.

  check             settings, provider and database (schema nba) are reachable
  fetch --date D    read one day's games and box scores and print a summary
                    (no database writes)
  ingest [--date D] the daily update: yesterday and today (US Eastern), or one day
  backfill          the historical load from NBA_FIRST_SEASON (resumable:
                    [--from D] [--to D] [--max-days N] [--force])
  report            what the database holds, by season
  features          features for every stored player line, built only from
                    earlier games, and their report [--out file.csv.gz]
  backtest          walk-forward backtest of every model family
                    [--from D] [--to D] [--no-store]
  predict           distributions for the games in the next hours [--hours 36],
                    stored in nba.predictions
  injuries          the league's injury report for the next games (ESPN), as
                    availability reports in nba.player_availability
  odds              bookmakers' prop odds for the next games (PropLine,
                    PROPLINE_API_KEY), stored in nba.odds_snapshots
  picks             the day's candidate lines from the model that reads the
                    market, stored in nba.picks [--hours 36]
  pregame           until the last game of the night tips off: every 30 minutes,
                    the injury report, predictions, odds and picks again for
                    the games starting within 2 hours, so the pick of record
                    is made with confirmed lineups and the latest lines
                    [--every 30] [--max-minutes 320]
  owls-import DIR   historical closing lines from an Owls Insight download
                    (a folder of Parquet files), stored in nba.odds_snapshots
  market-backtest   walk-forward backtest of the production models against
                    the bookmakers' lines stored [--from D] [--to D] [--no-store]
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone

from . import __version__
from .config import Settings
from .http import PoliteGetter
from .log import new_run_id, setup
from .providers import make_provider


def _provider(s: Settings):
    return make_provider(s.provider, PoliteGetter(s.request_pause, s.request_timeout, s.request_retries))


def cmd_check(s: Settings, log) -> int:
    log.info("nba_engine %s, provider %s, first season %d", __version__, s.provider, s.first_season)
    ok = True
    try:
        games, _ = _provider(s).scoreboard(date.today() - timedelta(days=1))
        log.info("provider ok: %d games yesterday", len(games))
    except Exception as err:  # noqa: BLE001 - report any failure
        log.error("provider failed: %s", err)
        ok = False
    if not s.database_url:
        log.warning("DATABASE_URL not set: database not checked")
    else:
        from .db import connect, missing_columns, missing_tables
        try:
            with connect(s.database_url) as conn:
                missing = missing_tables(conn) + missing_columns(conn)
            if missing:
                log.error("schema nba is missing %s: deploy the server so Flyway runs its migrations", missing)
                ok = False
            else:
                log.info("database ok: schema nba complete")
        except Exception as err:  # noqa: BLE001
            log.error("database failed: %s", err)
            ok = False
    return 0 if ok else 1


def cmd_fetch(s: Settings, log, day: date) -> int:
    p = _provider(s)
    games, _ = p.scoreboard(day)
    log.info("%s: %d games", day, len(games))
    for g in games:
        line = f"{g.away.abbreviation} @ {g.home.abbreviation} {g.status}"
        if g.status == "final":
            box, _ = p.box_score(g.source_id)
            played = sum(1 for pl in box.players if not pl.did_not_play)
            line += f" {g.away_score}-{g.home_score}, {played} players played, {len(box.players) - played} DNP"
        print(line)
    return 0


def _need_db(s: Settings, log) -> bool:
    if not s.database_url:
        log.error("DATABASE_URL is not set")
        return False
    return True


def _today_eastern() -> date:
    from .ids import EASTERN
    return datetime.now(timezone.utc).astimezone(EASTERN).date()


def _print_results(results) -> None:
    from .ingest import summarize
    if results:
        print(summarize(results, results[0].day, results[-1].day))


def cmd_ingest(s: Settings, log, run_id: str, day: date | None) -> int:
    if not _need_db(s, log):
        return 1
    from .db import connect
    from .ingest import ingest_range
    today = _today_eastern()
    start, end = (day, day) if day else (today - timedelta(days=1), today)
    results = ingest_range(_provider(s), lambda: connect(s.database_url), start, end, run_id)
    _print_results(results)
    # Data problems go to nba.import_log (see report); only a failed run fails the job.
    return 0


def cmd_backfill(s: Settings, log, run_id: str, start: date | None, end: date | None, max_days: int | None,
                 force: bool) -> int:
    if not _need_db(s, log):
        return 1
    from .db import connect
    from .ingest import ingest_range, season_days
    resume = start is None and not force
    start = start or season_days(s.first_season)[0]
    end = end or _today_eastern() - timedelta(days=1)
    if resume:
        # Without --from: start from the last day a historical load finished,
        # which is loaded again (cheap: stored games are skipped).
        from .ingest import backfill_resume_day
        with connect(s.database_url) as conn:
            last = backfill_resume_day(conn)
        if last and start < last <= end:
            log.info("resuming at %s (loaded up to there)", last)
            start = last
    results = ingest_range(_provider(s), lambda: connect(s.database_url), start, end, run_id, force, max_days,
                           kind="backfill")
    _print_results(results)
    # Errors are data problems, logged in nba.import_log and shown by report; the load itself went through.
    return 0


def cmd_report(s: Settings, log) -> int:
    if not _need_db(s, log):
        return 1
    from .db import connect
    from .report import render
    with connect(s.database_url) as conn:
        print(render(conn))
    return 0


def cmd_features(s: Settings, log, out: str | None) -> int:
    if not _need_db(s, log):
        return 1
    from . import features as F
    from .db import connect
    from .feature_report import leaks, render
    with connect(s.database_url) as conn:
        games, pg, tg = F.load(conn)
    x = F.build(games, pg, tg)
    print(render(x, F.labels(pg)))
    if out:
        x.to_csv(out, index=False)
        log.info("wrote %d rows to %s", len(x), out)
    # Information from tip-off or later is a critical error: stop here.
    return 1 if leaks(x) else 0


def cmd_backtest(s: Settings, log, run_id: str, start: date | None, end: date | None, keep: bool,
                 families: list[str] | None = None) -> int:
    if not _need_db(s, log):
        return 1
    from . import backtest as B
    from . import features as F
    from .db import connect
    from .feature_report import leaks
    with connect(s.database_url) as conn:
        games, pg, tg = F.load(conn)
    x = F.build(games, pg, tg)
    if leaks(x):
        log.error("features use information from tip-off or later: not backtesting")
        return 1
    d = B.dataset(x, F.labels(pg))
    # Default: from the second season loaded (the first only trains).
    start = start or date(s.first_season, 10, 1)
    end = end or _today_eastern()
    t0, t1 = B.utc(start), B.utc(end)
    res, models, trained_to = B.walk_forward(d, t0, t1, families=tuple(families or B.ALL_FAMILIES), log=log)
    print(B.render(res, models, t0, t1))
    if keep:
        with connect(s.database_url) as conn:
            conn.autocommit = True
            B.store(conn, run_id, res, models, t0, t1, trained_to, datetime.now(timezone.utc))
        log.info("stored as backtest runs %s-*", run_id)
    return 0


def cmd_picks(s: Settings, log, run_id: str, hours: int, dry: bool = False) -> int:
    if not _need_db(s, log):
        return 1
    from .db import connect
    from .picks import run
    with connect(s.database_url) as conn:
        conn.autocommit = True
        summary = run(conn, datetime.now(timezone.utc), run_id, hours, dry=dry)
    log.info("picks %s", summary)
    print(summary)
    return 0


def cmd_owls_import(s: Settings, log, run_id: str, folder: str) -> int:
    if not _need_db(s, log):
        return 1
    from pathlib import Path
    from .db import connect
    from .owls import run
    with connect(s.database_url) as conn:
        conn.autocommit = True
        summary = run(conn, Path(folder), run_id)
    log.info("owls %s", summary)
    print(summary)
    return 0 if summary["games"] else 1


def cmd_market_backtest(s: Settings, log, run_id: str, start: date | None, end: date | None, keep: bool,
                        exclude: list[str] | None = None) -> int:
    if not _need_db(s, log):
        return 1
    from . import backtest as B
    from . import features as F
    from . import market as M
    from .db import connect
    from .feature_report import leaks
    with connect(s.database_url) as conn:
        lines = M.closing_lines(conn)
        games, pg, tg = F.load(conn)
    if lines.empty:
        log.error("no bookmakers' lines stored: nothing to test")
        return 1
    if exclude:
        lines = lines[~lines["book"].isin(exclude)].reset_index(drop=True)
        print(f"Books left out: {', '.join(exclude)}.\n")
    lines, dropped = M.clean(lines)
    log.info("%d lines left out: far from every other book's (data errors)", dropped)
    print(f"{dropped} lines left out as data errors (far from every other book's line for the same prop).\n")
    x = F.build(games, pg, tg)
    if leaks(x):
        log.error("features use information from tip-off or later: not backtesting")
        return 1
    d = B.dataset(x, F.labels(pg))
    start = start or date(s.first_season, 10, 1)
    end = end or _today_eastern()
    t0, t1 = B.utc(start), B.utc(end)
    r = M.walk_forward(d, lines, t0, t1, log=log)
    if r.empty:
        log.error("no line matched a scored game")
        return 1
    print(M.render(r, t0, t1))
    # The model that also reads the market, on the same lines (walk-forward over the lines).
    st = M.stacked(r, log=log)
    if len(st):
        base = r.loc[st.index]
        print("\n\n" + M.render(base, t0, t1, "Same lines, model alone (for comparison)"))
        print("\n\n" + M.render(st, t0, t1, "Model that also reads the market"))
        print("\n\nWhere the return of the model that reads the market comes from:\n")
        print(M.diagnose(r, log=log))
    if keep:
        with connect(s.database_url) as conn:
            conn.autocommit = True
            M.store(conn, run_id, r, t0, t1, datetime.now(timezone.utc))
            if len(st):
                M.store(conn, f"{run_id}-stacked", st, t0, t1, datetime.now(timezone.utc), name="market-stacked")
                ver = M.store_stacker(conn, M.fit_stacker(r), datetime.now(timezone.utc))
                log.info("stacker %s fitted on every scored line, now used by the daily picks", ver)
        log.info("stored as backtest runs %s and %s-stacked", run_id, run_id)
    return 0


def cmd_predict(s: Settings, log, run_id: str, hours: int) -> int:
    if not _need_db(s, log):
        return 1
    from .db import connect
    from .predict import run
    with connect(s.database_url) as conn:
        conn.autocommit = True
        print(run(conn, datetime.now(timezone.utc), run_id, hours, log))
    return 0


def cmd_injuries(s: Settings, log, run_id: str, hours: int) -> int:
    """The league's injury report for the next games (ESPN), as availability reports."""
    if not _need_db(s, log):
        return 1
    from .db import connect
    from .http import PoliteGetter
    from .injuries import run
    get = PoliteGetter(pause=s.request_pause, timeout=s.request_timeout, retries=2)
    with connect(s.database_url) as conn:
        conn.autocommit = True
        summary = run(conn, get, datetime.now(timezone.utc), hours)
    log.info("injuries %s", summary)
    print(summary)
    return 0


def cmd_odds(s: Settings, log, run_id: str, hours: int) -> int:
    """Snapshot bookmakers' prop odds for the next games (PropLine; needs PROPLINE_API_KEY)."""
    import os
    key = os.environ.get("PROPLINE_API_KEY")
    if not key:
        log.warning("PROPLINE_API_KEY not set: no odds loaded")
        return 0
    if not _need_db(s, log):
        return 1
    from .db import connect
    from .http import PoliteGetter
    from .odds import PropLine, run
    get = PoliteGetter(pause=s.request_pause, timeout=s.request_timeout, retries=2)
    get.session.headers["X-API-Key"] = key
    with connect(s.database_url) as conn:
        conn.autocommit = True
        summary = run(conn, PropLine(get), datetime.now(timezone.utc), run_id, hours)
    log.info("odds %s", summary)
    print(summary)
    return 0


def _next_tipoffs(s: Settings, now: datetime, hours: int) -> list[datetime]:
    from .db import connect
    with connect(s.database_url) as conn:
        return [r[0] for r in conn.execute(
            "select tipoff_at from nba.games where tipoff_at > %s and tipoff_at <= %s order by tipoff_at",
            (now, now + timedelta(hours=hours))).fetchall()]


PREGAME_HOURS = 2


LAST_CALL_MINUTES = 10
# A night's games: those tipping off before the first 12:00 UTC (7-8 AM US Eastern) at least
# NIGHT_LEAD_HOURS after the run starts. A run that GitHub starts hours late, after the night's
# last game, finds none and ends; one started in the morning waits for tonight's.
NIGHT_LEAD_HOURS = 4


def _night_end(start: datetime) -> datetime:
    t = start + timedelta(hours=NIGHT_LEAD_HOURS)
    noon = t.replace(hour=12, minute=0, second=0, microsecond=0)
    return noon if noon > t else noon + timedelta(days=1)


def cmd_pregame(s: Settings, log, run_id: str, every: int, max_minutes: int, sleep=None, clock=None,
                more=None) -> int:
    """The injury report, predictions, odds and picks again for the games starting within
    PREGAME_HOURS: every `every` minutes, plus a last call LAST_CALL_MINUTES before each tip-off,
    until the night's last game has started. The pick of record is the last one before tip-off,
    so these rounds, after lineups are confirmed, are the ones graded. A failing step is logged
    and the next round tries again. Before the first game is near, the run sleeps.

    GitHub stops a job after 6 hours: past max_minutes the run stops and, if the night still has
    games to start, calls `more()` (the workflow starts another pregame run, which picks up where
    this one stopped)."""
    import time
    if not _need_db(s, log):
        return 1
    sleep = sleep or time.sleep
    clock = clock or (lambda: datetime.now(timezone.utc))
    start, rounds = clock(), 0
    end = _night_end(start)

    def tonight(now):
        return [t for t in _next_tipoffs(s, now, max((end - now).total_seconds() / 3600, 0)) if t < end]

    while True:
        now = clock()
        if not tonight(now):
            log.info("pregame: no game left to start tonight (before %s) after %d rounds", end, rounds)
            return 0
        if _next_tipoffs(s, now, PREGAME_HOURS):
            rounds += 1
            for name, step in (("injuries", cmd_injuries), ("predict", cmd_predict), ("odds", cmd_odds),
                               ("picks", cmd_picks)):
                try:
                    step(s, log, run_id, PREGAME_HOURS)
                except Exception:
                    log.exception("pregame round %d: %s failed", rounds, name)
        now = clock()
        tips = tonight(now)
        if not tips:
            log.info("pregame: no game left to start tonight (before %s) after %d rounds", end, rounds)
            return 0
        gap = timedelta(minutes=1)
        # The next round: in `every` minutes, or sooner for a game's last call; while no game is
        # within PREGAME_HOURS, not before the first one is.
        wake = min([now + timedelta(minutes=every)]
                   + [t - timedelta(minutes=LAST_CALL_MINUTES) for t in tips
                      if t - timedelta(minutes=LAST_CALL_MINUTES) > now + gap])
        wake = max(wake, min(tips) - timedelta(hours=PREGAME_HOURS))
        if wake - start > timedelta(minutes=max_minutes):
            log.info("pregame: stopping after %d rounds (time limit), %d games still to start", rounds, len(tips))
            if more:
                more()
            return 0
        sleep(max((wake - now).total_seconds(), 0))


def _start_another_pregame(log) -> None:
    """Tell the workflow to start another pregame run (GITHUB_OUTPUT more=true)."""
    import os
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write("more=true\n")
    log.info("pregame: another run asked for")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nba_engine")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    f = sub.add_parser("fetch")
    f.add_argument("--date", type=date.fromisoformat, default=date.today() - timedelta(days=1))
    i = sub.add_parser("ingest")
    i.add_argument("--date", type=date.fromisoformat)
    b = sub.add_parser("backfill")
    b.add_argument("--from", dest="start", type=date.fromisoformat)
    b.add_argument("--to", dest="end", type=date.fromisoformat)
    b.add_argument("--max-days", type=int)
    b.add_argument("--force", action="store_true", help="fetch box scores again even when stored")
    sub.add_parser("report")
    fe = sub.add_parser("features")
    fe.add_argument("--out", help="also write the features to this file (.csv or .csv.gz)")
    bt = sub.add_parser("backtest")
    bt.add_argument("--from", dest="start", type=date.fromisoformat)
    bt.add_argument("--to", dest="end", type=date.fromisoformat)
    bt.add_argument("--no-store", action="store_true", help="don't write models and metrics to the database")
    bt.add_argument("--families", type=lambda v: v.split(","), help="comma-separated, e.g. baseline,gbm,blend")
    inj = sub.add_parser("injuries")
    inj.add_argument("--hours", type=int, default=36, help="games starting within this many hours")
    od = sub.add_parser("odds")
    od.add_argument("--hours", type=int, default=36, help="games starting within this many hours")
    pk = sub.add_parser("picks")
    pk.add_argument("--hours", type=int, default=36, help="games starting within this many hours")
    pk.add_argument("--dry-run", action="store_true", help="print the check of the day's lines; store nothing")
    pg = sub.add_parser("pregame")
    pg.add_argument("--every", type=int, default=30, help="minutes between rounds")
    pg.add_argument("--max-minutes", type=int, default=320, help="stop after this many minutes")
    ow = sub.add_parser("owls-import")
    ow.add_argument("dir", help="folder with the downloaded Parquet files")
    mb = sub.add_parser("market-backtest")
    mb.add_argument("--from", dest="start", type=date.fromisoformat)
    mb.add_argument("--to", dest="end", type=date.fromisoformat)
    mb.add_argument("--no-store", action="store_true", help="don't write the metrics to the database")
    mb.add_argument("--exclude-books", type=lambda v: v.split(","), help="comma-separated, e.g. betmgm")
    pr = sub.add_parser("predict")
    pr.add_argument("--hours", type=int, default=36, help="games starting within this many hours")
    args = ap.parse_args(argv)
    s = Settings.from_env()
    log = setup(s.log_level)
    run_id = new_run_id(args.cmd)
    log.info("run %s", run_id)
    if args.cmd == "check":
        return cmd_check(s, log)
    if args.cmd == "ingest":
        return cmd_ingest(s, log, run_id, args.date)
    if args.cmd == "backfill":
        return cmd_backfill(s, log, run_id, args.start, args.end, args.max_days, args.force)
    if args.cmd == "report":
        return cmd_report(s, log)
    if args.cmd == "features":
        return cmd_features(s, log, args.out)
    if args.cmd == "odds":
        return cmd_odds(s, log, run_id, args.hours)
    if args.cmd == "predict":
        return cmd_predict(s, log, run_id, args.hours)
    if args.cmd == "injuries":
        return cmd_injuries(s, log, run_id, args.hours)
    if args.cmd == "picks":
        return cmd_picks(s, log, run_id, args.hours, args.dry_run)
    if args.cmd == "pregame":
        return cmd_pregame(s, log, run_id, args.every, args.max_minutes, more=lambda: _start_another_pregame(log))
    if args.cmd == "owls-import":
        return cmd_owls_import(s, log, run_id, args.dir)
    if args.cmd == "market-backtest":
        return cmd_market_backtest(s, log, run_id, args.start, args.end, not args.no_store, args.exclude_books)
    if args.cmd == "backtest":
        return cmd_backtest(s, log, run_id, args.start, args.end, not args.no_store, args.families)
    return cmd_fetch(s, log, args.date)


if __name__ == "__main__":
    sys.exit(main())
