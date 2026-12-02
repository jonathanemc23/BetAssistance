# EV Engine, stage 1: odds typed by hand

Date: 2026-12-02. Status: built and tested. Phase 2 (EV Engine) starts
here, with no data provider and no cost.

## What was built

On a player's screen, next to the line, the user can type the decimal odds
of either side (or both), from any bookmaker. The server
(`GET /api/nba/games/{g}/players/{p}/line?...&overOdds=1.90&underOdds=1.90`)
answers, per side:

- **Implied chance**: 1 / odds. With both sides typed, the bookmaker's
  margin (1/over + 1/under - 1) is taken out ("fair" chance).
- **Edge**: the model's chance minus the odds' (fair) chance.
- **EV per 1 unit**: P(win) × (odds - 1) - P(lose), if he plays. A push
  and a void (he doesn't play) return the stake, so they count as 0.
- **EV with past results**: the same, using how often Over actually came
  true in the backtest when the model gave about this probability, where
  the backtest has that bin. Above 60% this is lower than the model's own
  EV, since those probabilities ran 2 to 3 points high.

The screen says that EV is what 1 unit would earn on average *if the
model's chance is right*, that it has not been shown yet that the model
beats bookmakers' odds, and that it is not a recommendation.

Nothing stores the odds, sizes a stake, or touches the bankroll.

## Why EV alone is not evidence

A positive EV here means the model disagrees with the bookmaker. Whether
the model or the bookmaker is right can only be measured on past games
with the odds that were offered then (stage 3). Until then, the screens
make no claim of an edge.

## Tests

- Server: EV, implied chance, margin and edge (unit tests); the line call
  with both, one or no odds, invalid odds refused, and EV with past
  results where the backtest has the bin. 30 tests pass.
- App: typed odds (comma or dot), EV and edge shown, invalid odds refused,
  Spanish at phone width. 204 tests pass; `flutter analyze` clean.

## Next

- Stage 2: real bookmaker prop lines and odds loaded daily, which needs a
  provider (decision pending).
- Stage 3: backtest against the market: on past games, did the model's
  edge win against the odds offered, with intervals.
- Stage 4: a screen of props with an edge, shown only with stage 3's
  evidence beside it.
