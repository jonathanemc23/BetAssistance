import 'dart:convert';

import 'package:bank_track/data/nba_api.dart';
import 'package:bank_track/l10n/l10n.dart';
import 'package:bank_track/ui/nba_screens.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

final tip = DateTime.now().toUtc().add(const Duration(hours: 5)).toIso8601String();

Map<String, dynamic> team(String id, String abbr, String name) => {'teamId': id, 'abbreviation': abbr, 'name': name};

Map<String, dynamic> game() => {
      'gameId': 'g_1',
      'season': 2027,
      'seasonType': 'regular',
      'tipoffAt': tip,
      'status': 'scheduled',
      'home': team('t_b', 'BBB', 'Bravo'),
      'away': team('t_a', 'AAA', 'Alpha'),
      'homeScore': null,
      'awayScore': null,
    };

Map<String, dynamic> summary(double m) => {'mean': m, 'median': m, 'p10': m - 5, 'p90': m + 5};

Map<String, dynamic> forecast(String market) => {
      'market': market,
      'mean': 22.0,
      'median': 22.0,
      'p10': 20.0,
      'p90': 24.0,
      'distribution': market == 'minutes' ? 'quantile_grid' : 'negbin_mixture',
      'pmf': market == 'minutes' ? null : {'from': 20, 'p': [0.1, 0.2, 0.4, 0.2, 0.1]},
      'minutesQuantiles': market == 'minutes' ? [20.0, 25.0, 30.0, 35.0] : null,
      'features': {'points_l5': 22.4, 'home': 1.0, 'opp_def_rel': null},
      'model': {'name': market, 'family': 'gbm', 'version': 'gbm-f1-x', 'trainedTo': tip, 'trainedAt': tip, 'status': 'production'},
      'predictedAt': tip,
      'asOf': tip,
      'dataQuality': 'high',
      'playProbability': 1.0,
    };

/// The server's answers, as NbaService builds them.
final requests = <Uri>[];
MockClient server({bool signedOut = false}) => MockClient((req) async {
      requests.add(req.url);
      if (req.headers['Authorization'] != 'Bearer tok') return http.Response('{"error":"no"}', 401);
      final p = req.url.path;
      Object? body;
      if (p == '/api/nba/games') {
        body = {
          'games': [
            {'game': game(), 'playersPredicted': 2, 'predictedAt': tip}
          ],
          'dataUpdatedAt': tip,
        };
      } else if (p == '/api/nba/games/g_1') {
        body = {
          'game': game(),
          'teams': [
            {
              'team': team('t_a', 'AAA', 'Alpha'),
              'players': [
                {
                  'playerId': 'p_1',
                  'name': 'Ann Star',
                  'position': 'G',
                  'availability': null,
                  'playProbability': 1.0,
                  'dataQuality': 'high',
                  'predictedAt': tip,
                  'markets': {'minutes': summary(32), 'points': summary(22), 'rebounds': summary(5), 'assists': summary(4)},
                },
                {
                  'playerId': 'p_3',
                  'name': 'Cy Hurt',
                  'position': 'C',
                  'availability': {'id': 1, 'status': 'out', 'note': 'ankle', 'reportedAt': tip},
                  'playProbability': 0.0,
                  'markets': <String, dynamic>{},
                },
              ],
            },
            {'team': team('t_b', 'BBB', 'Bravo'), 'players': []},
          ],
          'note': 'n',
        };
      } else if (p == '/api/nba/games/g_1/players/p_1') {
        body = {
          'game': game(),
          'playerId': 'p_1',
          'name': 'Ann Star',
          'position': 'G',
          'teamId': 't_a',
          'availability': null,
          'markets': {for (final m in NbaApi.markets) m: forecast(m)},
          'recent': [
            {
              'tipoffAt': tip,
              'opponent': 'BBB',
              'home': true,
              'starter': true,
              'didNotPlay': false,
              'minutes': 34.0,
              'points': 24,
              'rebounds': 5,
              'assists': 3,
            }
          ],
          'note': 'n',
        };
      } else if (p == '/api/nba/games/g_1/players/p_1/line') {
        final line = double.parse(req.url.queryParameters['line']!);
        body = {
          'market': req.url.queryParameters['market'],
          'line': line,
          'over': line < 22 ? 0.7 : 0.3,
          'under': line < 22 ? 0.3 : 0.3,
          'push': line == 22 ? 0.4 : 0.0,
          'playProbability': 1.0,
          'predictedAt': tip,
          'modelVersion': 'gbm-f1-x',
          'backtest': {'predictedOver': 0.72, 'observedOver': 0.69, 'n': 1500},
          'caution': line < 22 ? 'over_above_60' : null,
          'pricing': req.url.queryParameters['overOdds'] == null
              ? null
              : {
                  'over': {'odds': 1.9, 'implied': 0.5263, 'fair': 0.5, 'edge': 0.2, 'ev': 0.33, 'evBacktest': 0.311},
                  'under': {'odds': 1.9, 'implied': 0.5263, 'fair': 0.5, 'edge': -0.2, 'ev': -0.43, 'evBacktest': null},
                  'margin': 0.0526,
                },
        };
      } else if (p == '/api/nba/models') {
        body = {
          'markets': [
            for (final m in NbaApi.markets)
              {
                'market': m,
                'model': {'name': m, 'family': 'gbm', 'version': 'v', 'trainedTo': tip, 'trainedAt': tip, 'status': 'production'},
                'backtest': m != 'points'
                    ? null
                    : {
                        'runId': 'r',
                        'from': '2023-10-01',
                        'to': '2026-12-01',
                        'rows': 89768,
                        'metrics': {'mae': 4.541, 'crps': 3.202, 'coverage_80': 0.824, 'gap_above_60': 0.034},
                        'vsBaseline': {
                          'crps_diff': {'value': -0.067, 'low': -0.075, 'high': -0.059}
                        },
                        'bySlice': {},
                        'calibration': [
                          {'predictedOver': 0.45, 'observedOver': 0.45, 'n': 31532},
                          {'predictedOver': 0.64, 'observedOver': 0.61, 'n': 8768},
                        ],
                      },
              }
          ],
          'note': 'n',
        };
      }
      else if (p == '/api/nba/picks') {
        body = {
          'picks': [
            pickJson(1, 'p_1', 'Ann Star', 'over', 21.5, 0.64, 1.95),
            pickJson(2, 'p_2', 'Bo Lane', 'under', 5.5, 0.58, 1.9, ev: -0.02),
            pickJson(3, 'p_1', 'Ann Star', 'over', 4.5, 0.55, 2.0, market: 'assists'),
            pickJson(4, 'p_4', 'Di Done', 'over', 10.5, 0.6, 1.8, past: true),
            pickJson(5, 'p_5', 'Ed Five', 'over', 7.5, 0.53, 2.1),
            pickJson(6, 'p_6', 'Fa Six', 'under', 3.5, 0.52, 2.1),
          ],
          'updatedAt': tip,
          'note': 'n',
        };
      } else if (p == '/api/nba/picks/record') {
        Map<String, dynamic> b(String n, int w, int l, int pu, int v) => {
              'name': n, 'n': w + l + pu + v, 'won': w, 'lost': l, 'push': pu, 'voided': v,
              'hitRate': w + l == 0 ? null : w / (w + l), 'meanProb': 0.6, 'roi': w + l == 0 ? null : 0.031,
            };
        body = {
          'days': int.parse(req.url.queryParameters['days']!),
          'byEv': [b('all', 6, 3, 1, 1), b('ev>0', 5, 2, 1, 0), b('ev>5%', 2, 1, 0, 0)],
          'byProb': [b('50-55%', 1, 1, 0, 0), b('55-60%', 2, 1, 0, 0), b('60-65%', 2, 1, 1, 0), b('65%+', 1, 0, 0, 1)],
          'byMarket': [b('points', 4, 2, 0, 1), b('rebounds', 1, 1, 0, 0), b('assists', 1, 0, 1, 0)],
          'backtest': {
            'runId': 'mb-stacked', 'from': '2022-10-18', 'to': '2026-12-02', 'roi': 0.053, 'roiLow': 0.005,
            'roiHigh': 0.104, 'bets': 1575, 'brierDiff': -0.0004, 'brierDiffLow': -0.0006, 'brierDiffHigh': -0.0002,
          },
          'note': 'n',
        };
      }
      return body == null ? http.Response('{"error":"No such game."}', 404) : http.Response(jsonEncode(body), 200);
    });

Map<String, dynamic> pickJson(int id, String pid, String name, String side, double line, double prob, double odds,
        {String market = 'points', double ev = 0.04, bool past = false}) =>
    {
      'id': id,
      'gameId': past ? 'g_0' : 'g_1',
      'tipoffAt': past ? DateTime.now().toUtc().subtract(const Duration(hours: 2)).toIso8601String() : tip,
      'gameStatus': past ? 'final' : 'scheduled',
      'matchup': 'AAA @ BBB',
      'playerId': pid,
      'playerName': name,
      'team': past ? 'AAA' : null,
      'market': market,
      'side': side,
      'line': line,
      'prob': prob,
      'probPush': 0.0,
      'modelProb': 0.6,
      'marketProb': 0.52,
      'minOdds': 1 / prob,
      'book': 'draftkings',
      'odds': odds,
      'ev': ev,
      'books': 4,
      'createdAt': tip,
      'actual': past ? 12.0 : null,
      'result': past ? 'won' : null,
    };

NbaApi api({bool signedIn = true}) =>
    NbaApi(server: 'https://srv.test/', token: () async => signedIn ? 'tok' : null, client: server());

Future<void> open(WidgetTester tester, Widget page) async {
  // A phone 360 wide: nothing may overflow.
  tester.view.physicalSize = const Size(720, 2400);
  tester.view.devicePixelRatio = 2;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(MaterialApp(key: UniqueKey(), home: page));
  await tester.pumpAndSettle();
}

void main() {
  tearDown(() => L10n.use(AppLanguage.en));

  test('the client reads what the server sends', () async {
    final a = api();
    final g = await a.games();
    expect(g.games.single.game.away.abbreviation, 'AAA');
    expect(g.games.single.players, 2);
    final d = await a.game('g_1');
    expect(d.teams.first.players.last.availability!.status, 'out');
    final p = await a.player('g_1', 'p_1');
    expect(p.markets['points']!.pmf, hasLength(5));
    expect(p.markets['points']!.pmfFrom, 20);
    expect(p.markets['minutes']!.minutesQuantiles, hasLength(4));
    expect(p.markets['points']!.features['opp_def_rel'], isNull);
    final l = await a.line('g_1', 'p_1', 'points', 21.5);
    expect(l.over, 0.7);
    expect(l.caution, 'over_above_60');
    expect(l.backtest!.observed, 0.69);
    expect(requests.last.queryParameters, {'market': 'points', 'line': '21.5'});
    final m = await a.models();
    expect(m[1].vsBaseline['crps_diff']!.high, -0.059);
    expect(m[0].rows, 0);
  });

  test('signed out or a missing game come back in plain words', () async {
    await expectLater(api(signedIn: false).games(), throwsA(isA<NbaError>()));
    await expectLater(
        api().game('g_nope'), throwsA(predicate((e) => e is NbaError && e.message == 'No prediction for this yet.')));
  });

  testWidgets('from the games to a player and a typed line', (tester) async {
    await open(tester, NbaGamesPage(api: api()));
    expect(find.text('Alpha @ Bravo'), findsOneWidget);
    await tester.tap(find.text('Alpha @ Bravo'));
    await tester.pumpAndSettle();

    // The game: players with their numbers; the one reported out has none.
    expect(find.text('Ann Star · G'), findsOneWidget);
    expect(find.text('Out'), findsOneWidget);
    expect(find.text('Reported out: no prediction.'), findsOneWidget);
    await tester.tap(find.text('Ann Star · G'));
    await tester.pumpAndSettle();

    // The player: points by default, his last game, what the prediction uses.
    expect(find.text('Points, last 5 games'), findsOneWidget);
    expect(find.text('34 min · 24 pts · 5 reb · 3 ast'), findsOneWidget);
    await tester.enterText(find.byKey(const Key('nba-line')), '21.5');
    await tester.tap(find.text('Check'));
    await tester.pumpAndSettle();
    expect(find.text('Over 21.5'), findsOneWidget);
    expect(find.text('70%'), findsOneWidget);
    expect(find.textContaining('Careful'), findsOneWidget);
    expect(find.textContaining('it happened 69% of the time'), findsOneWidget);
    // An integer line can push.
    await tester.enterText(find.byKey(const Key('nba-line')), '22');
    await tester.tap(find.text('Check'));
    await tester.pumpAndSettle();
    expect(find.text('Push'), findsOneWidget);
    expect(find.text('40%'), findsOneWidget);
    expect(find.textContaining('Careful'), findsNothing);
    // Typed odds: what they imply and the EV, with the caveat.
    await tester.enterText(find.byKey(const Key('nba-line')), '21.5');
    await tester.enterText(find.byKey(const Key('nba-over-odds')), '1,90');
    await tester.enterText(find.byKey(const Key('nba-under-odds')), '1.90');
    await tester.tap(find.text('Check'));
    await tester.pumpAndSettle();
    expect(requests.last.queryParameters['overOdds'], '1.9');
    expect(find.text('EV per 1 unit: +0.33'), findsOneWidget);
    expect(find.text('EV per 1 unit: -0.43'), findsOneWidget);
    expect(find.text('Edge: +20.0 pts'), findsOneWidget);
    expect(find.text('With past results: +0.31'), findsOneWidget);
    expect(find.textContaining('Not a recommendation'), findsOneWidget);
    await tester.enterText(find.byKey(const Key('nba-over-odds')), '0.8');
    await tester.tap(find.text('Check'));
    await tester.pumpAndSettle();
    expect(find.text('Enter decimal odds such as 1.90.'), findsOneWidget);
    await tester.enterText(find.byKey(const Key('nba-over-odds')), '');
    await tester.enterText(find.byKey(const Key('nba-under-odds')), '');
    // A line that isn't a number is refused before any call.
    await tester.enterText(find.byKey(const Key('nba-line')), 'abc');
    await tester.tap(find.text('Check'));
    await tester.pumpAndSettle();
    expect(find.text('Enter a line such as 22.5.'), findsOneWidget);
  });

  testWidgets('the models page shows the backtest honestly', (tester) async {
    await open(tester, NbaModelsPage(api: api()));
    expect(find.text('Yes, clearly'), findsOneWidget);
    expect(find.text('+3.4 pts'), findsOneWidget);
    expect(find.text('No backtest stored for this model yet.'), findsNWidgets(3));
    expect(find.textContaining('There are no odds here'), findsOneWidget);
  });

  test('the picks and their record come through, and a parlay multiplies the chances', () async {
    final a = api();
    final p = await a.picks();
    expect(p.picks, hasLength(6));
    expect(p.picks.first.minOdds, closeTo(1 / 0.64, 1e-9));
    expect(p.picks[3].result, 'won');
    expect(requests.last.queryParameters, {'hours': '36'});
    final r = await a.record(days: 30);
    expect(r.byEv.first.voided, 1);
    expect(r.backtest!.bets, 1575);
    final x = nbaParlay([p.picks[0], p.picks[1]]);
    expect(x.prob, closeTo(0.64 * 0.58, 1e-9));
    expect(x.minOdds, closeTo(1 / (0.64 * 0.58), 1e-9));
    expect(x.odds, closeTo(1.95 * 1.9, 1e-9));
    // Both from the same game: they move together.
    expect(x.related, isTrue);
    expect(nbaParlay([p.picks[0], p.picks[3]]).related, isFalse);
  });

  test('the suggested parlay takes the likeliest lines of 60% or more, one per game first', () {
    NbaPick mk(int id, String game, String player, double prob, {bool past = false}) => NbaPick.fromJson({
          ...pickJson(id, player, player, 'under', 4.5, prob, 1.8, past: past),
          'gameId': game,
          'result': null,
        });
    final picks = [
      mk(1, 'g_a', 'p1', 0.66),
      mk(2, 'g_a', 'p2', 0.65),
      mk(3, 'g_b', 'p3', 0.61),
      mk(4, 'g_c', 'p4', 0.59),
      mk(5, 'g_d', 'p5', 0.70, past: true),
      mk(6, 'g_a', 'p1', 0.62),
    ];
    expect([for (final p in nbaSuggested(picks)) p.id], [1, 3, 2]);
    expect([for (final p in nbaSuggested(picks, size: 2)) p.id], [1, 3]);
    expect(nbaSuggested([picks[3]]), isEmpty);
  });

  testWidgets('the picks of the day: a parlay of up to 4, then the record', (tester) async {
    await open(tester, NbaGamesPage(api: api()));
    await tester.tap(find.byTooltip('Picks of the day'));
    await tester.pumpAndSettle();
    expect(find.text('64%'), findsOneWidget);
    expect(find.text('Min odds 1.56 · best 1.95 at DraftKings'), findsOneWidget);
    expect(find.text('Won · 12 points'), findsOneWidget);
    // Value only hides the line with a negative EV.
    await tester.tap(find.text('Only with value (EV > 0)'));
    await tester.pumpAndSettle();
    expect(find.text('Bo Lane'), findsNothing);
    await tester.tap(find.text('Only with value (EV > 0)'));
    await tester.pumpAndSettle();
    // 60% or more leaves the 64% line and the 60% one already played.
    await tester.tap(find.text('60% or more'));
    await tester.pumpAndSettle();
    expect(find.text('Bo Lane'), findsNothing);
    expect(find.text('Di Done · AAA'), findsOneWidget);
    await tester.tap(find.text('60% or more'));
    await tester.pumpAndSettle();

    await tester.tap(find.text('Ann Star').first);
    await tester.pumpAndSettle();
    expect(find.text('Single: chance 64%'), findsOneWidget);
    await tester.tap(find.text('Bo Lane'));
    await tester.pumpAndSettle();
    expect(find.text('Parlay of 2: chance 37%'), findsOneWidget);
    expect(find.textContaining('Min odds 2.69 · best odds found 3.7'), findsOneWidget);
    // Two lines of the same game: the chance is only a guide.
    expect(find.textContaining('rough guide'), findsOneWidget);
    await tester.tap(find.text('Ann Star').last);
    await tester.pumpAndSettle();
    // A game already played can't be added; a 5th line is refused.
    await tester.scrollUntilVisible(find.text('Di Done · AAA'), 200);
    await tester.tap(find.text('Di Done · AAA'));
    await tester.pumpAndSettle();
    expect(find.text('Parlay of 3: chance 20%'), findsOneWidget);
    await tester.scrollUntilVisible(find.text('Fa Six'), 200);
    await tester.tap(find.text('Ed Five'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Fa Six'));
    await tester.pumpAndSettle();
    expect(find.text('A parlay here has up to 4 lines.'), findsOneWidget);
    expect(find.textContaining('Parlay of 4'), findsOneWidget);
    await tester.tap(find.text('Clear'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Parlay of'), findsNothing);

    await tester.tap(find.byTooltip('Record of the picks'));
    await tester.pumpAndSettle();
    expect(find.text('11 picks: 6 won, 3 lost, 1 push, 1 void.'), findsOneWidget);
    expect(find.text('Return at EV above 5%: +5.3% (+0.5% to +10.4%), 1,575 bets.'), findsOneWidget);
    expect(find.text('Accuracy against the books: a little better.'), findsOneWidget);
    await tester.tap(find.text('90 days'));
    await tester.pumpAndSettle();
    expect(requests.last.queryParameters, {'days': '90'});
  });

  testWidgets('signed out, the page says so in Spanish too', (tester) async {
    L10n.use(AppLanguage.es);
    await open(tester, NbaGamesPage(api: api(signedIn: false)));
    expect(find.text('Inicia sesión para ver las predicciones NBA.'), findsOneWidget);
    expect(find.text(tr('Try again')), findsOneWidget);
  });

  testWidgets('every screen fits a phone in Spanish, where the texts are longer', (tester) async {
    L10n.use(AppLanguage.es);
    await open(tester, NbaGamesPage(api: api()));
    await tester.tap(find.text('Alpha @ Bravo'));
    await tester.pumpAndSettle();
    expect(find.text('Fuera'), findsOneWidget);
    await tester.tap(find.text('Ann Star · G'));
    await tester.pumpAndSettle();
    for (final m in ['Minutos', 'Rebotes', 'Asistencias', 'Puntos']) {
      await tester.tap(find.text(m));
      await tester.pumpAndSettle();
    }
    await tester.enterText(find.byKey(const Key('nba-line')), '21,5');
    await tester.enterText(find.byKey(const Key('nba-over-odds')), '1,90');
    await tester.enterText(find.byKey(const Key('nba-under-odds')), '1,90');
    await tester.tap(find.text(tr('Check')));
    await tester.pumpAndSettle();
    expect(find.textContaining('Cuidado'), findsOneWidget);
    expect(find.text('EV por 1 unidad: +0.33'), findsOneWidget);
    await open(tester, NbaModelsPage(api: api()));
    expect(find.text('Sí, claramente'), findsOneWidget);
    await open(tester, NbaPicksPage(api: api()));
    await tester.tap(find.text('Ann Star').first);
    await tester.tap(find.text('Bo Lane'));
    await tester.pumpAndSettle();
    expect(find.text('Combinada de 2: probabilidad 37%'), findsOneWidget);
    await open(tester, NbaPicksRecordPage(api: api()));
    expect(find.text('Por mercado'), findsOneWidget);
  });
}
