# Bank Track community server

The app's Community runs on the phone today: profiles, sellers, bets for sale
and free bets are simulated there, and tokens and the pro bettor challenge are
stored on the phone, where they can be edited. This server is what makes the
community real.

## Why a server

- **Shared profiles, follows and free bets.** Another bettor's profile, their
  followers and the free bets they post have to live somewhere every phone can
  read. One phone can't see another.
- **Bets for sale.** The pick of a bet for sale must stay hidden until it is
  bought. If the pick were sent to every phone, anyone could read it without
  paying; the server sends it only to the seller and the buyers.
- **Tokens.** A balance kept on the phone can be edited. The server keeps a
  ledger (every credit and spend is a row) and moves tokens from buyer to
  seller in one transaction. Buying tokens with real money needs the server
  too: Google Play purchases must be verified on a server before tokens are
  given.
- **The pro bettor challenge.** Passing it lets a bettor sell, so it can't be
  decided on the phone. The server takes the 30 bets (odds over 1.60, before
  kick-off, no changes), settles them from ESPN's final scores and decides the
  pass or the week's wait.
- **Later:** notifications when someone you follow posts a free bet, reports
  and moderation, and keeping the Claude API key off the phone.

## Why Spring Boot

Spring Boot fits the parts that need care: the token ledger and purchases in
database transactions, a scheduled job that settles bets, and JWT sign-in
through Spring Security. It runs as one container on any host.

Alternatives considered: Supabase or Firebase alone would be quicker for
profiles and feeds, but the challenge, settlement and token moves would end up
in database functions or cloud functions spread across services. Serverpod
(Dart) would share code with the app but has a smaller ecosystem for
payments and jobs. Spring Boot plus a managed Postgres and Firebase
Authentication for sign-in keeps the rules in one tested codebase.

## What's here

- `domain/`: profiles, follows, bets (FREE, SALE, CHALLENGE), purchases, the
  token ledger, and `ChallengeRules`, the same rules as
  `lib/logic/community.dart`.
- `service/`: `CommunityService` (profiles, follows, free bets at 3 a day,
  selling for pros only, buying), `ChallengeService`, `TokenService`
  (10 welcome tokens, as the app gives), `SettlementJob` every 10 minutes with
  `EspnScoreProvider`.
- `web/CommunityController`: the API below. Refusals come back as
  `{"error": "..."}` with the text the app shows.
- `db/migration/V1__community.sql`: the schema (Flyway).

| Call | What it does |
| --- | --- |
| `GET /api/me`, `POST /api/profiles`, `PATCH /api/me` | The user's community profile and tokens |
| `GET /api/profiles/{handle}`, `PUT`/`DELETE .../follow` | A bettor's profile; follow and unfollow |
| `GET /api/feed/hot`, `GET /api/feed/sale` | Bets for sale, most bought first; the pick is hidden until bought |
| `GET /api/feed/free` | Free bets, from bettors you follow first |
| `POST /api/bets/free`, `POST /api/bets/sale`, `POST /api/bets/{id}/buy` | Post a free bet, sell (pros only), buy |
| `GET /api/challenge`, `POST /api/challenge/accept`, `/bets`, `/restart` | The pro bettor challenge |
| `GET /api/tokens` | Token balance |

## Live alerts with the app closed (Web Push)

The web app on iPhone (added to the Home Screen, iOS 16.4 or later) only runs
while it's open, so the alerts for kick-off, goals and full time come from
here, by Web Push, the way Safari delivers notifications to a closed web app.

- The bets stay on the phone. The app sends the server its push subscription
  and the matches with open bets (next 7 days, ESPN leagues), when it opens
  and whenever they change: `PUT /push/devices`. No sign-in: a phone is known
  by its subscription.
- `LiveAlertJob` reads ESPN's summary for each followed match from 30 minutes
  before kick-off and sends what changed, with the same rules and texts
  (English and Spanish) as `lib/logic/live_alerts.dart`.
- `WebPush` encrypts each message for the browser (RFC 8291) and signs it with
  the server's VAPID key (RFC 8292), plain JDK crypto. The key pair is made on
  first start and kept in `push_keys`; `GET /push/key` hands out the public half.
- Cloud Run sleeps between requests, so a Cloud Scheduler job calls
  `POST /push/tick` every minute (header `X-Tick-Key`, the `PUSH_TICK_KEY`
  setting). Elsewhere the job also runs on its own timer.
- Subscriptions Apple or Google say are gone, and phones silent for 30 days,
  are dropped.

| Call | What it does |
| --- | --- |
| `GET /push/key` | The public key to subscribe with |
| `PUT /push/devices` | `{subscription, lang, matches}`: save the phone and the matches it follows |
| `DELETE /push/devices` | `{endpoint}`: alerts switched off |
| `POST /push/tick` | Run a round now (Cloud Scheduler) |

## Deploy (Google Cloud Run + Supabase)

`.github/workflows/backend-deploy.yml` deploys on every change to `backend/`
on main, or by hand from Actions > Deploy server > Run workflow. After it, the
web app is rebuilt and finds the server by itself. It needs:

1. **`DATABASE_URL`** repository secret (Settings > Secrets and variables >
   Actions) with the database's connection string. The database is a free
   Supabase project (since Nov 2026; Neon's free plan ran out of compute
   hours): at supabase.com, New project, region East US (Ohio), a strong
   database password. Then Connect > Connection string > **Session pooler**
   (port 5432, works from Cloud Run's IPv4), and put the password in it:
   `postgresql://postgres.<project>:<password>@aws-0-us-east-2.pooler.supabase.com:5432/postgres`.
   Not the transaction pooler (6543): the deploy refuses it. The deploy adds
   `sslmode=require`, checks the database answers, and Flyway creates the
   tables on first start. Free projects pause after 7 days with no use; the
   alert job keeps it in use, and a paused project is resumed from the
   Supabase dashboard.
2. **Google Cloud** (project `betpilot-513404`, billing on, a $10 budget
   alert): a service account `github-deploy`, then in Cloud Shell
   `curl -sL https://raw.githubusercontent.com/jonathanemc23/BetAssistance/main/gcp.sh | bash`.
   It turns on the services, gives the account its roles and lets this
   repository's workflows sign in as it without a key (Workload Identity
   Federation; downloadable keys are blocked by default on new Google
   accounts). The provider and account it prints are in the workflows.

## Sign-in and the account's data

Accounts are Firebase Authentication (email and password, and Google in the
web app), on the same Google Cloud project as the server, so the Firebase
project id is `betpilot-513404`. The deploy sets
`AUTH_ISSUER_URI=https://securetoken.google.com/betpilot-513404` and
`AUTH_AUDIENCE=betpilot-513404`; every `/api` call needs a Firebase ID token
(`Authorization: Bearer ...`) and its subject is the user id. For local runs,
`DEV_AUTH=true` lets the `X-Dev-User` header name the user instead. Never set
it in production.

The app signs in through Firebase's REST API (`lib/data/account.dart`), with
no Firebase SDK in the app; Google sign-in in the browser uses Firebase's
popup (`web/google_sign_in.js`). Email and Google sign-in are free on
Firebase (phone/SMS sign-in is not; it isn't used).

`/api/sync` keeps each account's data: bets, deposits and withdrawals,
bankroll settings, parlays, Matchboard and favourites, as the app's snapshot
(`AppDatabase.exportSnapshot`). This device's own preferences (the sign-in,
alerts, the AI key) stay on the device. Saves carry the version they build
on, so two phones can't overwrite each other: the second gets 409 and the app
asks which data to keep (`lib/data/sync.dart`).

| Call | What it does |
| --- | --- |
| `GET /api/sync` | `{version, updatedAt, data}`; version 0 and no data for a new account |
| `PUT /api/sync` | `{baseVersion, data}`: save; 409 with the current version if another device saved first |
| `DELETE /api/sync` | Remove the data kept on the account |

### One-time Firebase setup

1. console.firebase.google.com > **Add project** > pick the existing Google
   Cloud project **betpilot-513404**. Analytics can stay off.
2. **Build > Authentication > Get started**. Under Sign-in method switch on
   **Email/Password** and **Google** (pick a support email). Don't upgrade to
   Identity Platform.
3. Authentication > **Settings > Authorized domains** > Add domain:
   `jonathanemc23.github.io` (for the Google window in the web app).
4. Project settings (gear) > General > **Your apps** > the web icon `</>`:
   register an app named ProBets (no Hosting). Its `apiKey` is
   `firebaseApiKey` in `lib/data/account.dart` (public by design; Firebase
   web keys ship in every web app).

## Run it

```
cd backend
mvn test                     # rules and a full API run on an in-memory database
docker run -e POSTGRES_USER=banktrack -e POSTGRES_PASSWORD=banktrack -e POSTGRES_DB=banktrack -p 5432:5432 postgres:17
DEV_AUTH=true mvn spring-boot:run
curl -H 'X-Dev-User: laura' -H 'Content-Type: application/json' \
  -d '{"handle":"laura_bets","name":"Laura"}' localhost:8080/api/profiles
```

Settings: `DATABASE_URL` (JDBC), `DATABASE_USER`, `DATABASE_PASSWORD`,
`AUTH_ISSUER_URI`, `PORT`.

## Still to do before going live

- Connect the Community: call this API from `lib/ui/community.dart` with the
  signed-in account, in place of the simulated data.
- Google sign-in in the Android and iPhone apps (they sign in with email
  today) and passing the server and Firebase key to those builds.
- Google Play Billing: verify token purchases here and credit them to the
  ledger (`reason = PLAY_STORE`, the order id as the reference, so an order
  can't be credited twice).
- Check the odds of challenge bets against an odds source on the server,
  instead of trusting the price the app sends.
- Decide the house cut on bet sales (today the seller gets the full price).

## NBA Intelligence (read-only)

`nba/` (the Python engine) writes predictions, models and backtests to the
`nba` schema; the server only reads them (`nba/NbaService`). Every
distribution is "if he plays", with the chance that he plays beside it. No
bets are placed or logged here, and nothing touches the bankroll. Details in
`nba/reports/stage-5.md`.

| Call | What it does |
| --- | --- |
| `GET /api/nba/games?hours=48` | Games from 4 hours ago to `hours` ahead (1 to 168), with how many players are predicted |
| `GET /api/nba/games/{gameId}` | Both teams' players, most minutes first: latest mean, median, p10, p90 per market, availability report; players reported out listed without numbers |
| `GET /api/nba/games/{gameId}/players/{playerId}` | Whole distributions (points, rebounds, assists as P(X = k); minutes as 40 quantiles), the features behind them, the model, the last 10 games |
| `GET /api/nba/games/{gameId}/players/{playerId}/line?market=points&line=22.5` | Over, Under and Push for a typed line (Push only on an integer line), P(plays), how often Over came true in the backtest at that probability, and `caution: over_above_60` when P(Over) is above 60% |
| `GET /api/nba/models` | The production model per market and its walk-forward backtest: metrics, difference from the baseline with 95% interval, by season and role, calibration bins |
