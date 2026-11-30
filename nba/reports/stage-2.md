# Stage 2 report: features with a time cut-off

Date: 2026-11-30. Status: built and tested; checked on two real seasons
(2024-25 and 2025-26 to 15 March, loaded locally from ESPN). On the full
Supabase data it runs from Actions → NBA data → mode `features`.

## What was built

- `nba_engine/features.py`: for every player line (and, from stage 3, for
  upcoming games), 69 features built only from games whose final whistle
  came strictly before tip-off. Version `f1`.
- `nba_engine/feature_report.py` and the command `features`: coverage, the
  time check, and whether the features carry signal. It exits with an error
  if any row uses information from tip-off or later (a critical error).

### How the time cut-off is kept

Each kind of history (a player's games, a team's games, the league) is
turned into a table of "state after this game, known at its final
whistle". A row takes the latest state strictly before its tip-off
(`merge_asof`, exact matches excluded). That join is the only place history
reaches a row. `as_of`, the newest information used, is stored with each
row and is always before tip-off.

### The features

| Group | Features |
| --- | --- |
| Recent form | minutes, points, rebounds, assists over the last 5, 10 and 20 games played; minutes exponentially weighted (half-life 5 games) and their spread; points, rebounds and assists per minute over 10 and 20 games; share of starts in the last 10; last game's minutes and role |
| Season | this season's averages so far; last season's; a blend that leans on last season while few games are played (a prior worth 10 games) |
| Rest and schedule | days since his last game; team and opponent rest days and back-to-backs; team games in the last 7 days; team games he missed since his last game; team change since his last game; the team's game number |
| Opponent and pace | each team's pace (possessions per 48) and offensive and defensive ratings; points, rebounds and assists the opponent allows per 100 possessions; the same relative to the league so far; all blended with last season early on |
| The game | home, playoffs, play-in |

Rules: a game counts as history if he played, has minutes, and isn't
flagged impossible or duplicate. Missing is NaN, never zero; counts
(`games_played`, `season_games`, `team_season_games`) say how much history
stands behind the rest. Rolling windows run across seasons (with the days
since his last game beside them); season figures don't.

Historical features are computed when needed (4 seconds for two seasons),
not stored in `nba.features`: they come from the stored games, and storing
150,000 rows of 69 values would take most of the free database. The
features of each prediction will be stored with it (`predictions.features_json`).

## Tests

52 engine tests pass (11 against Postgres). Stage 2 adds 10, on a synthetic
league of two seasons with DNPs, back-to-backs, playoffs and a trade:

- **Future changes nothing earlier**: every game after a cut-off is
  rewritten (stats, DNPs, possessions, scores) and every feature before the
  cut-off must stay identical; the later rows must change, so the test can
  see a leak. Checked: making the join look forward fails 6 tests.
- `as_of` is before tip-off on every row.
- Averages, per-minute rates, season counts, rest and team changes match a
  direct count for 40 random rows.
- A new season starts from last season, not zero; the blend sits between.
- A player's first game has no history (NaN, not zero).
- Built from the database for every stored line, with no leak.

## Results on real data (2024-25 and 2025-26 to 15 March)

| | |
| --- | --- |
| Player lines | 61,591 (35,198 + 26,393) |
| With some earlier game | 97.0% and 99.2% |
| Information from tip-off or later | 0 rows |
| Missing, played rows with 5+ earlier games | 0% for form, season, rest, opponent and pace; 0.6% for missed team games (team changed) |

Simple averages used as predictors (played rows with 5+ earlier games;
mean absolute error, correlation in brackets). This is the bar stage 3's
models have to beat:

| Stat | Last 10 | Last 20 | Season blend | Exp. weighted |
| --- | --- | --- | --- | --- |
| Minutes | 5.13 (0.77) | 5.29 (0.76) | 5.39 (0.75) | 5.00 (0.78) |
| Points | 4.70 (0.72) | 4.69 (0.72) | 4.70 (0.72) | |
| Rebounds | 1.96 (0.66) | 1.95 (0.66) | 1.94 (0.66) | |
| Assists | 1.37 (0.70) | 1.36 (0.70) | 1.36 (0.70) | |

The context features move results the way basketball says they should
(actual minus the last-10 average):

- Opponent defence, weakest to strongest quarter of points allowed:
  points +0.54, +0.19, −0.12, −0.29 (strongest defence last). Game pace,
  slowest to fastest: −0.19, +0.04, +0.14, +0.32.
- Back from missing 3+ team games: −1.81 minutes (1,840 rows).
- Back-to-backs: bench players +1.73 minutes, starters −0.48: starters are
  rested or limited and the bench covers. On its own the feature reads
  +0.83 for everyone who played, a selection effect; the model sees it
  together with the role.

No critical errors.

## Next: stage 3

Baseline and probabilistic models per stat (minutes first, then points,
rebounds and assists given minutes), with distributions (Poisson, negative
binomial, empirical) and P(Over/Under/Push) for a line, trained and checked
with walk-forward backtests by date.
