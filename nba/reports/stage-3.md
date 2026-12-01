# Stage 3 report: probabilistic models and walk-forward backtest

Date: 2026-12-01. Status: built and tested; backtested on all the data in
Supabase (2023-10-01 to 2026-11-30, about 90,000 player games per
market). No critical errors. It is a measure of prediction quality, not of
profit: there are no betting odds here.

## What was built

- `nba_engine/dists.py`: the distributions. Minutes as a grid of 40
  quantiles; points, rebounds and assists as negative binomials around
  rate × minutes, mixed over that grid (uncertain minutes widen the points
  distribution). Over/Under/Push for any line (Push only on an integer
  line), CRPS, and two calibrators.
- `nba_engine/models.py`: two models with the same structure.
  - `baseline`: the player's own averages (exponentially weighted minutes,
    per-minute rates over his last 20 games).
  - `gbm`: LightGBM on all 69 stage 2 features, for mean minutes and for
    points, rebounds and assists per minute.

  Both then go through the same steps, fitted on the last 20% of the
  training period with means trained on the first 80% (games the means
  never saw):

  1. Stacking: each mean is pulled back toward the player's last-10
     average as far as unseen games say (a model tends to overstate how
     far a player will move from his recent average). Without it P(Over)
     was overconfident (calibration error 0.037 for points; 0.015 with it).
  2. Spread: minutes errors by range of predicted minutes; a negative
     binomial size per stat.
  3. Calibration: predicted cumulative probabilities mapped to observed
     frequencies (isotonic), so P(Over) holds at any line.

  Everything is conditional on playing: whether he plays comes from the
  availability reports, and books usually void a prop when he doesn't.
- `nba_engine/backtest.py` and the `backtest` command: walk-forward by
  date, retraining every 30 days on games final before each window; scores
  played games with 5+ earlier games. Stored in `nba.models` (status
  `candidate`), `nba.backtest_runs` and `nba.backtest_metrics` (overall,
  by season, by role, and the gbm-minus-baseline differences with their
  intervals). The NBA data workflow has a `backtest` mode (23 minutes on
  all the data).

With no historical betting lines, Over/Under is scored at the player's
last-10 average rounded down + 0.5, a line near where a book would put
it. Differences between models have 95% intervals from a bootstrap that
resamples whole dates.

## Results (2023-10-01 to 2026-11-30, 89,768 player games)

Lower is better for every column except coverage (should be about 80%).

| Market | Model | MAE | CRPS | 10-90% coverage | Brier O/U | Log loss | Calibration error |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Minutes | baseline | 5.141 | 3.648 | 78.5% | 0.2418 | 0.6767 | 0.008 |
| Minutes | gbm | **4.830** | **3.442** | 78.7% | **0.2290** | **0.6495** | 0.015 |
| Points | baseline | 4.646 | 3.271 | 82.8% | 0.2427 | 0.6783 | 0.009 |
| Points | gbm | **4.543** | **3.204** | 82.7% | **0.2368** | **0.6657** | 0.013 |
| Rebounds | baseline | 1.912 | 1.324 | 88.1% | 0.2380 | 0.6687 | 0.004 |
| Rebounds | gbm | **1.878** | **1.301** | 88.2% | **0.2332** | **0.6584** | 0.006 |
| Assists | baseline | 1.356 | 0.922 | 90.9% | 0.2352 | 0.6630 | 0.006 |
| Assists | gbm | **1.331** | **0.906** | 91.0% | **0.2299** | **0.6514** | 0.005 |

gbm minus baseline, with 95% intervals (all below zero, so gbm is better
on every market and every measure):

| Market | MAE | CRPS | Brier |
| --- | --- | --- | --- |
| Minutes | −0.311 [−0.338, −0.278] | −0.206 [−0.228, −0.186] | −0.0128 [−0.0142, −0.0113] |
| Points | −0.102 [−0.117, −0.090] | −0.068 [−0.075, −0.060] | −0.0059 [−0.0069, −0.0050] |
| Rebounds | −0.034 [−0.039, −0.030] | −0.023 [−0.025, −0.020] | −0.0048 [−0.0056, −0.0042] |
| Assists | −0.025 [−0.028, −0.021] | −0.017 [−0.019, −0.015] | −0.0053 [−0.0060, −0.0046] |

gbm is better in every season (2023-24 to 2026-27) and for both starters
and bench players. The gain grows as more seasons are available to train
on (points MAE: −0.04 in 2023-24, −0.24 in 2026-27).

Push at the integer line nearest the last-10 average: predicted 8.0%,
observed 7.0% (points); 17.1% / 17.0% (rebounds); 22.8% / 22.2%
(assists).

Calibration of P(Over), points, gbm:

| Predicted | Observed | Games |
| --- | --- | --- |
| 7.3% | 4.4% | 181 |
| 16.4% | 14.6% | 1,367 |
| 26.1% | 26.7% | 6,468 |
| 35.6% | 36.0% | 19,732 |
| 44.8% | 45.6% | 31,042 |
| 54.1% | 53.4% | 20,711 |
| 63.9% | 59.2% | 7,868 |
| 73.8% | 65.7% | 2,070 |
| 83.5% | 74.5% | 318 |

Between 15% and 60% it is within about one point. **Above 60% it is
overconfident**: games it gave 74% happened 66% of the time. That is about
11% of games, and they are the ones a user would notice most. Until it is
fixed, the screens should show P(Over) above 60% with that caveat or
capped.

What the gbm leans on: recent minutes (exponentially weighted, last 5,
last game) for minutes; per-minute rates over 20 and 10 games and the
season blend for the stats; opponent defence and rebounds allowed carry a
little.

## Limits

- No historical betting lines, so nothing here measures profit or an edge
  over a book. The O/U line is synthetic.
- Points aren't quite a negative binomial (they come in 1s, 2s and 3s):
  Push on points is overpredicted by a point (8.0% against 7.0%).
- Whether a player plays isn't modelled; it comes from availability
  reports entered by hand.
- The models are `candidate`s; none is marked `production` until the
  calibration above 60% is fixed and reviewed.

## Next: stage 4

Fix the overconfidence above 60% (calibration that also depends on how
far the line is from the player's average), then predictions for upcoming
games stored in `nba.predictions`, and the read-only server endpoints for
the four screens.
