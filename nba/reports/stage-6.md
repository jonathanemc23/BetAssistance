# Stage 6 report: NBA Intelligence screens in the app

Date: 2026-12-02. Status: built and tested. No critical errors.

## What was built

- `lib/data/nba_api.dart`: the app's client for `/api/nba/*`, signed in as
  the user's account. Errors come back in plain words (signed out, no
  connection, no prediction yet).
- `lib/ui/nba_screens.dart`: four screens, opened from **Bet Tools >
  NBA Intelligence** (shown when accounts are set up in the build):
  1. **Games**: the games in the next two days, with how many players are
     predicted and when results were last updated.
  2. **Game**: a tab per team; each player with expected minutes, points,
     rebounds and assists and the range they land in 8 times out of 10;
     availability (out, questionable with the chance he plays, minutes
     limit). Players reported out are listed without numbers.
  3. **Player**: one market at a time; expected, median and 8-in-10 range;
     a chart of how likely each result is; a line box that gives Over,
     Under and Push (Push only on an integer line), with how often Over
     came true on past games at that probability and a caution when
     P(Over) is above 60%; what the prediction is built on (the features,
     in words); model, data quality, and the last 10 games.
  4. **How the models did**: per market, the model, games tested, typical
     miss, results inside the 8-in-10 range, whether it clearly beats the
     player's own averages, the gap above 60%, and the calibration of
     P(Over) as bars (happened) against marks (said).
- Every screen says these are probabilities checked on past games, with
  no odds, so they don't say whether a bet is worth it, and that nothing
  there places or logs a bet. All of it in English and Spanish.

Nothing here writes: no bet buttons, no stakes, no bankroll, no
recommendations.

## Tests

- `test/nba_test.dart` (6 tests): the client reads the server's answers;
  errors in plain words; the walk from games to a game, a player and a
  typed line (half line, integer line with Push, invalid line); the models
  page; signed out in Spanish; every screen at phone width (360) in
  Spanish without overflow.
- Whole app: 204 tests pass; `flutter analyze` finds no issues.

## Not yet

- The calibration bars and the "on past games..." line need the backtest
  that stores calibration bins; it was started after stage 5 merged.
- The production model per market shows once the daily predictions have
  run with the stage 5 engine.
- Stage 7: documentation and acceptance review.
