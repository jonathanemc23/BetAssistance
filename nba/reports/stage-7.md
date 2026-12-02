# Stage 7 report: acceptance review

Date: 2026-12-02. Status: phase 1 of NBA Intelligence is built, tested and
running daily. This report checks each requirement agreed at the start
against what was built, and lists what is not done or not proven.

## Requirements

| Requirement | Met | Evidence |
| --- | --- | --- |
| Statistical engine for NBA player props: minutes, points, rebounds, assists | Yes | `nba_engine/` stages 1-4; daily run on 2026-12-02: 4 games, 94 players, 376 predictions |
| Probability distributions, not single numbers | Yes | Minutes as 40 quantiles; counts as negative binomials mixed over minutes (`dists.py`); stored whole in `nba.predictions` |
| Over/Under/Push for a line entered by hand | Yes | Same rule in engine (`dists.over_under_push`), server (`Probabilities`) and screen; Push only on an integer line; tests in all three |
| Strict time-ordered validation | Yes | Features joined only from games final before tip-off, 0 rows with later information (stage 2); walk-forward backtest retrained every 30 days on games before each window (stage 3-4); the prediction run stops if any feature uses information from tip-off or later |
| Four screens | Yes | Games, Game, Player with line check, How the models did (stage 6), English and Spanish |
| Small reviewable stages, each with tests and a report | Yes | Stages 0-7 in PRs #54 to #67, reviewed and merged one at a time, reports in this folder; tests: engine 66, server 29, app 204 |
| No critical errors before moving on | Yes | Each stage merged with CI green; failures along the way were fixed in their own PR (ESPN athletes without id, #60-#61) |
| Bankroll, bet logging, units, stakes, results and financial stats untouched | Yes | The NBA commits change no file under `lib/` except `nba_api.dart`, `nba_screens.dart`, the Bet Tools entry, `main.dart` (passing the account) and translations; the engine writes only schema `nba` |
| No automatic bet buttons | Yes | Screens only read; no button logs, places or sizes a bet |
| No autonomous agents, EV engine, parlays or automatic recommendations | Yes | Fixed statistical models; no odds are read, no value is computed, nothing is picked for the user |
| No claim of profitability without evidence | Yes | Every screen and report says there are no odds here, so nothing says whether a bet is worth it |
| Never use future information in historical predictions | Yes | See time-ordered validation; predictions are insert-only with `as_of` before tip-off and the availability report they used |

## How good the predictions are

Walk-forward backtest, 2023-10-01 to 2026-12-01, 89,768 player games per
market (stage 4):

| Market | Model | Typical miss (MAE) | Better than the player's own averages |
| --- | --- | --- | --- |
| Minutes | Poisson + LightGBM blend | 4.83 min | Yes, clearly |
| Points | LightGBM | 4.54 pts | Yes, clearly |
| Rebounds | Poisson + LightGBM blend | 1.88 reb | Yes, clearly |
| Assists | LightGBM | 1.33 ast | Yes, clearly |

P(Over) holds within about 1 point between 35% and 65%. Above 60% it is
2 to 3 points too high on average; the screens say so whenever P(Over) is
above 60%, and show how often Over came true at that probability.

## Not done, or not proven

- **Data licence.** ESPN's feed has no licence for commercial use. It is
  fine for development and analysis; before predictions are sold (for
  tokens or otherwise), a licensed provider must replace it behind
  `Provider`. This is the main blocker to a paid feature.
- **Availability is entered by hand** in the database (README,
  Operating). There is no form in the app and no news feed; the default
  chance of playing for "questionable" (50%) is not calibrated yet.
- **Calibration above 60%** is still 2 to 3 points high (flagged, not
  fixed). A second calibration step fitted on past walk-forward forecasts
  is the next idea.
- **The server endpoints were tested** on H2, on Postgres 16 and end to end
  against rows the engine wrote, but not yet called from a signed-in phone
  against the deployed server.
- **The existing "NBA pro tip"** in the Stake builder (`logic/nba_stake.dart`)
  still picks its lines at random among team leaders; it does not use this
  engine.
- **Not in phase 1, as agreed:** 3-pointers made, steals and blocks;
  correlations between markets; odds and expected value.

## Changed in this stage

- The prediction run also runs at 22:00 UTC, before the evening games, so
  availability reports entered during the day reach the predictions; a
  prediction is only made again when a newer report exists.
- `nba/README.md`: an Operating section (runs, backtest, entering
  availability).
