# Stage 4 report: model per market, calibration and daily predictions

Date: 2026-12-01. Status: built and tested; backtested on all the data in
Supabase (walk-forward, 2023-10-01 to 2026-12-01, 89,768 played player
games per market). No critical errors. It measures prediction quality, not
profit: there are no betting odds here.

## What was built

- **Candidate mean models per market** (`nba_engine/models.py`), all going
  through the same stacking, spread and calibration steps as stage 3:
  - `ridge`: linear regression on all 69 features (median imputation with
    missing-value indicators, standardised, Ridge alpha 10); per-minute
    rates weighted by minutes.
  - `glm`: Ridge for minutes, Poisson regression (log link) for points,
    rebounds and assists per minute. The counts themselves are negative
    binomial around those means, as before.
  - `gbm` (LightGBM) and `baseline` from stage 3.
  - `blend`: the average of `glm` and `gbm`.
- **Banded calibration** (`dists.CdfCalibration`): the isotonic map from
  predicted to observed P(X <= k) is fitted separately by where k sits
  against the player's last-10 average (in standard deviations), which is
  where books put their lines.
- **`backtest --families`** (and a `families` input on the workflow) to run
  only some families.
- **Daily predictions** (`nba_engine/predict.py`, `python -m nba_engine
  predict`, run after the daily update): see below.

## Which model per market

Lowest CRPS in the walk-forward backtest (lower is better; full tables in
the workflow run summary). First, all five families (an earlier version of
the code that did not retrain the means after calibrating):

| Market | baseline | ridge | glm (Poisson) | gbm (LightGBM) | blend |
| --- | --- | --- | --- | --- | --- |
| Minutes | 3.653 | 3.531 | 3.531 | 3.455 | **3.454** |
| Points | 3.270 | 3.244 | 3.254 | **3.209** | 3.216 |
| Rebounds | 1.325 | 1.309 | 1.318 | 1.304 | **1.302** |
| Assists | 0.923 | 0.908 | 0.920 | **0.907** | 0.908 |

Ridge and Poisson regression are better than the baseline but never better
than LightGBM. For points, Ridge's advantage over the baseline is not even
significant (CRPS -0.026, 95% interval [-0.048, +0.007]). So the models
proposed per market (Ridge for points, negative binomial for rebounds,
Poisson for assists) are in the engine as candidates, the negative binomial
is the distribution of every count, and LightGBM (alone or blended with the
Poisson model) gives the means.

Final run, with the means retrained on all data after calibrating:

| Market | Model | MAE | CRPS | Brier | ECE | Gap above 60% | vs baseline (CRPS, 95% interval) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Minutes | blend | 4.830 | 3.440 | 0.2287 | 0.0140 | +0.025 | -0.208 [-0.225, -0.192] |
| Points | gbm | 4.541 | 3.202 | 0.2367 | 0.0100 | +0.034 | -0.067 [-0.075, -0.059] |
| Rebounds | blend | 1.876 | 1.302 | 0.2332 | 0.0067 | +0.021 | -0.023 [-0.026, -0.019] |
| Assists | gbm | 1.331 | 0.906 | 0.2302 | 0.0062 | +0.024 | -0.017 [-0.019, -0.015] |

These are the production families (`predict.PRODUCTION`). The difference
between gbm and blend is not significant in any market (e.g. points
-0.002 [-0.008, +0.003]); we keep the rule "lowest CRPS wins" so the
choice is mechanical and can be redone after each backtest.

Compared with stage 3 (gbm only), accuracy is the same or better (points
MAE 4.543 -> 4.541, assists 1.331) and calibration is better.

## Calibration of P(Over)

Over/Under at floor(last-10 average) + 0.5. Predicted -> observed:

- Points (gbm): 45% -> 45%, 54% -> 53%, 64% -> 61%, 74% -> 72%, 83% -> 74% (n=101).
- Rebounds (blend): 54% -> 54%, 65% -> 63%, 74% -> 72%, 85% -> 81%.
- Assists (gbm): 54% -> 54%, 64% -> 63%, 73% -> 68%, 83% -> 75%.
- Minutes (blend): 63% -> 62%, 73% -> 69%, 83% -> 79%.

Between 35% and 65% the probabilities hold to about one point. Above 60%
they are still too high by about 2 to 3 points on average (the "gap above
60%" column), more at the extremes, which are rare. Before this stage the
gap was about 4 to 5 points.

Two things tried and dropped:

- Not retraining the means after calibrating (so the calibration measures
  exactly the model it corrects). On the full data it was worse in both
  accuracy (points MAE 4.564) and calibration (gap above 60% about 5
  points for points).
- Fitting the negative binomial size on the mixture: slow, no gain.

**For the screens:** a P(Over) above 60% should be shown with a note that
in the backtest such probabilities came true slightly less often than
stated (about 2 to 3 points), and probabilities above 75% are based on few
cases. Nothing here says a bet is profitable.

## Daily predictions

`python -m nba_engine predict` (in the daily workflow, after the update):

- Games scheduled within the next 36 hours.
- Players whose latest game, within 21 days, was for that team, and who
  average 10+ minutes recently (props exist for them).
- Features as of now, from games already final only; the run stops if any
  feature uses information from tip-off or later.
- The production model of each market trained on everything final before
  now; distributions stored in `nba.predictions` (insert-only), with the
  model version, the features shown on the screens, data quality (high /
  medium / low by games behind it) and the availability report applied:
  - out: no prediction;
  - questionable: P(plays) stored beside the distribution, which stays
    "if he plays";
  - restricted: minutes capped, and the counts through them.
- A prediction is stored again only for a new model version or a newer
  availability report.
- Size: about 550 bytes per row, 4 rows per player and game, about 800
  rows per game day, about 80 MB per season.

## Tests

66 tests pass, including: whole distributions from every family; the
walk-forward trains only on games before each window; the comparison
interval brackets its estimate; predictions for an upcoming game are
stored once with their availability report.

## Next

- Stage 5: read-only server endpoints `/api/nba/*` over `nba.predictions`
  and the backtest tables.
- Later: 3-pointers made, steals and blocks (Poisson / negative binomial
  with a hierarchical model, against LightGBM), and a second calibration
  step fitted on past walk-forward forecasts to close the gap above 60%.
