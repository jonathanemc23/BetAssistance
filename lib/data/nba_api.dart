import 'dart:convert';

import 'package:http/http.dart' as http;

import '../l10n/l10n.dart';
import 'account.dart';

/// NBA Intelligence: what the statistics engine predicts for upcoming games,
/// read from the server (`/api/nba/*`). Read-only: nothing here places,
/// logs or settles a bet, and nothing touches the bankroll.
///
/// Every distribution is "if he plays"; the chance that he plays comes
/// beside it.
class NbaApi {
  NbaApi({required this.server, required this.token, http.Client? client}) : _client = client ?? http.Client();

  /// The calls go to the account's server, signed in as its user.
  factory NbaApi.of(AccountService account) =>
      NbaApi(server: account.server, token: account.idToken, client: account.client);

  final String server;
  final Future<String?> Function() token;
  final http.Client _client;

  static const markets = ['minutes', 'points', 'rebounds', 'assists'];

  Uri _url(String path, [Map<String, String>? query]) =>
      Uri.parse('${server.replaceAll(RegExp(r'/+$'), '')}/api/nba$path').replace(queryParameters: query);

  Future<Map<String, dynamic>> _get(String path, [Map<String, String>? query]) async {
    final t = await token();
    if (t == null) throw NbaError(tr('Sign in to see NBA predictions.'));
    http.Response res;
    try {
      res = await _client
          .get(_url(path, query), headers: {'Authorization': 'Bearer $t'}).timeout(const Duration(seconds: 20));
    } catch (_) {
      throw NbaError(tr("Couldn't reach the server. Check your connection and try again."));
    }
    Map<String, dynamic>? body;
    try {
      body = jsonDecode(res.body) as Map<String, dynamic>;
    } catch (_) {}
    if (res.statusCode == 200 && body != null) return body;
    if (res.statusCode == 401) throw NbaError(tr('Sign in to see NBA predictions.'));
    if (res.statusCode == 404) throw NbaError(tr('No prediction for this yet.'));
    throw NbaError(tr("Couldn't load NBA predictions. Try again."));
  }

  Future<NbaGames> games({int hours = 48}) async => NbaGames.fromJson(await _get('/games', {'hours': '$hours'}));

  Future<NbaGameDetail> game(String gameId) async => NbaGameDetail.fromJson(await _get('/games/$gameId'));

  Future<NbaPlayerDetail> player(String gameId, String playerId) async =>
      NbaPlayerDetail.fromJson(await _get('/games/$gameId/players/$playerId'));

  /// Over/Under/Push for [line]; with decimal odds typed for either side,
  /// also what those odds imply and the EV per unit, if he plays.
  Future<NbaLineResult> line(String gameId, String playerId, String market, double line,
          {double? overOdds, double? underOdds}) async =>
      NbaLineResult.fromJson(await _get('/games/$gameId/players/$playerId/line', {
        'market': market,
        'line': '$line',
        if (overOdds != null) 'overOdds': '$overOdds',
        if (underOdds != null) 'underOdds': '$underOdds',
      }));

  Future<List<NbaMarketModel>> models() async =>
      [for (final m in (await _get('/models'))['markets'] as List) NbaMarketModel.fromJson(m as Map<String, dynamic>)];
}

/// Why a call failed, in words the screen shows.
class NbaError implements Exception {
  NbaError(this.message);
  final String message;
  @override
  String toString() => message;
}

double? _d(Object? v) => v == null ? null : (v as num).toDouble();
DateTime? _t(Object? v) => v == null ? null : DateTime.parse(v as String);

class NbaTeam {
  NbaTeam(this.id, this.abbreviation, this.name);
  factory NbaTeam.fromJson(Map<String, dynamic> j) => NbaTeam(j['teamId'], j['abbreviation'], j['name']);
  final String id, abbreviation, name;
}

class NbaGame {
  NbaGame({required this.id, required this.tipoff, required this.status, required this.home, required this.away,
      this.homeScore, this.awayScore});
  factory NbaGame.fromJson(Map<String, dynamic> j) => NbaGame(
        id: j['gameId'],
        tipoff: _t(j['tipoffAt'])!,
        status: j['status'],
        home: NbaTeam.fromJson(j['home']),
        away: NbaTeam.fromJson(j['away']),
        homeScore: j['homeScore'],
        awayScore: j['awayScore'],
      );
  final String id, status;
  final DateTime tipoff;
  final NbaTeam home, away;
  final int? homeScore, awayScore;
}

class NbaGames {
  NbaGames(this.games, this.dataUpdatedAt);
  factory NbaGames.fromJson(Map<String, dynamic> j) => NbaGames([
        for (final g in j['games'] as List)
          (game: NbaGame.fromJson(g['game']), players: g['playersPredicted'] as int, predictedAt: _t(g['predictedAt']))
      ], _t(j['dataUpdatedAt']));
  final List<({NbaGame game, int players, DateTime? predictedAt})> games;
  final DateTime? dataUpdatedAt;
}

class NbaAvailability {
  NbaAvailability({required this.status, this.minutesCap, this.playProbability, this.note = '', this.reportedAt});
  static NbaAvailability? fromJson(Map<String, dynamic>? j) => j == null
      ? null
      : NbaAvailability(
          status: j['status'],
          minutesCap: _d(j['minutesCap']),
          playProbability: _d(j['playProbability']),
          note: j['note'] ?? '',
          reportedAt: _t(j['reportedAt']));
  final String status, note;
  final double? minutesCap, playProbability;
  final DateTime? reportedAt;
}

class NbaSummary {
  NbaSummary(this.mean, this.median, this.p10, this.p90);
  factory NbaSummary.fromJson(Map<String, dynamic> j) =>
      NbaSummary(_d(j['mean'])!, _d(j['median'])!, _d(j['p10']), _d(j['p90']));
  final double mean, median;
  final double? p10, p90;
}

class NbaPlayerRow {
  NbaPlayerRow({required this.id, required this.name, this.position, this.availability, required this.playProbability,
      this.dataQuality, required this.markets});
  factory NbaPlayerRow.fromJson(Map<String, dynamic> j) => NbaPlayerRow(
        id: j['playerId'],
        name: j['name'],
        position: j['position'],
        availability: NbaAvailability.fromJson(j['availability']),
        playProbability: _d(j['playProbability']) ?? 1,
        dataQuality: j['dataQuality'],
        markets: {
          for (final e in (j['markets'] as Map<String, dynamic>).entries)
            e.key: NbaSummary.fromJson(e.value as Map<String, dynamic>)
        },
      );
  final String id, name;
  final String? position, dataQuality;
  final NbaAvailability? availability;
  final double playProbability;
  final Map<String, NbaSummary> markets;
}

class NbaGameDetail {
  NbaGameDetail(this.game, this.teams);
  factory NbaGameDetail.fromJson(Map<String, dynamic> j) => NbaGameDetail(NbaGame.fromJson(j['game']), [
        for (final t in j['teams'] as List)
          (
            team: NbaTeam.fromJson(t['team']),
            players: [for (final p in t['players'] as List) NbaPlayerRow.fromJson(p as Map<String, dynamic>)]
          )
      ]);
  final NbaGame game;
  final List<({NbaTeam team, List<NbaPlayerRow> players})> teams;
}

class NbaForecast {
  NbaForecast({
    required this.market,
    required this.mean,
    required this.median,
    this.p10,
    this.p90,
    this.pmfFrom = 0,
    this.pmf = const [],
    this.minutesQuantiles = const [],
    this.features = const {},
    required this.modelFamily,
    required this.modelVersion,
    this.trainedTo,
    this.predictedAt,
    this.dataQuality,
    this.playProbability = 1,
  });
  factory NbaForecast.fromJson(Map<String, dynamic> j) {
    final pmf = j['pmf'] as Map<String, dynamic>?;
    final model = j['model'] as Map<String, dynamic>;
    return NbaForecast(
      market: j['market'],
      mean: _d(j['mean'])!,
      median: _d(j['median'])!,
      p10: _d(j['p10']),
      p90: _d(j['p90']),
      pmfFrom: pmf == null ? 0 : pmf['from'] as int,
      pmf: pmf == null ? const [] : [for (final v in pmf['p'] as List) (v as num).toDouble()],
      minutesQuantiles: [for (final v in (j['minutesQuantiles'] as List?) ?? const []) (v as num).toDouble()],
      features: {
        for (final e in ((j['features'] as Map<String, dynamic>?) ?? const {}).entries) e.key: _d(e.value)
      },
      modelFamily: model['family'],
      modelVersion: model['version'],
      trainedTo: _t(model['trainedTo']),
      predictedAt: _t(j['predictedAt']),
      dataQuality: j['dataQuality'],
      playProbability: _d(j['playProbability']) ?? 1,
    );
  }
  final String market, modelFamily, modelVersion;
  final double mean, median, playProbability;
  final double? p10, p90;

  /// P(X = pmfFrom + i) for points, rebounds and assists.
  final int pmfFrom;
  final List<double> pmf;

  /// Minutes: 40 quantiles at equally spaced levels.
  final List<double> minutesQuantiles;
  final Map<String, double?> features;
  final DateTime? trainedTo, predictedAt;
  final String? dataQuality;
}

class NbaGameLine {
  NbaGameLine({required this.tipoff, required this.opponent, required this.home, required this.starter,
      required this.didNotPlay, this.minutes, this.points, this.rebounds, this.assists});
  factory NbaGameLine.fromJson(Map<String, dynamic> j) => NbaGameLine(
        tipoff: _t(j['tipoffAt'])!,
        opponent: j['opponent'],
        home: j['home'],
        starter: j['starter'],
        didNotPlay: j['didNotPlay'],
        minutes: _d(j['minutes']),
        points: j['points'],
        rebounds: j['rebounds'],
        assists: j['assists'],
      );
  final DateTime tipoff;
  final String opponent;
  final bool home, starter, didNotPlay;
  final double? minutes;
  final int? points, rebounds, assists;
}

class NbaPlayerDetail {
  NbaPlayerDetail({required this.game, required this.id, required this.name, this.position, this.teamId,
      this.availability, required this.markets, required this.recent});
  factory NbaPlayerDetail.fromJson(Map<String, dynamic> j) => NbaPlayerDetail(
        game: NbaGame.fromJson(j['game']),
        id: j['playerId'],
        name: j['name'],
        position: j['position'],
        teamId: j['teamId'],
        availability: NbaAvailability.fromJson(j['availability']),
        markets: {
          for (final e in (j['markets'] as Map<String, dynamic>).entries)
            e.key: NbaForecast.fromJson(e.value as Map<String, dynamic>)
        },
        recent: [for (final l in j['recent'] as List) NbaGameLine.fromJson(l as Map<String, dynamic>)],
      );
  final NbaGame game;
  final String id, name;
  final String? position, teamId;
  final NbaAvailability? availability;
  final Map<String, NbaForecast> markets;
  final List<NbaGameLine> recent;
}

class NbaLineResult {
  NbaLineResult({required this.line, required this.over, required this.under, required this.push,
      required this.playProbability, this.backtest, this.caution, this.overPrice, this.underPrice, this.margin});
  factory NbaLineResult.fromJson(Map<String, dynamic> j) {
    final b = j['backtest'] as Map<String, dynamic>?;
    final pr = j['pricing'] as Map<String, dynamic>?;
    NbaPrice? side(String k) => pr?[k] == null ? null : NbaPrice.fromJson(pr![k] as Map<String, dynamic>);
    return NbaLineResult(
      line: _d(j['line'])!,
      over: _d(j['over'])!,
      under: _d(j['under'])!,
      push: _d(j['push'])!,
      playProbability: _d(j['playProbability']) ?? 1,
      backtest: b == null
          ? null
          : (predicted: _d(b['predictedOver'])!, observed: _d(b['observedOver'])!, n: b['n'] as int),
      caution: j['caution'],
      overPrice: side('over'),
      underPrice: side('under'),
      margin: _d(pr?['margin']),
    );
  }
  final double line, over, under, push, playProbability;

  /// The typed odds against the model, per side; the bookmaker's margin when both sides were typed.
  final NbaPrice? overPrice, underPrice;
  final double? margin;

  /// How often Over came true in the backtest when the model said about this much.
  final ({double predicted, double observed, int n})? backtest;

  /// over_above_60: the backtest found such P(Over) 2 to 3 points too high.
  final String? caution;
}

/// One side's typed decimal odds against the model, if he plays.
class NbaPrice {
  NbaPrice({required this.odds, required this.implied, this.fair, required this.edge, required this.ev, this.evBacktest});
  factory NbaPrice.fromJson(Map<String, dynamic> j) => NbaPrice(
        odds: _d(j['odds'])!,
        implied: _d(j['implied'])!,
        fair: _d(j['fair']),
        edge: _d(j['edge'])!,
        ev: _d(j['ev'])!,
        evBacktest: _d(j['evBacktest']),
      );
  final double odds, implied, edge, ev;

  /// The odds' chance with the bookmaker's margin taken out (both sides typed).
  final double? fair;

  /// EV with how often Over really came true at this probability on past games.
  final double? evBacktest;
}

class NbaMarketModel {
  NbaMarketModel({required this.market, this.family, this.version, this.trainedTo, this.from, this.to, this.rows = 0,
      this.metrics = const {}, this.vsBaseline = const {}, this.calibration = const []});
  factory NbaMarketModel.fromJson(Map<String, dynamic> j) {
    final m = j['model'] as Map<String, dynamic>?;
    final b = j['backtest'] as Map<String, dynamic>?;
    return NbaMarketModel(
      market: j['market'],
      family: m?['family'],
      version: m?['version'],
      trainedTo: _t(m?['trainedTo']),
      from: b?['from'],
      to: b?['to'],
      rows: (b?['rows'] as int?) ?? 0,
      metrics: {for (final e in ((b?['metrics'] as Map<String, dynamic>?) ?? const {}).entries) e.key: _d(e.value)!},
      vsBaseline: {
        for (final e in ((b?['vsBaseline'] as Map<String, dynamic>?) ?? const {}).entries)
          e.key: (value: _d(e.value['value'])!, low: _d(e.value['low']), high: _d(e.value['high']))
      },
      calibration: [
        for (final c in (b?['calibration'] as List?) ?? const [])
          (predicted: _d(c['predictedOver'])!, observed: _d(c['observedOver'])!, n: c['n'] as int)
      ],
    );
  }
  final String market;
  final String? family, version, from, to;
  final DateTime? trainedTo;
  final int rows;
  final Map<String, double> metrics;
  final Map<String, ({double value, double? low, double? high})> vsBaseline;
  final List<({double predicted, double observed, int n})> calibration;
}
