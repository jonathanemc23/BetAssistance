# Stage 5 report: read-only server endpoints

Date: 2026-12-01. Status: built and tested. No critical errors.

## What was built

The Spring Boot server (`backend/`) reads what the engine writes in the
`nba` schema and serves it to the app under `/api/nba/*`, for signed-in
users like the rest of `/api`. It only reads: no endpoint writes, places
or logs a bet, and nothing touches bets, stakes, units or the bankroll.

| Call | For the screen |
| --- | --- |
| `GET /api/nba/games?hours=48` | Upcoming games (from 4 hours ago, so games on now stay), how many players are predicted, when the data was last updated |
| `GET /api/nba/games/{gameId}` | A game: each team's players, most expected minutes first, with mean, median and 10-90% range per market and their availability report; players reported out are listed without numbers |
| `GET /api/nba/games/{gameId}/players/{playerId}` | A player: the whole distribution per market, the features behind it, data quality, the model (family, version, trained to), and his last 10 games |
| `GET /api/nba/games/{gameId}/players/{playerId}/line?market=&line=` | Over/Under/Push for a line the user types |
| `GET /api/nba/models` | The production model per market and how it did in the walk-forward backtest |

Code: `backend/src/main/java/app/banktrack/community/nba/`
(`NbaController`, `NbaService`, `Probabilities`).

## Rules kept

- **Same math as the engine.** Over is X > line, Under is X < line, Push
  is X = line, only possible on an integer line; minutes never push. The
  engine trims tails below 1e-4 from the stored probabilities, so the
  server rescales them to add up to 1.
- **The latest prediction only, made before tip-off.** Predictions are
  insert-only; the server takes the newest per player and market (and the
  newest availability report per player).
- **"If he plays".** Every distribution is conditional on playing; P(plays)
  comes beside it (1 unless a report says questionable).
- **Honest about calibration.** A typed line returns, when the backtest
  has it, how often Over actually came true when the model gave about that
  probability (e.g. said 64%, happened 61%). When P(Over) is above 60%, the
  answer carries `caution: over_above_60`, because the backtest found those
  2 to 3 points too high. P(Over) below 40% held, so a likely Under gets no
  caution.
- Every response for the screens carries a note: measures of prediction
  quality only; there are no betting odds here, so nothing says whether
  any bet is profitable.

## Engine changes

- The daily predictions mark their model as `production` in `nba.models`
  (the previous production version of that market becomes `retired`), so
  the server knows which model each market uses.
- The backtest also stores the calibration of P(Over) by bin (predicted
  and observed), which the models screen and the line answer show. The
  backtest already in Supabase predates this; the next backtest run fills
  them in.

## Tests

- Server: 11 new tests (29 in all pass). Over/Under/Push on half and
  integer lines, trimmed tails, minutes; each endpoint on H2 and, run
  separately, on Postgres 16; sign-in required; unknown game, player or
  market refused.
- Engine: 66 pass, with checks that the production status and the
  calibration bins are stored.
- End to end: the server ran against a database the engine's own
  prediction run had filled, and returned games, players, distributions
  and lines from those rows.

## Next

- Stage 6: the NBA Intelligence screens in the app on top of these calls.
- Availability is still entered directly in the database; an entry form
  (and who may use it) is a decision for later.
