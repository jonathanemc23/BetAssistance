import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:intl/intl.dart' show DateFormat, NumberFormat;

import '../data/nba_api.dart';
import '../l10n/l10n.dart';

/// NBA Intelligence: four read-only screens over the statistics engine.
///
/// 1. [NbaGamesPage]: upcoming games.
/// 2. [NbaGamePage]: each team's players with their expected numbers.
/// 3. [NbaPlayerPage]: one player's distributions, and Over/Under/Push for
///    a line the user types.
/// 4. [NbaModelsPage]: which model each market uses and how it did on past
///    games.
/// 5. [NbaPicksPage]: the day's candidate lines from the model that also reads
///    the bookmakers' odds, with their minimum odds, a parlay of 1 to 4 of
///    them, and [NbaPicksRecordPage], how the saved picks really did.
///
/// Nothing here places, logs or settles a bet, and nothing touches the
/// bankroll. These are probabilities checked on past games; there are no
/// odds here, so they don't say whether a bet is worth it.

String _marketName(String m) => switch (m) {
      'minutes' => tr('Minutes'),
      'points' => tr('Points'),
      'rebounds' => tr('Rebounds'),
      'assists' => tr('Assists'),
      _ => m,
    };

String _pct(double p) => '${(p * 100).round()}%';

String _num(double v, [int digits = 1]) => v.toStringAsFixed(digits);

String _when(DateTime t) => DateFormat.MMMEd().add_jm().format(t.toLocal());

String _family(String? f) => switch (f) {
      'gbm' => 'LightGBM',
      'blend' => tr('Poisson + LightGBM blend'),
      'glm' => tr('Poisson regression'),
      'ridge' => 'Ridge',
      'baseline' => tr("Player's own averages"),
      null => '-',
      _ => f,
    };

/// The note every NBA screen carries.
class _Disclaimer extends StatelessWidget {
  const _Disclaimer();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 12),
      child: Text(
        tr("Probabilities checked on past games. There are no odds here, so they don't say whether a bet is worth it. Nothing here places or logs a bet."),
        style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.onSurfaceVariant),
      ),
    );
  }
}

/// Loads [load] and shows [build] with it, or the error with a retry.
class _Loader<T> extends StatefulWidget {
  const _Loader({super.key, required this.load, required this.build});
  final Future<T> Function() load;
  final Widget Function(BuildContext, T, Future<void> Function()) build;

  @override
  State<_Loader<T>> createState() => _LoaderState<T>();
}

class _LoaderState<T> extends State<_Loader<T>> {
  late Future<T> _future = widget.load();

  Future<void> _reload() async {
    final f = widget.load();
    setState(() => _future = f);
    try {
      await f;
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) => FutureBuilder<T>(
        future: _future,
        builder: (context, snap) {
          if (snap.connectionState != ConnectionState.done) return const Center(child: CircularProgressIndicator());
          if (snap.hasError) {
            final msg = snap.error is NbaError ? '${snap.error}' : tr("Couldn't load NBA predictions. Try again.");
            return Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  Text(msg, textAlign: TextAlign.center),
                  const SizedBox(height: 12),
                  OutlinedButton(onPressed: _reload, child: Text(tr('Try again'))),
                ]),
              ),
            );
          }
          return widget.build(context, snap.data as T, _reload);
        },
      );
}

// ---------------------------------------------------------------- 1. games

class NbaGamesPage extends StatelessWidget {
  const NbaGamesPage({super.key, required this.api});
  final NbaApi api;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(tr('NBA Intelligence')), actions: [
        IconButton(
          tooltip: tr('Picks of the day'),
          icon: const Icon(Icons.star_outline),
          onPressed: () => Navigator.of(context)
              .push(MaterialPageRoute<void>(builder: (_) => NbaPicksPage(api: api))),
        ),
        IconButton(
          tooltip: tr('How the models did'),
          icon: const Icon(Icons.insights_outlined),
          onPressed: () => Navigator.of(context)
              .push(MaterialPageRoute<void>(builder: (_) => NbaModelsPage(api: api))),
        ),
      ]),
      body: _Loader<NbaGames>(
        load: () => api.games(),
        build: (context, data, reload) {
          final theme = Theme.of(context);
          return RefreshIndicator(
            onRefresh: reload,
            child: ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 24), children: [
              Text(tr('Minutes, points, rebounds and assists for the next games, as whole distributions.'),
                  style: theme.textTheme.bodyMedium),
              if (data.dataUpdatedAt != null)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(tr('Results up to {when}', {'when': _when(data.dataUpdatedAt!)}),
                      style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.onSurfaceVariant)),
                ),
              const SizedBox(height: 12),
              if (data.games.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 32),
                  child: Text(tr('No NBA games in the next two days.'), textAlign: TextAlign.center),
                ),
              for (final g in data.games)
                Card(
                  margin: const EdgeInsets.only(bottom: 10),
                  child: ListTile(
                    title: Text('${g.game.away.name} @ ${g.game.home.name}'),
                    subtitle: Text([
                      _when(g.game.tipoff),
                      if (g.players == 0) tr('No predictions yet') else trn(g.players, '{n} player', '{n} players'),
                    ].join(' · ')),
                    trailing: const Icon(Icons.chevron_right),
                    onTap: () => Navigator.of(context).push(
                        MaterialPageRoute<void>(builder: (_) => NbaGamePage(api: api, gameId: g.game.id))),
                  ),
                ),
              const _Disclaimer(),
            ]),
          );
        },
      ),
    );
  }
}

// ---------------------------------------------------------------- 2. one game

class NbaGamePage extends StatelessWidget {
  const NbaGamePage({super.key, required this.api, required this.gameId});
  final NbaApi api;
  final String gameId;

  @override
  Widget build(BuildContext context) {
    return _Loader<NbaGameDetail>(
      load: () => api.game(gameId),
      build: (context, d, reload) => DefaultTabController(
        length: d.teams.length,
        child: Scaffold(
          appBar: AppBar(
            title: Text('${d.game.away.abbreviation} @ ${d.game.home.abbreviation}'),
            bottom: TabBar(tabs: [for (final t in d.teams) Tab(text: t.team.name)]),
          ),
          body: TabBarView(children: [
            for (final t in d.teams)
              ListView(padding: const EdgeInsets.fromLTRB(12, 8, 12, 24), children: [
                Text(tr('Expected if he plays, with the range he lands in 8 times out of 10.'),
                    style: Theme.of(context).textTheme.bodySmall),
                const SizedBox(height: 8),
                if (t.players.isEmpty) Text(tr('No predictions for this team yet.')),
                for (final p in t.players) _PlayerTile(api: api, game: d.game, player: p),
                const _Disclaimer(),
              ]),
          ]),
        ),
      ),
    );
  }
}

String _availabilityText(NbaAvailability a) => switch (a.status) {
      'out' => tr('Out'),
      'questionable' => tr('Questionable'),
      'restricted' => a.minutesCap == null
          ? tr('Minutes limit')
          : tr('Limited to {n} min', {'n': a.minutesCap!.round()}),
      _ => tr('Available'),
    };

class _PlayerTile extends StatelessWidget {
  const _PlayerTile({required this.api, required this.game, required this.player});
  final NbaApi api;
  final NbaGame game;
  final NbaPlayerRow player;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final cs = theme.colorScheme;
    final a = player.availability;
    final out = a?.status == 'out';
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: InkWell(
        onTap: out
            ? null
            : () => Navigator.of(context).push(MaterialPageRoute<void>(
                builder: (_) => NbaPlayerPage(api: api, gameId: game.id, playerId: player.id))),
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Expanded(
                child: Text([player.name, if (player.position != null) player.position].join(' · '),
                    style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700)),
              ),
              if (a != null && a.status != 'available')
                Chip(
                  label: Text(_availabilityText(a)),
                  visualDensity: VisualDensity.compact,
                  backgroundColor: out ? cs.errorContainer : cs.tertiaryContainer,
                ),
            ]),
            if (!out && player.playProbability < 1)
              Text(tr('Plays: {p}', {'p': _pct(player.playProbability)}), style: theme.textTheme.bodySmall),
            if (out) Text(tr('Reported out: no prediction.'), style: theme.textTheme.bodySmall),
            if (!out) ...[
              const SizedBox(height: 6),
              Row(children: [
                for (final m in NbaApi.markets)
                  if (player.markets[m] != null) Expanded(child: _Stat(market: m, s: player.markets[m]!)),
              ]),
            ],
          ]),
        ),
      ),
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat({required this.market, required this.s});
  final String market;
  final NbaSummary s;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text(_marketName(market), style: theme.textTheme.labelSmall?.copyWith(color: theme.colorScheme.onSurfaceVariant)),
      Text(_num(s.mean), style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
      if (s.p10 != null && s.p90 != null)
        Text('${_num(s.p10!, 0)}–${_num(s.p90!, 0)}', style: theme.textTheme.bodySmall),
    ]);
  }
}

// ---------------------------------------------------------------- 3. one player

class NbaPlayerPage extends StatelessWidget {
  const NbaPlayerPage({super.key, required this.api, required this.gameId, required this.playerId});
  final NbaApi api;
  final String gameId, playerId;

  @override
  Widget build(BuildContext context) {
    return _Loader<NbaPlayerDetail>(
      load: () => api.player(gameId, playerId),
      build: (context, d, reload) => Scaffold(
        appBar: AppBar(title: Text(d.name)),
        body: _PlayerView(api: api, d: d),
      ),
    );
  }
}

class _PlayerView extends StatefulWidget {
  const _PlayerView({required this.api, required this.d});
  final NbaApi api;
  final NbaPlayerDetail d;

  @override
  State<_PlayerView> createState() => _PlayerViewState();
}

class _PlayerViewState extends State<_PlayerView> {
  late String _market = widget.d.markets.containsKey('points') ? 'points' : widget.d.markets.keys.first;
  final _line = TextEditingController();
  final _overOdds = TextEditingController();
  final _underOdds = TextEditingController();
  NbaLineResult? _result;
  String? _error;
  bool _busy = false;

  @override
  void dispose() {
    _line.dispose();
    _overOdds.dispose();
    _underOdds.dispose();
    super.dispose();
  }

  Future<void> _check() async {
    final v = double.tryParse(_line.text.trim().replaceAll(',', '.'));
    if (v == null || v < 0 || v > 200) {
      setState(() {
        _error = tr('Enter a line such as 22.5.');
        _result = null;
      });
      return;
    }
    // Odds are optional; when typed they must be decimal odds above 1.
    double? odds(TextEditingController c) => double.tryParse(c.text.trim().replaceAll(',', '.'));
    final over = odds(_overOdds), under = odds(_underOdds);
    final badOdds = (_overOdds.text.trim().isNotEmpty && (over == null || over <= 1 || over > 100)) ||
        (_underOdds.text.trim().isNotEmpty && (under == null || under <= 1 || under > 100));
    if (badOdds) {
      setState(() {
        _error = tr('Enter decimal odds such as 1.90.');
        _result = null;
      });
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final r = await widget.api.line(widget.d.game.id, widget.d.id, _market, v, overOdds: over, underOdds: under);
      if (mounted) setState(() => _result = r);
    } on NbaError catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final d = widget.d;
    final f = d.markets[_market]!;
    final g = d.game;
    return ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 24), children: [
      Text('${g.away.abbreviation} @ ${g.home.abbreviation} · ${_when(g.tipoff)}', style: theme.textTheme.bodyMedium),
      if (d.availability != null && d.availability!.status != 'available')
        Text([_availabilityText(d.availability!), if (d.availability!.note.isNotEmpty) d.availability!.note].join(' · '),
            style: theme.textTheme.bodySmall),
      const SizedBox(height: 12),
      SegmentedButton<String>(
        segments: [
          for (final m in NbaApi.markets)
            if (d.markets.containsKey(m)) ButtonSegment(value: m, label: Text(_marketName(m))),
        ],
        selected: {_market},
        showSelectedIcon: false,
        onSelectionChanged: (s) => setState(() {
          _market = s.first;
          _result = null;
          _error = null;
        }),
      ),
      const SizedBox(height: 16),
      Row(children: [
        _Big(label: tr('Expected'), value: _num(f.mean)),
        _Big(label: tr('Median'), value: _num(f.median, _market == 'minutes' ? 1 : 0)),
        if (f.p10 != null && f.p90 != null)
          _Big(label: tr('8 in 10 between'), value: '${_num(f.p10!, 0)}–${_num(f.p90!, 0)}'),
      ]),
      const SizedBox(height: 4),
      Text(
        f.playProbability < 1
            ? tr('If he plays. Chance he plays: {p}.', {'p': _pct(f.playProbability)})
            : tr('If he plays.'),
        style: theme.textTheme.bodySmall,
      ),
      const SizedBox(height: 12),
      SizedBox(height: 140, child: _DistributionChart(f: f, line: _result?.line)),
      const SizedBox(height: 16),
      Text(tr('Check a line'), style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
      const SizedBox(height: 8),
      Row(children: [
        Expanded(
          child: TextField(
            key: const Key('nba-line'),
            controller: _line,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            decoration: InputDecoration(labelText: tr('Line'), hintText: '22.5', border: const OutlineInputBorder()),
            onSubmitted: (_) => _check(),
          ),
        ),
        const SizedBox(width: 12),
        FilledButton(onPressed: _busy ? null : _check, child: Text(tr('Check'))),
      ]),
      const SizedBox(height: 8),
      Row(children: [
        for (final (key, c, label) in [
          ('nba-over-odds', _overOdds, tr('Over odds (optional)')),
          ('nba-under-odds', _underOdds, tr('Under odds (optional)')),
        ]) ...[
          Expanded(
            child: TextField(
              key: Key(key),
              controller: c,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: InputDecoration(labelText: label, hintText: '1.90', border: const OutlineInputBorder()),
              onSubmitted: (_) => _check(),
            ),
          ),
          if (key == 'nba-over-odds') const SizedBox(width: 12),
        ],
      ]),
      if (_error != null)
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
        ),
      if (_result != null) _LineView(r: _result!, market: _market),
      const SizedBox(height: 20),
      Text(tr('What the prediction is built on'), style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
      const SizedBox(height: 4),
      for (final e in f.features.entries)
        if (e.value != null)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 2),
            child: Row(children: [
              Expanded(child: Text(_featureName(e.key), style: theme.textTheme.bodySmall)),
              Text(_featureValue(e.key, e.value!), style: theme.textTheme.bodySmall),
            ]),
          ),
      const SizedBox(height: 4),
      Text(
        [
          tr('Model: {name}', {'name': _family(f.modelFamily)}),
          if (f.trainedTo != null) tr('games up to {when}', {'when': DateFormat.yMMMd().format(f.trainedTo!.toLocal())}),
          tr('data: {q}', {'q': _quality(f.dataQuality)}),
        ].join(' · '),
        style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.onSurfaceVariant),
      ),
      const SizedBox(height: 20),
      Text(tr('Last games'), style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
      const SizedBox(height: 4),
      if (d.recent.isEmpty) Text(tr('No earlier games.'), style: theme.textTheme.bodySmall),
      for (final l in d.recent)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 2),
          child: Row(children: [
            SizedBox(width: 90, child: Text(DateFormat.MMMd().format(l.tipoff.toLocal()), style: theme.textTheme.bodySmall)),
            SizedBox(width: 70, child: Text('${l.home ? 'vs' : '@'} ${l.opponent}', style: theme.textTheme.bodySmall)),
            Expanded(
              child: Text(
                l.didNotPlay
                    ? tr('Did not play')
                    : tr('{min} min · {pts} pts · {reb} reb · {ast} ast', {
                        'min': l.minutes?.round() ?? '-',
                        'pts': l.points ?? '-',
                        'reb': l.rebounds ?? '-',
                        'ast': l.assists ?? '-',
                      }),
                style: theme.textTheme.bodySmall,
              ),
            ),
          ]),
        ),
      const _Disclaimer(),
    ]);
  }
}

String _quality(String? q) => switch (q) {
      'high' => tr('plenty of games'),
      'medium' => tr('some games'),
      'low' => tr('few games'),
      _ => '-',
    };

String _featureName(String k) {
  final stat = k.split('_').first;
  final s = switch (stat) {
    'points' => tr('Points'),
    'rebounds' => tr('Rebounds'),
    'assists' => tr('Assists'),
    'minutes' => tr('Minutes'),
    _ => '',
  };
  if (k.endsWith('_l5')) return tr('{stat}, last 5 games', {'stat': s});
  if (k.endsWith('_l10')) return tr('{stat}, last 10 games', {'stat': s});
  if (k.endsWith('_season_blend')) return tr('{stat}, season (with last season early on)', {'stat': s});
  if (k.endsWith('_per_min_l20')) return tr('{stat} per minute, last 20 games', {'stat': s});
  if (k == 'minutes_ewm') return tr('Minutes, recent trend');
  if (k == 'minutes_season') return tr('Minutes, season');
  return switch (k) {
    'opp_def_rel' => tr('Points the opponent allows (1 = league average)'),
    'opp_reb_allowed_rel' => tr('Rebounds the opponent allows (1 = league average)'),
    'opp_ast_allowed_rel' => tr('Assists the opponent allows (1 = league average)'),
    'game_pace_rel' => tr('Expected pace (1 = league average)'),
    'home' => tr('Home game'),
    'starter_l10' => tr('Started, share of last 10'),
    'rest_days' => tr('Days of rest'),
    'back_to_back' => tr('Second game in two days'),
    'missed_team_games' => tr('Team games missed lately'),
    'games_played' => tr('Games behind the prediction'),
    _ => k,
  };
}

String _featureValue(String k, double v) => switch (k) {
      'home' || 'back_to_back' => v >= 0.5 ? tr('Yes') : tr('No'),
      'starter_l10' => _pct(v),
      'rest_days' || 'missed_team_games' || 'games_played' => '${v.round()}',
      _ => _num(v, v.abs() < 10 ? 2 : 1),
    };

class _Big extends StatelessWidget {
  const _Big({required this.label, required this.value});
  final String label, value;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Expanded(
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(label, style: theme.textTheme.labelSmall?.copyWith(color: theme.colorScheme.onSurfaceVariant)),
        Text(value, style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w700)),
      ]),
    );
  }
}

class _LineView extends StatelessWidget {
  const _LineView({required this.r, required this.market});
  final NbaLineResult r;
  final String market;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final cs = theme.colorScheme;
    Widget cell(String label, double p) => Expanded(
          child: Column(children: [
            Text(label, style: theme.textTheme.labelMedium),
            Text(_pct(p), style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w700)),
          ]),
        );
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          cell(tr('Over {line}', {'line': _lineText(r.line)}), r.over),
          cell(tr('Under {line}', {'line': _lineText(r.line)}), r.under),
          if (r.line == r.line.roundToDouble() && market != 'minutes') cell(tr('Push'), r.push),
        ]),
        const SizedBox(height: 6),
        Text(
          r.playProbability < 1
              ? tr('If he plays (chance he plays: {p}). Books usually void the bet if he doesn\'t.',
                  {'p': _pct(r.playProbability)})
              : tr('If he plays. Books usually void the bet if he doesn\'t.'),
          style: theme.textTheme.bodySmall,
        ),
        if (r.backtest != null)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              tr('On past games, when the model said about {said} for Over, it happened {seen} of the time ({n} games).', {
                'said': _pct(r.backtest!.predicted),
                'seen': _pct(r.backtest!.observed),
                'n': NumberFormat.decimalPattern().format(r.backtest!.n),
              }),
              style: theme.textTheme.bodySmall,
            ),
          ),
        if (r.overPrice != null || r.underPrice != null) _PriceView(r: r),
        if (r.caution == 'over_above_60')
          Container(
            margin: const EdgeInsets.only(top: 8),
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(color: cs.tertiaryContainer, borderRadius: BorderRadius.circular(10)),
            child: Text(
              tr('Careful: on past games, Over chances above 60% came true about 2 to 3 points less often than stated.'),
              style: theme.textTheme.bodySmall?.copyWith(color: cs.onTertiaryContainer),
            ),
          ),
      ]),
    );
  }
}

/// The typed odds against the model: implied chance, edge and EV per unit.
class _PriceView extends StatelessWidget {
  const _PriceView({required this.r});
  final NbaLineResult r;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final small = theme.textTheme.bodySmall;
    String signed(double v, {bool pct = false}) {
      final s = pct ? '${(v * 100).toStringAsFixed(1)} pts' : v.toStringAsFixed(2);
      return v > 0 ? '+$s' : s;
    }

    Widget column(String title, NbaPrice p, double model) => Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, style: theme.textTheme.labelLarge?.copyWith(fontWeight: FontWeight.w700)),
            Text(tr('Odds {odds}', {'odds': p.odds.toStringAsFixed(2)}), style: small),
            Text(tr('Odds imply: {p}', {'p': _pct(p.fair ?? p.implied)}), style: small),
            Text(tr('Model: {p}', {'p': _pct(model)}), style: small),
            Text(tr('Edge: {v}', {'v': signed(p.edge, pct: true)}), style: small),
            Text(tr('EV per 1 unit: {v}', {'v': signed(p.ev)}),
                style: small?.copyWith(fontWeight: FontWeight.w700)),
            if (p.evBacktest != null)
              Text(tr('With past results: {v}', {'v': signed(p.evBacktest!)}), style: small),
          ]),
        );
    return Container(
      margin: const EdgeInsets.only(top: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(color: theme.colorScheme.surfaceContainerHigh, borderRadius: BorderRadius.circular(12)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          if (r.overPrice != null) column(tr('Over {line}', {'line': _lineText(r.line)}), r.overPrice!, r.over),
          if (r.underPrice != null) column(tr('Under {line}', {'line': _lineText(r.line)}), r.underPrice!, r.under),
        ]),
        if (r.margin != null) ...[
          const SizedBox(height: 6),
          Text(tr("Bookmaker's margin: {p}. The odds' chances are shown with it taken out.",
              {'p': '${(r.margin! * 100).toStringAsFixed(1)}%'}), style: small),
        ],
        const SizedBox(height: 6),
        Text(
          tr("EV is what 1 unit would earn on average if the model's chance is right, and if he plays. It has not been shown yet that the model beats bookmakers' odds. Not a recommendation."),
          style: small?.copyWith(color: theme.colorScheme.onSurfaceVariant),
        ),
      ]),
    );
  }
}

String _lineText(double l) => l == l.roundToDouble() ? '${l.round()}' : '$l';

/// Bars for P(X = k) (points, rebounds, assists) or a histogram of the
/// minutes quantiles; after a line is checked, Over bars in the primary
/// color, Under bars muted.
class _DistributionChart extends StatelessWidget {
  const _DistributionChart({required this.f, this.line});
  final NbaForecast f;
  final double? line;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final bars = <({double x, double p})>[];
    double width = 1;
    if (f.pmf.isNotEmpty) {
      for (var i = 0; i < f.pmf.length; i++) {
        bars.add((x: (f.pmfFrom + i).toDouble(), p: f.pmf[i]));
      }
    } else if (f.minutesQuantiles.isNotEmpty) {
      width = 2;
      final counts = <int, int>{};
      for (final q in f.minutesQuantiles) {
        counts.update((q / width).floor(), (c) => c + 1, ifAbsent: () => 1);
      }
      final keys = counts.keys.toList()..sort();
      for (var b = keys.first; b <= keys.last; b++) {
        bars.add((x: b * width, p: (counts[b] ?? 0) / f.minutesQuantiles.length));
      }
    }
    return Semantics(
      label: tr('Chart of how likely each result is'),
      child: CustomPaint(
        painter: _BarsPainter(bars: bars, width: width, line: line, over: cs.primary, under: cs.outlineVariant,
            axis: cs.onSurfaceVariant),
        size: Size.infinite,
      ),
    );
  }
}

class _BarsPainter extends CustomPainter {
  _BarsPainter({required this.bars, required this.width, required this.line, required this.over, required this.under,
      required this.axis});
  final List<({double x, double p})> bars;
  final double width;
  final double? line;
  final Color over, under, axis;

  @override
  void paint(Canvas canvas, Size size) {
    if (bars.isEmpty) return;
    const labelH = 16.0;
    final h = size.height - labelH;
    final maxP = bars.map((b) => b.p).reduce(math.max);
    final bw = size.width / bars.length;
    final paint = Paint();
    for (var i = 0; i < bars.length; i++) {
      final b = bars[i];
      final isOver = line == null || b.x > line! || (width > 1 && b.x + width > line! && b.x > line! - width / 2);
      paint.color = line == null ? over.withValues(alpha: 0.75) : (isOver ? over : under);
      final bh = maxP == 0 ? 0.0 : b.p / maxP * (h - 4);
      canvas.drawRect(Rect.fromLTWH(i * bw + bw * 0.1, h - bh, bw * 0.8, bh), paint);
    }
    // A few labels along the bottom.
    final step = math.max(1, (bars.length / 6).ceil());
    for (var i = 0; i < bars.length; i += step) {
      final tp = TextPainter(
        text: TextSpan(text: '${bars[i].x.round()}', style: TextStyle(color: axis, fontSize: 10)),
        textDirection: TextDirection.ltr,
      )..layout();
      tp.paint(canvas, Offset(i * bw + bw / 2 - tp.width / 2, h + 2));
    }
  }

  @override
  bool shouldRepaint(_BarsPainter old) => old.bars != bars || old.line != line || old.over != over;
}

// ---------------------------------------------------------------- 4. models

class NbaModelsPage extends StatelessWidget {
  const NbaModelsPage({super.key, required this.api});
  final NbaApi api;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(tr('How the models did'))),
      body: _Loader<List<NbaMarketModel>>(
        load: api.models,
        build: (context, models, reload) {
          final theme = Theme.of(context);
          return ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 24), children: [
            Text(
              tr('Each model was tested on past games it had never seen, retrained every 30 days with only the games before (a walk-forward backtest).'),
              style: theme.textTheme.bodyMedium,
            ),
            const SizedBox(height: 12),
            for (final m in models) _ModelCard(m: m),
            const _Disclaimer(),
          ]);
        },
      ),
    );
  }
}

class _ModelCard extends StatelessWidget {
  const _ModelCard({required this.m});
  final NbaMarketModel m;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final cs = theme.colorScheme;
    final small = theme.textTheme.bodySmall;
    Widget row(String label, String value) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 2),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(flex: 3, child: Text(label, style: small)),
            const SizedBox(width: 8),
            Flexible(flex: 2, child: Text(value, style: small, textAlign: TextAlign.end)),
          ]),
        );
    final mae = m.metrics['mae'], cov = m.metrics['coverage_80'], gap = m.metrics['gap_above_60'];
    final vs = m.vsBaseline['crps_diff'];
    final unit = m.market == 'minutes' ? tr('min') : _marketName(m.market).toLowerCase();
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(_marketName(m.market), style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
          Text(tr('Model: {name}', {'name': _family(m.family)}), style: small),
          const SizedBox(height: 8),
          if (m.rows == 0)
            Text(tr('No backtest stored for this model yet.'), style: small)
          else ...[
            if (m.from != null && m.to != null)
              row(tr('Games tested'),
                  tr('{n}, {from} to {to}', {'n': NumberFormat.decimalPattern().format(m.rows), 'from': m.from, 'to': m.to})),
            if (mae != null) row(tr('Typical miss'), '${_num(mae, 2)} $unit'),
            if (cov != null) row(tr('Results inside the 8-in-10 range'), _pct(cov)),
            if (vs != null)
              row(
                tr('Better than the player\'s own averages'),
                vs.high != null && vs.high! < 0 ? tr('Yes, clearly') : tr('Not clearly'),
              ),
            if (gap != null)
              row(tr('Over chances above 60%: stated minus seen'), '${gap >= 0 ? '+' : ''}${_num(gap * 100, 1)} pts'),
            if (m.calibration.isNotEmpty) ...[
              const SizedBox(height: 10),
              Text(tr('Chance of Over: said vs. happened'), style: theme.textTheme.labelLarge),
              const SizedBox(height: 4),
              for (final c in m.calibration)
                if (c.n >= 50)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 2),
                    child: Row(children: [
                      SizedBox(width: 44, child: Text(_pct(c.predicted), style: small)),
                      Expanded(
                        child: Stack(children: [
                          Container(height: 10, color: cs.surfaceContainerHighest),
                          FractionallySizedBox(
                            widthFactor: c.observed.clamp(0, 1).toDouble(),
                            child: Container(height: 10, color: cs.primary),
                          ),
                          Align(
                            alignment: Alignment(c.predicted.clamp(0, 1).toDouble() * 2 - 1, 0),
                            child: Container(width: 2, height: 14, color: cs.onSurface),
                          ),
                        ]),
                      ),
                      SizedBox(width: 44, child: Text(_pct(c.observed), textAlign: TextAlign.end, style: small)),
                    ]),
                  ),
              Text(tr('Bar: how often Over happened. Mark: what the model said.'), style: small),
            ],
          ],
        ]),
      ),
    );
  }
}

// ---------------------------------------------------------------- 5. picks of the day

String _bookName(String b) => switch (b) {
      'draftkings' => 'DraftKings',
      'fanduel' => 'FanDuel',
      'betmgm' => 'BetMGM',
      'caesars' => 'Caesars',
      'espnbet' => 'ESPN BET',
      'bet365' => 'bet365',
      'betrivers' => 'BetRivers',
      'fanatics' => 'Fanatics',
      'pinnacle' => 'Pinnacle',
      _ => b.isEmpty ? b : b[0].toUpperCase() + b.substring(1),
    };

String _sideText(String side, double line) =>
    side == 'over' ? tr('Over {line}', {'line': _lineText(line)}) : tr('Under {line}', {'line': _lineText(line)});

String _signedPct(double v) => '${v > 0 ? '+' : ''}${(v * 100).toStringAsFixed(1)}%';

String _resultText(String r) => switch (r) {
      'won' => tr('Won'),
      'lost' => tr('Lost'),
      'push' => tr('Push'),
      _ => tr('Void'),
    };

/// The day's candidate lines from the engine, the highest chance first, each with the lowest odds
/// worth taking; pick 1 to 4 of them to see them as a parlay. Read-only: nothing is placed or logged.
class NbaPicksPage extends StatefulWidget {
  const NbaPicksPage({super.key, required this.api});
  final NbaApi api;

  static const maxLegs = 4;

  @override
  State<NbaPicksPage> createState() => _NbaPicksPageState();
}

class _NbaPicksPageState extends State<NbaPicksPage> {
  final _legs = <int, NbaPick>{};
  bool _valueOnly = false;
  bool _strongOnly = false;

  void _toggle(NbaPick p) {
    setState(() {
      if (_legs.remove(p.id) != null) return;
      if (_legs.length >= NbaPicksPage.maxLegs) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(SnackBar(content: Text(tr('A parlay here has up to 4 lines.'))));
        return;
      }
      _legs[p.id] = p;
    });
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(tr('Picks of the day')), actions: [
        IconButton(
          tooltip: tr('Record of the picks'),
          icon: const Icon(Icons.fact_check_outlined),
          onPressed: () => Navigator.of(context)
              .push(MaterialPageRoute<void>(builder: (_) => NbaPicksRecordPage(api: widget.api))),
        ),
      ]),
      bottomNavigationBar: _legs.isEmpty
          ? null
          : _ParlayBar(legs: _legs.values.toList(), onClear: () => setState(_legs.clear)),
      body: _Loader<NbaPicks>(
        load: () => widget.api.picks(),
        build: (context, data, reload) {
          final theme = Theme.of(context);
          final small = theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.onSurfaceVariant);
          final shown = [
            for (final p in data.picks)
              if ((!_valueOnly || p.ev > 0) && (!_strongOnly || p.prob >= nbaStrongChance)) p
          ];
          final suggested = nbaSuggested(data.picks);
          return RefreshIndicator(
            onRefresh: reload,
            child: ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 24), children: [
              Text(tr('The lines of the next games, the most likely first. Min odds: below that price the line has no value.'),
                  style: theme.textTheme.bodyMedium),
              if (data.updatedAt != null)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(tr('Updated {when}', {'when': _when(data.updatedAt!)}), style: small),
                ),
              const SizedBox(height: 8),
              if (suggested.length >= 2)
                Card(
                  margin: const EdgeInsets.only(top: 8),
                  child: Padding(
                    padding: const EdgeInsets.fromLTRB(14, 12, 8, 8),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(tr('Suggested parlay'), style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700)),
                      Text(tr('The likeliest lines of 60% or more, one per game when there are enough.'), style: small),
                      const SizedBox(height: 6),
                      for (final p in suggested)
                        Text('${p.playerName} · ${_sideText(p.side, p.line)} ${_marketName(p.market).toLowerCase()} · ${_pct(p.prob)}',
                            style: theme.textTheme.bodySmall),
                      Align(
                        alignment: Alignment.centerRight,
                        child: TextButton(
                          onPressed: () => setState(() => _legs
                            ..clear()
                            ..addAll({for (final p in suggested) p.id: p})),
                          child: Text(tr('Use this parlay')),
                        ),
                      ),
                    ]),
                  ),
                ),
              const SizedBox(height: 8),
              Wrap(spacing: 8, runSpacing: 4, children: [
                FilterChip(
                  label: Text(tr('60% or more')),
                  selected: _strongOnly,
                  onSelected: (v) => setState(() => _strongOnly = v),
                ),
                FilterChip(
                  label: Text(tr('Only with value (EV > 0)')),
                  selected: _valueOnly,
                  onSelected: (v) => setState(() => _valueOnly = v),
                ),
              ]),
              const SizedBox(height: 8),
              if (shown.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 32),
                  child: Text(tr('No picks for the next games yet. They come once the day\'s odds are in.'),
                      textAlign: TextAlign.center),
                ),
              for (final p in shown) _PickCard(p: p, selected: _legs.containsKey(p.id), onToggle: () => _toggle(p)),
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 12),
                child: Text(
                  tr("Candidates, not recommendations. The chance comes from the model that also reads the bookmakers' lines: in the backtest it was a little more accurate than the books, but a return has not been shown yet. Nothing here places or logs a bet."),
                  style: small,
                ),
              ),
            ]),
          );
        },
      ),
    );
  }
}

class _PickCard extends StatelessWidget {
  const _PickCard({required this.p, required this.selected, required this.onToggle});
  final NbaPick p;
  final bool selected;
  final VoidCallback onToggle;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final cs = theme.colorScheme;
    final small = theme.textTheme.bodySmall;
    final open = p.result == null && p.tipoff.isAfter(DateTime.now());
    final result = p.result;
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      color: selected ? cs.secondaryContainer : null,
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: open ? onToggle : null,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(4, 10, 14, 10),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Checkbox(value: selected, onChanged: open ? (_) => onToggle() : null),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(p.team == null ? p.playerName : '${p.playerName} · ${p.team}',
                    style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700)),
                Text('${_sideText(p.side, p.line)} · ${_marketName(p.market)}', style: theme.textTheme.bodyMedium),
                Text('${p.matchup} · ${_when(p.tipoff)}', style: small),
                const SizedBox(height: 4),
                Text(
                  tr('Min odds {min} · best {odds} at {book}',
                      {'min': p.minOdds.toStringAsFixed(2), 'odds': p.odds.toStringAsFixed(2), 'book': _bookName(p.book)}),
                  style: small?.copyWith(fontWeight: FontWeight.w600),
                ),
                Text(
                  tr('Model alone {model} · books {books} ({n}) · EV {ev}', {
                    'model': _pct(p.modelProb),
                    'books': _pct(p.marketProb),
                    'n': p.books,
                    'ev': _signedPct(p.ev),
                  }),
                  style: small,
                ),
                if (result != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(
                      p.actual == null
                          ? _resultText(result)
                          : '${_resultText(result)} · ${_num(p.actual!, 0)} ${_marketName(p.market).toLowerCase()}',
                      style: small?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: result == 'won' ? Colors.green.shade700 : (result == 'lost' ? cs.error : null),
                      ),
                    ),
                  ),
              ]),
            ),
            const SizedBox(width: 8),
            Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
              Text(_pct(p.prob), style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w700)),
              Text(tr('chance'), style: theme.textTheme.labelSmall),
            ]),
          ]),
        ),
      ),
    );
  }
}

/// The picked lines as one parlay: the chance all of them win and the lowest total odds worth taking.
class _ParlayBar extends StatelessWidget {
  const _ParlayBar({required this.legs, required this.onClear});
  final List<NbaPick> legs;
  final VoidCallback onClear;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final cs = theme.colorScheme;
    final small = theme.textTheme.bodySmall;
    final x = nbaParlay(legs);
    return Material(
      color: cs.surfaceContainerHigh,
      elevation: 6,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 10, 8, 10),
          child: Row(children: [
            Expanded(
              child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(
                  legs.length == 1
                      ? tr('Single: chance {p}', {'p': _pct(x.prob)})
                      : tr('Parlay of {n}: chance {p}', {'n': legs.length, 'p': _pct(x.prob)}),
                  style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700),
                ),
                Text(
                  tr('Min odds {min} · best odds found {odds}',
                      {'min': x.minOdds.toStringAsFixed(2), 'odds': x.odds.toStringAsFixed(2)}),
                  style: small,
                ),
                if (x.related)
                  Text(
                    tr('Lines from the same game or player move together, so this chance is only a rough guide.'),
                    style: small?.copyWith(color: cs.tertiary),
                  ),
              ]),
            ),
            TextButton(onPressed: onClear, child: Text(tr('Clear'))),
          ]),
        ),
      ),
    );
  }
}

/// How the picks of record really did, graded against the box score, beside the backtest's evidence.
class NbaPicksRecordPage extends StatefulWidget {
  const NbaPicksRecordPage({super.key, required this.api});
  final NbaApi api;

  @override
  State<NbaPicksRecordPage> createState() => _NbaPicksRecordPageState();
}

class _NbaPicksRecordPageState extends State<NbaPicksRecordPage> {
  int _days = 30;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final small = theme.textTheme.bodySmall;
    return Scaffold(
      appBar: AppBar(title: Text(tr('Record of the picks'))),
      body: _Loader<NbaRecord>(
        key: ValueKey(_days),
        load: () => widget.api.record(days: _days),
        build: (context, r, reload) {
          String bucketName(String n) => switch (n) {
                'all' => tr('All'),
                'top5' => tr('Top 5 of each day'),
                'ev>0' => 'EV > 0',
                'ev>5%' => 'EV > 5%',
                _ => NbaApi.markets.contains(n) ? _marketName(n) : n,
              };
          Widget row(List<String> cells, {bool head = false}) {
            final style = head ? theme.textTheme.labelSmall : small;
            return Padding(
              padding: const EdgeInsets.symmetric(vertical: 3),
              child: Row(children: [
                Expanded(flex: 4, child: Text(cells[0], style: style)),
                for (final c in cells.skip(1)) Expanded(flex: 3, child: Text(c, style: style, textAlign: TextAlign.end)),
              ]),
            );
          }

          Widget table(String title, List<NbaBucket> buckets) => Card(
                margin: const EdgeInsets.only(bottom: 12),
                child: Padding(
                  padding: const EdgeInsets.all(14),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(title, style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700)),
                    const SizedBox(height: 6),
                    row([tr('Group'), tr('W-L-P'), tr('Hit'), tr('Said'), tr('Return')], head: true),
                    for (final b in buckets)
                      row([
                        bucketName(b.name),
                        '${b.won}-${b.lost}-${b.push}',
                        b.hitRate == null ? '-' : _pct(b.hitRate!),
                        b.meanProb == null ? '-' : _pct(b.meanProb!),
                        b.roi == null ? '-' : _signedPct(b.roi!),
                      ]),
                  ]),
                ),
              );
          final all = r.byEv.isEmpty ? null : r.byEv.first;
          final bt = r.backtest;
          return ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 24), children: [
            Text(
              tr('Each pick is saved before the game and graded against the box score: won, lost, push (the stat landed on the line) or void (he didn\'t play).'),
              style: theme.textTheme.bodyMedium,
            ),
            const SizedBox(height: 8),
            Wrap(spacing: 8, children: [
              for (final d in const [7, 30, 90, 365])
                ChoiceChip(
                  label: Text(tr('{n} days', {'n': d})),
                  selected: _days == d,
                  onSelected: (_) => setState(() => _days = d),
                ),
            ]),
            const SizedBox(height: 12),
            if (all == null || all.n == 0)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 16),
                child: Text(tr('No graded picks in these days yet.'), textAlign: TextAlign.center),
              )
            else ...[
              Text(
                tr('{n} picks: {won} won, {lost} lost, {push} push, {void} void.',
                    {'n': all.n, 'won': all.won, 'lost': all.lost, 'push': all.push, 'void': all.voided}),
                style: theme.textTheme.bodyMedium?.copyWith(fontWeight: FontWeight.w600),
              ),
              const SizedBox(height: 8),
              table(tr('By value'), r.byEv),
              table(tr('By chance'), r.byProb),
              table(tr('By market'), r.byMarket),
              Text(tr('Hit: share won of won + lost. Said: the average chance given. Return: per 1 unit at the odds found.'),
                  style: small),
            ],
            if (bt != null && bt.roi != null) ...[
              const SizedBox(height: 16),
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(14),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(tr('The backtest'), style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700)),
                    if (bt.from != null && bt.to != null)
                      Text(tr('Past games, {from} to {to}', {'from': bt.from, 'to': bt.to}), style: small),
                    const SizedBox(height: 6),
                    Text(
                      tr('Return at EV above 5%: {roi} ({low} to {high}), {n} bets.', {
                        'roi': _signedPct(bt.roi!),
                        'low': bt.roiLow == null ? '?' : _signedPct(bt.roiLow!),
                        'high': bt.roiHigh == null ? '?' : _signedPct(bt.roiHigh!),
                        'n': NumberFormat.decimalPattern().format(bt.bets ?? 0),
                      }),
                      style: small,
                    ),
                    if (bt.brierDiff != null)
                      Text(
                        bt.brierDiffHigh != null && bt.brierDiffHigh! < 0
                            ? tr('Accuracy against the books: a little better.')
                            : tr('Accuracy against the books: not better.'),
                        style: small,
                      ),
                    const SizedBox(height: 6),
                    Text(
                      tr('On the best-timed lines the return was not shown. The record above is the real test.'),
                      style: small?.copyWith(color: theme.colorScheme.onSurfaceVariant),
                    ),
                  ]),
                ),
              ),
            ],
          ]);
        },
      ),
    );
  }
}
