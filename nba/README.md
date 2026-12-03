# NBA Intelligence engine

The statistics engine behind ProBets' NBA Intelligence section: it projects
minutes, points, rebounds and assists for NBA players as probability
distributions, answers Over/Under for a line typed by hand, and measures
itself with time-ordered backtests.

It predicts and measures only. It never reads or changes the bankroll, bets,
units or stakes (those stay in the app, `lib/data/`).

Plan and design: the Phase 1 audit doc in the project; this file tracks what
is built.

## Layout

| Path | What it does |
| --- | --- |
| `nba_engine/providers/base.py` | The types every data provider returns (`Game`, `BoxScore`, `PlayerLine`, `TeamLine`) and the `Provider` interface |
| `nba_engine/providers/espn.py` | ESPN's public JSON feed (scoreboard + game summary) |
| `nba_engine/ids.py` | Our own team, player and game ids; providers' ids are only links to them (`nba.external_ids`) |
| `nba_engine/availability.py` | Hand-entered availability (available, questionable, out, restricted) and how it changes the minutes projection |
| `nba_engine/http.py` | GET with a pause between requests and retries with backoff |
| `nba_engine/config.py` | Settings from environment variables |
| `nba_engine/db.py` | Connection to the server's Postgres, schema `nba` |
| `nba_engine/store.py` | Writes games, players, box scores and raw responses (compressed) into schema `nba`, under our own ids; every write can be repeated |
| `nba_engine/validate.py` | Checks each box score before it is stored: impossible stats, odd minutes, totals that don't add up, duplicates |
| `nba_engine/ingest.py` | Loads days: the historical load (resumable) and the daily update |
| `nba_engine/report.py` | What the database holds, by season, and the problems found |
| `nba_engine/features.py` | Features for one player before one game (form, season, rest, opponent, pace), built only from games final before tip-off |
| `nba_engine/feature_report.py` | The features report: coverage, the time check, and whether the features carry signal |
| `nba_engine/dists.py` | Distributions: negative binomials mixed over a minutes grid, Over/Under/Push for a line, scores (CRPS), calibration |
| `nba_engine/models.py` | The model families: `baseline` (the player's own averages), `ridge`, `glm` (Poisson regression), `gbm` (LightGBM) and `blend` (glm + gbm), with a shared spread, stacking and calibration |
| `nba_engine/predict.py` | Daily predictions for the next games: rotation players, availability reports applied, stored insert-only in `nba.predictions` |
| `nba_engine/backtest.py` | Walk-forward backtests by date: error, calibration, 10-90% coverage, Over/Under and Push, with intervals from a bootstrap by date |
| `nba_engine/odds.py` | Bookmakers' prop odds for the next games from PropLine, snapshot insert-only in `nba.odds_snapshots` |
| `nba_engine/owls.py` | Historical closing lines from an Owls Insight download (Parquet files), into `nba.odds_snapshots` |
| `nba_engine/market.py` | Backtest against the market: the production models scored at the lines books offered, against the books' own chances, and the return of betting where the model's EV was positive |
| `nba_engine/cli.py` | `python -m nba_engine check`, `fetch`, `ingest`, `backfill`, `report`, `features`, `backtest`, `predict`, `odds`, `owls-import`, `market-backtest` |
| `tests/` | Unit tests, with real ESPN responses in `tests/fixtures/` |

The database schema is `backend/src/main/resources/db/migration/V4__nba.sql`
(and `V5__nba_raw_encoding.sql`, `V6__nba_odds.sql`), run by the server's Flyway on deploy. The
engine never creates tables.

## Running

```sh
cd nba
pip install -r requirements-dev.txt
python -m pytest -q
python -m nba_engine fetch --date 2025-11-20      # read a day from ESPN, no writes
export DATABASE_URL=postgresql://...
python -m nba_engine check
python -m nba_engine ingest                       # yesterday and today (US Eastern)
python -m nba_engine backfill [--max-days 200]    # from NBA_FIRST_SEASON; resumes where it stopped
python -m nba_engine backfill --from 2025-01-10 --to 2025-01-12 --force   # load some days again
python -m nba_engine report
python -m nba_engine features [--out features.csv.gz]   # build and check the features
python -m nba_engine backtest [--from 2023-10-01] [--to D] [--no-store]   # walk-forward, every family
python -m nba_engine predict [--hours 36]                 # distributions for the next games
python -m nba_engine odds [--hours 36]                    # bookmakers' odds (PROPLINE_API_KEY)
python -m nba_engine owls-import path/to/owls-download    # historical closing lines
python -m nba_engine market-backtest [--from D] [--to D] [--no-store]   # the model against those lines
```

Database tests (`tests/test_ingest.py`) run when `TEST_DATABASE_URL` points
at a Postgres with the server's migrations; they empty schema `nba` first.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | none | Postgres (Neon's `postgresql://...` or the JDBC form) |
| `NBA_PROVIDER` | `espn` | Data provider |
| `NBA_FIRST_SEASON` | `2023` | First season loaded (named by the year it ends: 2023 = 2022-23) |
| `NBA_REQUEST_PAUSE` | `0.5` | Seconds between provider requests |
| `NBA_LOG_LEVEL` | `INFO` | Log level |

CI: `.github/workflows/nba.yml` runs the server migrations on a real
Postgres, the tests, `check`, and a short live load (three days, loaded
twice to show nothing changes the second time).

Data runs: `.github/workflows/nba-data.yml` runs the daily update and the
predictions at 11:00 UTC and again at 22:00 UTC (before the evening games)
against the real database, and the historical load, the report, the
features or the backtest when started by hand (Actions → NBA data → Run
workflow). The daily run also keeps the free Supabase project from pausing.

## Operating

| Task | How |
| --- | --- |
| Daily results and predictions | Automatic, 11:00 and 22:00 UTC. By hand: Run workflow, mode `daily` |
| Backtest (after a model change) | Run workflow, mode `backtest`, families `baseline,gbm,blend` (about 30 minutes); then update `predict.PRODUCTION` to the winners if they changed |
| Load past days again | Run workflow, mode `backfill`, with `from` and `to` |
| What the database holds | Run workflow, mode `report` |
| A player's availability | Insert a report (below); the next prediction run uses it |
| Bookmakers' odds | Automatic with the daily run when the secret `PROPLINE_API_KEY` is set |
| Historical closing lines (Owls) | Secret `OWLS_URLS` = the download links (urls.txt), then Run workflow, mode `owls-import`. Can be run again: unchanged lines are not stored twice |
| Model against the market | Run workflow, mode `market-backtest` (after loading lines or changing a model) |

Availability is entered by hand for now, insert-only (the newest report
for a player and game stands):

```sql
insert into nba.player_availability (player_id, game_id, status, minutes_cap, play_probability, note, source, reported_at)
values ('p_xxxxxxxxxx', 'g_20261202_lal_bos', 'questionable', null, 0.6, 'ankle', 'manual', now());
-- status: available, questionable (play_probability optional, default 0.5), out, restricted (minutes_cap)
```

Player and game ids: `select player_id, name from nba.players where name ilike '%james%'` and
`select game_id, tipoff_at from nba.games where tipoff_at::date = current_date`.

## Data rules

- Missing is not zero: a stat the provider didn't report is `None`/`null`.
  A player who didn't play has `did_not_play` and no stats.
- Every stored row records when it was fetched (`fetched_at`) and when the
  information existed (`available_at`, a game's final whistle), so backtests
  only use what was known before each game.
- Raw provider responses are kept in `nba.raw_payloads`, gzip-compressed:
  a scoreboard whole, a game summary's `header`, `boxscore` and `gameInfo`
  sections as sent (the rest, plays and news, is most of the size and isn't
  read). About 8 KB a game, so the whole history fits the free 500 MB.
- A game's rows become available at its final whistle: when we saw it
  final, or for a game loaded later, tip-off + 4 hours (the safe side).
- Problems are flagged, never fixed or dropped: `player_games.flags` and
  `nba.import_log`. Models leave flagged rows out.
- Teams, players and games carry our own ids. Each provider's ids live in
  `nba.external_ids`, so a new provider adds links; models never see a
  provider id.
- Availability reports are insert-only; a prediction uses the latest report
  made before it and stores which one (`availability_id`, `play_probability`).
- Predictions are insert-only, with model name and version, so any past
  prediction can be reproduced.
- Features use only games final strictly before tip-off. History is joined
  to a row in one place (`features._asof`), and a test changes every later
  game and checks that no earlier feature moves. Historical features are
  computed when needed (seconds), not stored: they come from the stored
  games, and storing them would take most of the free database.

## Data source and licence

Phase 1 uses ESPN's public JSON feed: free, no key, seasons back to at least
2022-23, with minutes, starters and did-not-play reasons. It has no published
licence and ESPN's terms don't allow commercial use, so it is for
development and analysis only. Before projections are sold (for tokens or
otherwise) a licensed provider replaces it behind `Provider`; nothing else in
the engine changes.

## Stages

| Stage | Status |
| --- | --- |
| 0. Package, settings, logs, ESPN provider, own ids, availability, schema `nba`, CI ([report](reports/stage-0.md)) | Done |
| 1. Historical load and daily update, validation, import log ([report](reports/stage-1.md)) | Done |
| 2. Features (windows, rates, rest, opponent) with time cut-off ([report](reports/stage-2.md)) | Done |
| 3. Minutes, points, rebounds and assists as distributions, Over/Under/Push, walk-forward backtest ([report](reports/stage-3.md)) | Done |
| 4. Model families per market, calibration, daily predictions ([report](reports/stage-4.md)) | Done |
| 5. Server endpoints `/api/nba/*`, read-only ([report](reports/stage-5.md)) | Done |
| 6. NBA Intelligence screens in the app ([report](reports/stage-6.md)) | Done |
| 7. Documentation and acceptance review ([report](reports/stage-7.md)) | Done |

Phase 2, EV Engine:

| Stage | Status |
| --- | --- |
| 1. Odds typed by hand: implied chance, margin, edge, EV per unit ([report](reports/ev-stage-1.md)) | Done |
| 2. Bookmaker prop lines and odds loaded daily, PropLine ([report](reports/ev-stage-2.md)) | Done |
| 3. Backtest against the market: does the model beat the odds offered ([report](reports/ev-stage-3.md)) | Done |
| 4. The day's picks: the model that reads the market, min odds, parlays of 1 to 4, a graded record ([report](reports/ev-stage-4.md)) | Done |
