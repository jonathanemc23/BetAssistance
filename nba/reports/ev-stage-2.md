# EV Engine, stage 2: bookmakers' prop odds loaded daily

Date: 2026-12-02. Status: built and tested; waiting for the PropLine key
(GitHub secret `PROPLINE_API_KEY`) to run against real odds.

## Source

PropLine, free tier: 1,000 requests a day, current odds only. History and
closing lines are paid plans, so the engine keeps its own history.

Each run makes one call for the list of games and one per game, about 10 to
15 requests, so two runs a day use under 3% of the daily allowance.

## What was built

- Table `nba.odds_snapshots` (migration V6): game, player (our id, or null),
  player name as the provider writes it, market (points, rebounds,
  assists), bookmaker, line, Over and Under prices (decimal), source ids,
  time fetched, run id. Rows are only added, never changed.
- `python -m nba_engine odds --hours 36`: for every game starting within 36
  hours, stores each book's main full-game line per player and market. A
  new row is written only when the line or a price changed since the last
  row, so the table grows slowly and the last row before tip-off is the
  last price seen.
- The daily workflow runs it after the predictions. Without the key, it
  logs a warning and does nothing, so the run doesn't fail.

## What is kept out

- DFS boards (PrizePicks, Underdog, Pick6): they price every pick at even
  money, which is not a bookmaker's price.
- Alternate and milestone lines, and quarter or half lines: only the main
  line for the whole game.

## Matching, never guessed

- A game: both teams by nickname ("LA Clippers" and "Los Angeles Clippers"
  are both Clippers) and a tip-off within 12 hours. Otherwise the event is
  counted as unmatched and logged.
- A player: the same name once accents, punctuation and suffixes (Jr., III)
  are set aside, among players whose latest game was for one of the two
  teams. With two candidates or none, the player id stays null, the name
  is kept, and the run logs it, so it can be fixed later.

## First real run (2026-12-02, 17:07 UTC)

14 games offered, 11 matched to ours, 10,416 prices from the sportsbooks
stored. The 3 games not matched are on 3 December (US time), which were not
yet in our schedule at that moment; they match once the schedule has them.

Almost no player matched, because the provider writes the team after the
name ("Nikola Jokic (DEN)"). Fixed: the team tag is set aside, a short first
name or an initial matches when only one player of the two teams fits
("Cam Johnson" for Cameron Johnson), and each run fills the player id on rows
stored before their name could be matched, so the first run's rows are kept.

## What it does not do yet

Nothing on the screens uses these odds yet, and nothing compares them with
the model. That is stage 3 (does the model beat the odds offered, on games
already played) and stage 4 (show the edge on the screens beside that
evidence). The prices stored are the ones seen at each run, not the
official closing line.

## Tests

- Engine: American to decimal odds; name and team matching; only main,
  full-game sportsbook lines are read; storing with a fake provider
  (an unmatched game, an unchanged price not stored again, a changed price
  stored). The check that the engine's tables exist now reads every NBA
  migration. 70 tests pass.
- Server: migration V6 applies on the test database; 30 tests pass.

## To do by hand

Create a free key at PropLine and add it as the repository secret
`PROPLINE_API_KEY` (Settings > Secrets and variables > Actions). The next
daily run then loads the odds; its log line `odds {...}` gives the counts.
