# EV Engine, stage 3: the model against bookmakers' closing lines

Date: 2026-12-02. Status: done. Full run on the real database (backtest run
`market-backtest-643c79d076bb`), from October 2023 (2022-23 only trains)
to 2 December 2026.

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

## Result on every season (real database)

Loaded: 409,751 lines of 4,598 games (2 games not matched). Scored:
247,667 lines, 122,433 player props, 3,277 games.

| market | lines | Brier model | Brier market | model - market (95%) |
| --- | --- | --- | --- | --- |
| all | 247,667 | 0.2572 | 0.2469 | +0.0103 (+0.0090 to +0.0118) |
| points | 88,813 | 0.2620 | 0.2491 | +0.0129 (+0.0110 to +0.0150) |
| rebounds | 87,891 | 0.2539 | 0.2464 | +0.0075 (+0.0058 to +0.0094) |
| assists | 70,963 | 0.2554 | 0.2449 | +0.0106 (+0.0085 to +0.0122) |

| bets where model EV was above | bets | hit rate | model's mean EV | real ROI (95%) |
| --- | --- | --- | --- | --- |
| 0% | 183,262 | 51.9% | +17.1% | -2.6% (-3.4% to -1.9%) |
| 5% | 140,283 | 52.1% | +21.6% | -1.9% (-2.8% to -1.0%) |
| 10% | 104,028 | 52.4% | +26.6% | -0.9% (-2.1% to +0.1%) |

By market at EV above 10%: points -1.4% (-2.8% to +0.1%), rebounds +0.5%
(-1.3% to +2.2%), assists -2.0% (-3.9% to +0.1%).

By book (EV above 5%): BetMGM +2.4% (+0.5% to +4.7%), DraftKings -2.5%,
ESPN BET -2.9%, FanDuel -4.1%, Caesars -4.2%, Pinnacle -4.2%.

By season (EV above 5%): 2023-24 -2.1%, 2024-25 -2.8%, 2025-26 -5.4%,
2026-27 so far +2.5% (+0.1% to +4.9%; lines two minutes before tip-off,
Brier equal to the market's).

Reading: the market is more accurate overall, and betting the model's
positive EV loses. Two slices come out positive, BetMGM and this season,
but 10 slices were looked at, so one or two crossing zero is expected by
chance; neither is evidence of an edge. They are worth following forward
with the daily odds, not acting on.

## First result (copy of the data, 2025-01-01 to 2026-03-17)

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

## The model that also reads the market

A logistic regression on top of the model, walk-forward over the lines
(trained only on lines of earlier windows): the market's chance, the
model's chance, the model's mean and the player's last-10 average against
the line, and this book's line and chance against the other books'.

First run: +14.5% per unit at EV above 5%. Too good, and it was bad data:
- A rule with no model ("bet the line 1+ point away from the other books'")
  made +21.7%, +42% at BetMGM. BetMGM's 2026-27 lines include impossible
  values (Rudy Gobert at 20.5 points where four books had 10.5; Stephon
  Castle at 1.5 where the rest had 17.5); its outlier lines "won" 83%.
- Captures from March and April 2026 with no reliable clock may have been
  taken after tip-off.

Fixes: the import skips rows whose quote time can't be known and whole-number
lines with no known push rule; the backtest leaves out a line more than 2
points and 25% from the median of 3+ books (9,608 lines), and prints the
no-model rule as a check (it should lose about the margin).

Clean run, BetMGM left out (147,729 lines; the no-model rule now loses
-3.2%, as it should):

| | lines or bets | Brier (market 0.2471) or ROI (95%) |
| --- | --- | --- |
| Accuracy | 147,729 lines | 0.2466, difference -0.0004 (-0.0006 to -0.0002) |
| EV above 0% | 19,367 bets | +1.0% (-0.7% to +2.6%) |
| EV above 5% | 1,575 bets | +5.3% (+0.5% to +10.4%) |
| EV above 5%, 2026-27 only (lines two minutes before tip-off) | 738 bets | -1.1% (-7.2% to +4.8%) |
| EV above 5%, archive (2023-24 to 2025-26) | 837 bets | +10.9% (+3.8% to +18.6%) |

Reading: reading the market makes the model as accurate as the market and a
little better (the interval of the Brier difference stays below zero), which
the model alone was not. Its bets above 5% EV are few (about 1.5 a day) and
come out positive overall, but not on the cleanest, best-timed lines
(2026-27), and the archive's quote times are unknown. A possible small edge,
not a demonstrated one: it has to be followed forward with our own daily
odds before any claim.
