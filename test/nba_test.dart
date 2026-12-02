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
      return body == null ? http.Response('{"error":"No such game."}', 404) : http.Response(jsonEncode(body), 200);
    });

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
  });
}
