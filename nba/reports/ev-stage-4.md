# EV Engine, stage 4: the day's picks

## What it does

Every daily run, after the bookmakers' lines are loaded, the engine reads each player prop of the
next 36 hours that has both a production prediction and odds, and writes one pick per prop to
`nba.picks`:

- **Chance** of the side, from the model that also reads the market (the "stacker" of stage 3,
  now saved in `nba.models` as `stacker`, status production, each time `market-backtest` runs).
- **Side and book** with the highest EV at that chance.
- **Min odds** = 1 / chance: below that price the line has no value. Any book works, since the
  line is what has to land.
- What the **model alone** said and what the **books** said (their average fair chance), and how
  many books priced it.

The table is insert-only. The pick of record for a prop is the latest one written **before tip-off**;
once the game is final it is graded against the box score: won, lost, push (the stat landed on the
line) or void (he didn't play).

## Screens

- **Picks of the day** (star in the NBA Intelligence bar): the lines, highest chance first, with min
  odds, the best price found, EV, model vs books. A filter shows only lines with EV > 0.
- **Parlay**: tick 1 to 4 lines. The bar shows the chance all land (the product of chances), the
  min total odds (1 / that) and the best total odds found. Lines from the same game or player
  move together, so the bar says the chance is only a rough guide then.
- **Record**: the graded picks of the last 7, 30, 90 or 365 days, by EV, by chance and by market
  (won-lost-push, hit rate, the chance given, return per unit at the odds found), beside the
  backtest's evidence.

Nothing places, sizes or logs a bet; the bankroll and bet log are untouched.

## Evidence, and what it does not show

From stage 3 (BetMGM left out, cleaned lines): the stacked model is a little more accurate than the
books (Brier difference -0.0004, 95% CI -0.0006 to -0.0002) and returned +5.3% (+0.5% to +10.4%) on
1,575 bets at EV above 5%. On the 2026-27 lines quoted just before tip-off it was -1.1% (-7.2% to
+4.8%). A return is not demonstrated; the record of these picks, saved before each game, is the
real test.

## Tests

- Engine: picks are written from the latest odds and prediction before tip-off, one per prop, with
  min odds = 1 / chance; no stacker means no picks. 80 passed.
- Server (`PicksApiTest`): the upcoming list order and fields, the pick of record (a newer pick
  replaces an older one, one written after tip-off doesn't count), grading won/lost/push/void, the
  evidence, bad ranges and signed-out calls refused.
- App: the client reads both endpoints, the parlay maths, the parlay limit of 4, started games can't
  be added, the record and its day ranges, Spanish and phone width. 206 passed, analyze clean.

## After merge

1. Run `market-backtest` with `exclude_books=betmgm` on main: it stores the production stacker.
2. The next daily run writes the picks.
