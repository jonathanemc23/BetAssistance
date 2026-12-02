# EV Engine, stage 3: the model against bookmakers' closing lines

Date: 2026-12-02. Status: built and tested; first result on a copy of the
data (January 2025 to March 2026). The full run on the real database, from
2022-23, follows once the historical lines are loaded there.

## Data

Laura bought a historical download from Owls Insight (149 Parquet files,
checksums verified). Its licence forbids passing the files on, so they are
never committed: `owls-import` reads them and stores the lines in
`nba.odds_snapshots` (source `owls`).

- Points, rebounds and assists closing lines, October 2022 to April 2026
  (DraftKings, Caesars, BetMGM, ESPN BET, FanDuel, Pinnacle) and October and
  November 2026 (lines about two minutes before tip-off).
- Only two-sided main lines of sportsbooks. Most archive rows don't say
  which rung is the main line: the most even two-sided rung is taken, and
  only if its fair chance is between 25% and 75%.
- Rows the provider flags as quoted after tip-off, filed under the wrong
  game, or naming a player two people share are left out.
- Matching: 1,561 of the 1,567 games in the copy's range matched (the 6
  left are the All-Star games and the last day of the copy). 162 player
  names out of about 60,000 lines did not match and were left out.

## Method

The same walk-forward as phase 1 (retrained every 30 days only on games
final before the window), with the production model of each market, scored
at the lines the books offered:

- Market's chance of Over: 1/over price with the margin taken out.
- Model's chance of Over among outcomes that are not a push.
- Betting: 1 unit on the side whose model EV is above a threshold, at that
  book's price; a push returns the stake. A void (did not play) is not
  scored.
- 95% intervals from a bootstrap of whole dates.

## Result (copy of the data, 2025-01-01 to 2026-03-17)

43,922 lines, 34,779 player props, 1,099 games.

| market | lines | Brier model | Brier market | model - market (95%) |
| --- | --- | --- | --- | --- |
| all | 43,922 | 0.2664 | 0.2460 | +0.0204 (+0.0168 to +0.0239) |
| points | 15,828 | 0.2732 | 0.2484 | +0.0248 (+0.0193 to +0.0299) |
| rebounds | 14,997 | 0.2632 | 0.2453 | +0.0179 (+0.0142 to +0.0214) |
| assists | 13,097 | 0.2619 | 0.2441 | +0.0178 (+0.0148 to +0.0210) |

| bets where model EV was above | bets | hit rate | model's mean EV | real ROI (95%) |
| --- | --- | --- | --- | --- |
| 0% | 33,779 | 50.4% | +20.2% | -5.3% (-6.7% to -4.0%) |
| 5% | 26,737 | 50.2% | +24.9% | -5.3% (-6.8% to -3.7%) |
| 10% | 20,889 | 49.9% | +29.8% | -5.2% (-7.0% to -3.5%) |

Every market, every book and both seasons lose, with intervals that stay
below zero. The average margin of the books was 7.1%.

**The model does not beat the market.** The bookmakers' chances are more
accurate than the model's, on every market. When the model disagrees with
the line, the line is usually right: where the model gave Over 12%, Over
came in 42% of the time (the books said 46%). Betting where the model shows
a positive EV lost about 5% per unit staked, close to what betting at
random against the margin loses. A larger EV threshold does not help.

Mixing the model into the market's chance (90% market, 10% model) changed
the Brier score by less than 0.001, so the model adds no information the
line doesn't already have.

Why: the books know what the model doesn't, mainly who is out or limited
that night and how the rotation changes. The model only sees past box
scores and the availability entered by hand.

## What this means for the app

- The EV shown on a player's screen (stage 1) is the model's opinion, not
  an edge. Stage 4 must not present props "with an edge" as opportunities;
  this evidence goes next to any EV shown.
- The model is still useful to explain a player's distribution, minutes and
  form, and the push chance at a line, which the market doesn't show.
- What could change the result: teammates' absences and lineups as
  features, and the line itself as an input. Each would be tested here
  again before any claim.

## Tests

- Engine: 77 pass. New: reading Owls rows (main rung, alternate and
  one-sided rungs, other markets, exchanges and flagged rows left out),
  matching to our games and box-score players, importing twice stores
  nothing new; the market backtest reads the last line before tip-off;
  chances, outcome and EV per line; bets on the better side with pushes
  returning the stake; Brier comparison with intervals.

## To do by hand

Add the repository secret `OWLS_URLS` with the content of urls.txt (the
download links, which carry a private token), then Actions > NBA data >
Run workflow, mode `owls-import`, and then mode `market-backtest` for the
result on every season.
