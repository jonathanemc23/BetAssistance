package app.banktrack.community.nba;

import app.banktrack.community.service.ApiException;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

/**
 * Reads what the NBA engine (nba/) writes in the nba schema. Nothing here writes: predictions, models and
 * backtests come from the engine, and nothing touches bets, stakes or the bankroll.
 *
 * <p>Every distribution is "if he plays"; the chance that he plays (from an availability report) is given beside
 * it, since books usually void a prop when the player doesn't play.
 */
@Service
public class NbaService {
    public static final List<String> MARKETS = List.of("minutes", "points", "rebounds", "assists");
    /** Above this P(Over), the backtest found it came true 2 to 3 points less often than stated: it comes with a caution. */
    static final double CAUTION_ABOVE = 0.60;
    static final int RECENT_GAMES = 10;
    static final String NOTE = "Measures of prediction quality only. There are no betting odds here, so nothing "
            + "says whether any bet is profitable.";

    private final JdbcTemplate jdbc;
    private final Clock clock;
    private final ObjectMapper json = new ObjectMapper();

    public NbaService(JdbcTemplate jdbc, Clock clock) {
        this.jdbc = jdbc;
        this.clock = clock;
    }

    // ------------------------------------------------------------------ shapes

    public record Team(String teamId, String abbreviation, String name) {}

    public record Game(String gameId, int season, String seasonType, Instant tipoffAt, String status, Team home,
                       Team away, Integer homeScore, Integer awayScore) {}

    public record GameSummary(Game game, int playersPredicted, Instant predictedAt) {}

    public record Games(List<GameSummary> games, Instant dataUpdatedAt) {}

    public record Availability(long id, String status, Double minutesCap, Double playProbability, String note,
                               Instant reportedAt) {}

    public record Summary(double mean, double median, Double p10, Double p90) {}

    public record PlayerRow(String playerId, String name, String position, Availability availability,
                            double playProbability, String dataQuality, Instant predictedAt,
                            Map<String, Summary> markets) {}

    public record TeamPlayers(Team team, List<PlayerRow> players) {}

    public record GameDetail(Game game, List<TeamPlayers> teams, String note) {}

    public record Model(String name, String family, String version, Instant trainedTo, Instant trainedAt, String status) {}

    public record Forecast(String market, double mean, double median, Double p10, Double p90, String distribution,
                           JsonNode pmf, List<Double> minutesQuantiles, JsonNode features, Model model,
                           Instant predictedAt, Instant asOf, String dataQuality, double playProbability) {}

    public record Line(Instant tipoffAt, String opponent, boolean home, boolean starter, boolean didNotPlay,
                       Double minutes, Integer points, Integer rebounds, Integer assists) {}

    public record PlayerDetail(Game game, String playerId, String name, String position, String teamId,
                               Availability availability, Map<String, Forecast> markets, List<Line> recent,
                               String note) {}

    public record Calibration(double predictedOver, double observedOver, int n) {}

    public record LineResult(String market, double line, double over, double under, double push,
                             double playProbability, Instant predictedAt, String modelVersion,
                             Calibration backtest, String caution, Pricing pricing) {}

    /**
     * The odds the user typed, against the model. EV per 1 unit staked, if he plays. evBacktest uses how often
     * Over actually came true in the backtest at this probability instead of the model's own number, when known.
     */
    public record PricedSide(double odds, double implied, Double fair, double edge, double ev, Double evBacktest) {}

    public record Pricing(PricedSide over, PricedSide under, Double margin) {}

    public record Interval(double value, Double low, Double high) {}

    public record Backtest(String runId, String from, String to, int rows, Map<String, Double> metrics,
                           Map<String, Interval> vsBaseline, Map<String, Map<String, Double>> bySlice,
                           List<Calibration> calibration) {}

    public record MarketModel(String market, Model model, Backtest backtest) {}

    public record Models(List<MarketModel> markets, String note) {}

    // ------------------------------------------------------------------ games

    private static final String GAME_SQL = """
            select g.game_id, g.season, g.season_type, g.tipoff_at, g.status, g.home_score, g.away_score,
                   h.team_id, h.abbreviation, h.name, a.team_id, a.abbreviation, a.name
            from nba.games g join nba.teams h on h.team_id = g.home_team_id join nba.teams a on a.team_id = g.away_team_id
            """;

    private static Game game(ResultSet rs) throws SQLException {
        return new Game(rs.getString(1), rs.getInt(2), rs.getString(3), instant(rs, 4), rs.getString(5),
                new Team(rs.getString(8), rs.getString(9), rs.getString(10)),
                new Team(rs.getString(11), rs.getString(12), rs.getString(13)),
                (Integer) rs.getObject(6, Integer.class), (Integer) rs.getObject(7, Integer.class));
    }

    /** Games from a few hours ago (they may be on now) to `hours` ahead, earliest first. */
    public Games games(int hours) {
        if (hours < 1 || hours > 168) throw new ApiException(HttpStatus.BAD_REQUEST, "hours must be 1 to 168.");
        Instant now = clock.instant();
        List<Game> games = jdbc.query(GAME_SQL + " where g.tipoff_at > ? and g.tipoff_at <= ? order by g.tipoff_at, g.game_id",
                (rs, i) -> game(rs), ts(now.minus(Duration.ofHours(4))), ts(now.plus(Duration.ofHours(hours))));
        Map<String, Object[]> counts = new LinkedHashMap<>();
        if (!games.isEmpty()) {
            String in = String.join(",", games.stream().map(g -> "?").toList());
            jdbc.query("select game_id, count(distinct player_id), max(predicted_at) from nba.predictions"
                            + " where not backtest and game_id in (" + in + ") group by game_id",
                    rs -> { counts.put(rs.getString(1), new Object[] {rs.getInt(2), instant(rs, 3)}); },
                    games.stream().map(Game::gameId).toArray());
        }
        List<GameSummary> out = games.stream().map(g -> {
            Object[] c = counts.get(g.gameId());
            return new GameSummary(g, c == null ? 0 : (int) c[0], c == null ? null : (Instant) c[1]);
        }).toList();
        Instant updated = jdbc.query("select max(final_at) from nba.games", rs -> rs.next() ? instant(rs, 1) : null);
        return new Games(out, updated);
    }

    Game game(String gameId) {
        List<Game> g = jdbc.query(GAME_SQL + " where g.game_id = ?", (rs, i) -> game(rs), gameId);
        if (g.isEmpty()) throw ApiException.notFound("No such game.");
        return g.get(0);
    }

    // ------------------------------------------------------------------ one game

    /** The latest report per player for this game (reports are insert-only; the newest one stands). */
    private Map<String, Availability> availability(String gameId, String playerId) {
        Map<String, Availability> out = new LinkedHashMap<>();
        jdbc.query("""
                select player_id, id, status, minutes_cap, play_probability, note, reported_at from (
                    select a.*, row_number() over (partition by player_id order by reported_at desc, id desc) rn
                    from nba.player_availability a where game_id = ? and (cast(? as varchar(40)) is null or player_id = ?)) x
                where rn = 1""", rs -> {
            out.put(rs.getString(1), new Availability(rs.getLong(2), rs.getString(3), (Double) rs.getObject(4, Double.class),
                    (Double) rs.getObject(5, Double.class), rs.getString(6), instant(rs, 7)));
        }, gameId, playerId, playerId);
        return out;
    }

    private static final String LATEST = """
            select * from (
                select p.*, row_number() over (partition by p.player_id, p.market order by p.predicted_at desc, p.id desc) rn
                from nba.predictions p where p.game_id = ? and not p.backtest and (cast(? as varchar(40)) is null or p.player_id = ?)) x
            where rn = 1""";

    public GameDetail gameDetail(String gameId) {
        Game g = game(gameId);
        Map<String, Availability> reports = availability(gameId, null);
        Map<String, PlayerRow> rows = new LinkedHashMap<>();
        Map<String, String> teamOf = new LinkedHashMap<>();
        jdbc.query("select x.*, pl.name pname, pl.position from (" + LATEST + ") x join nba.players pl on pl.player_id = x.player_id"
                + " order by x.player_id", rs -> {
            String pid = rs.getString("player_id");
            PlayerRow r = rows.computeIfAbsent(pid, k -> {
                try {
                    return new PlayerRow(pid, rs.getString("pname"), rs.getString("position"), reports.get(pid),
                            rs.getDouble("play_probability"), rs.getString("data_quality"), instant(rs, "predicted_at"),
                            new LinkedHashMap<>());
                } catch (SQLException e) {
                    throw new IllegalStateException(e);
                }
            });
            r.markets().put(rs.getString("market"), new Summary(rs.getDouble("mean"), rs.getDouble("median"),
                    (Double) rs.getObject("p10", Double.class), (Double) rs.getObject("p90", Double.class)));
        }, gameId, null, null);
        // Which team each player is on: his latest line before this game.
        teams(g, rows.keySet(), reports.keySet()).forEach(teamOf::put);
        // Players reported out have no prediction, but the screen lists them.
        for (var e : reports.entrySet()) {
            if (rows.containsKey(e.getKey())) continue;
            String[] p = jdbc.query("select name, position from nba.players where player_id = ?",
                    rs -> rs.next() ? new String[] {rs.getString(1), rs.getString(2)} : null, e.getKey());
            if (p != null) rows.put(e.getKey(), new PlayerRow(e.getKey(), p[0], p[1], e.getValue(),
                    "out".equals(e.getValue().status()) ? 0 : 1, null, null, Map.of()));
        }
        List<TeamPlayers> teams = new ArrayList<>();
        for (Team t : List.of(g.away(), g.home())) {
            List<PlayerRow> ps = rows.values().stream().filter(r -> t.teamId().equals(teamOf.get(r.playerId())))
                    .sorted((a, b) -> Double.compare(minutes(b), minutes(a))).toList();
            teams.add(new TeamPlayers(t, ps));
        }
        return new GameDetail(g, teams, NOTE);
    }

    private static double minutes(PlayerRow r) {
        Summary s = r.markets().get("minutes");
        return s == null ? -1 : s.mean();
    }

    /** Each player's team for this game: the team of his latest line before tip-off (or after, if none before). */
    private Map<String, String> teams(Game g, Set<String> a, Set<String> b) {
        Map<String, String> out = new LinkedHashMap<>();
        for (String pid : concat(a, b)) {
            String team = jdbc.query("""
                    select pg.team_id from nba.player_games pg join nba.games gg on gg.game_id = pg.game_id
                    where pg.player_id = ? and pg.team_id in (?, ?)
                    order by case when gg.tipoff_at < ? then 0 else 1 end, gg.tipoff_at desc limit 1""",
                    rs -> rs.next() ? rs.getString(1) : null, pid, g.home().teamId(), g.away().teamId(), ts(g.tipoffAt()));
            if (team != null) out.put(pid, team);
        }
        return out;
    }

    private static List<String> concat(Set<String> a, Set<String> b) {
        List<String> out = new ArrayList<>(a);
        for (String s : b) if (!a.contains(s)) out.add(s);
        return out;
    }

    // ------------------------------------------------------------------ one player in one game

    public PlayerDetail playerDetail(String gameId, String playerId) {
        Game g = game(gameId);
        String[] p = jdbc.query("select name, position from nba.players where player_id = ?",
                rs -> rs.next() ? new String[] {rs.getString(1), rs.getString(2)} : null, playerId);
        if (p == null) throw ApiException.notFound("No such player.");
        Map<String, Forecast> markets = forecasts(gameId, playerId);
        String team = teams(g, Set.of(playerId), Set.of()).get(playerId);
        if (team == null && markets.isEmpty()) throw ApiException.notFound("This player is not in this game.");
        List<Line> recent = jdbc.query("""
                select gg.tipoff_at, t.abbreviation, pg.home, pg.starter, pg.did_not_play, pg.minutes, pg.points,
                       pg.rebounds, pg.assists
                from nba.player_games pg join nba.games gg on gg.game_id = pg.game_id
                join nba.teams t on t.team_id = pg.opponent_id
                where pg.player_id = ? and pg.available_at < ? order by gg.tipoff_at desc limit ?""",
                (rs, i) -> new Line(instant(rs, 1), rs.getString(2), rs.getBoolean(3), rs.getBoolean(4), rs.getBoolean(5),
                        (Double) rs.getObject(6, Double.class), (Integer) rs.getObject(7, Integer.class),
                        (Integer) rs.getObject(8, Integer.class), (Integer) rs.getObject(9, Integer.class)),
                playerId, ts(g.tipoffAt()), RECENT_GAMES);
        return new PlayerDetail(g, playerId, p[0], p[1], team, availability(gameId, playerId).get(playerId), markets,
                recent, NOTE);
    }

    private Map<String, Forecast> forecasts(String gameId, String playerId) {
        Map<String, Forecast> out = new LinkedHashMap<>();
        jdbc.query("select x.*, m.family, m.trained_to, m.trained_at, m.status mstatus from (" + LATEST + ") x"
                + " join nba.models m on m.name = x.model_name and m.version = x.model_version", rs -> {
            String market = rs.getString("market");
            JsonNode params = parse(rs.getString("dist_params_json"));
            List<Double> grid = null;
            if (params != null && params.has("q")) {
                grid = new ArrayList<>();
                for (JsonNode v : params.get("q")) grid.add(v.asDouble());
            }
            out.put(market, new Forecast(market, rs.getDouble("mean"), rs.getDouble("median"),
                    (Double) rs.getObject("p10", Double.class), (Double) rs.getObject("p90", Double.class),
                    rs.getString("distribution"), parse(rs.getString("pmf_json")), grid,
                    parse(rs.getString("features_json")),
                    new Model(rs.getString("model_name"), rs.getString("family"), rs.getString("model_version"),
                            instant(rs, "trained_to"), instant(rs, "trained_at"), rs.getString("mstatus")),
                    instant(rs, "predicted_at"), instant(rs, "as_of"), rs.getString("data_quality"),
                    rs.getDouble("play_probability")));
        }, gameId, playerId, playerId);
        // Always in the same order.
        Map<String, Forecast> ordered = new LinkedHashMap<>();
        for (String m : MARKETS) if (out.containsKey(m)) ordered.put(m, out.get(m));
        return ordered;
    }

    // ------------------------------------------------------------------ a line the user types

    public LineResult line(String gameId, String playerId, String market, double line) {
        return line(gameId, playerId, market, line, null, null);
    }

    public LineResult line(String gameId, String playerId, String market, double line, Double overOdds, Double underOdds) {
        for (Double o : new Double[] {overOdds, underOdds}) {
            if (o != null && (!Double.isFinite(o) || o <= 1 || o > 100)) {
                throw new ApiException(HttpStatus.BAD_REQUEST, "odds must be decimal odds above 1 and up to 100.");
            }
        }
        if (!MARKETS.contains(market)) throw new ApiException(HttpStatus.BAD_REQUEST, "market must be one of " + MARKETS + ".");
        if (!Double.isFinite(line) || line < 0 || line > 200) throw new ApiException(HttpStatus.BAD_REQUEST, "line must be 0 to 200.");
        game(gameId);
        Forecast f = forecasts(gameId, playerId).get(market);
        if (f == null) throw ApiException.notFound("No prediction for this player, game and market.");
        Probabilities.Split s;
        if ("minutes".equals(market)) {
            s = Probabilities.minutes(f.minutesQuantiles().stream().mapToDouble(Double::doubleValue).toArray(), line);
        } else {
            JsonNode pmf = f.pmf();
            double[] p = new double[pmf.get("p").size()];
            for (int i = 0; i < p.length; i++) p[i] = pmf.get("p").get(i).asDouble();
            s = Probabilities.counts(pmf.get("from").asInt(), p, line);
        }
        Calibration cal = calibrationAt(market, f.model().version(), s.over());
        // Only P(Over) ran high in the backtest; P(Over) below 40% (a likely Under) held.
        String caution = s.over() > CAUTION_ABOVE ? "over_above_60" : null;
        return new LineResult(market, line, round(s.over()), round(s.under()), round(s.push()), f.playProbability(),
                f.predictedAt(), f.model().version(), cal, caution, pricing(s, cal, overOdds, underOdds));
    }

    private static Pricing pricing(Probabilities.Split s, Calibration cal, Double overOdds, Double underOdds) {
        if (overOdds == null && underOdds == null) return null;
        Double margin = null, fairOver = null, fairUnder = null;
        if (overOdds != null && underOdds != null) {
            margin = Probabilities.margin(overOdds, underOdds);
            double total = 1 / overOdds + 1 / underOdds;
            fairOver = (1 / overOdds) / total;
            fairUnder = (1 / underOdds) / total;
        }
        // The backtest's observed rate of Over, with the model's push chance kept.
        Double seenOver = cal == null ? null : Math.min(cal.observedOver(), 1 - s.push());
        PricedSide over = null, under = null;
        if (overOdds != null) {
            var o = Probabilities.side(s.over(), s.under(), overOdds, fairOver);
            Double bt = seenOver == null ? null : round(seenOver * (overOdds - 1) - (1 - seenOver - s.push()));
            over = new PricedSide(o.odds(), round(o.implied()), fairOver == null ? null : round(fairOver), round(o.edge()),
                    round(o.ev()), bt);
        }
        if (underOdds != null) {
            var u = Probabilities.side(s.under(), s.over(), underOdds, fairUnder);
            Double bt = seenOver == null ? null : round((1 - seenOver - s.push()) * (underOdds - 1) - seenOver);
            under = new PricedSide(u.odds(), round(u.implied()), fairUnder == null ? null : round(fairUnder), round(u.edge()),
                    round(u.ev()), bt);
        }
        return new Pricing(over, under, margin == null ? null : round(margin));
    }

    /** How often Over came true in the backtest when this model said about this much. */
    private Calibration calibrationAt(String market, String version, double over) {
        for (Calibration c : calibration(latestRun(version), market)) {
            int bin = Math.min((int) (over * 10), 9);
            if (Math.min((int) (c.predictedOver() * 10), 9) == bin) return c;
        }
        return null;
    }

    // ------------------------------------------------------------------ models and their backtest

    public Models models() {
        List<MarketModel> out = new ArrayList<>();
        for (String market : MARKETS) {
            List<Model> m = jdbc.query("""
                    select name, family, version, trained_to, trained_at, status from nba.models
                    where name = ? and status = 'production' order by trained_at desc limit 1""",
                    (rs, i) -> new Model(rs.getString(1), rs.getString(2), rs.getString(3), instant(rs, 4),
                            instant(rs, 5), rs.getString(6)), market);
            if (m.isEmpty()) {
                out.add(new MarketModel(market, null, null));
                continue;
            }
            out.add(new MarketModel(market, m.get(0), backtest(latestRun(m.get(0).version()), market)));
        }
        return new Models(out, NOTE);
    }

    private String latestRun(String version) {
        return jdbc.query("""
                select run_id from nba.backtest_runs where model_version = ? and status = 'ok'
                order by finished_at desc, run_id desc limit 1""", rs -> rs.next() ? rs.getString(1) : null, version);
    }

    private Backtest backtest(String runId, String market) {
        if (runId == null) return null;
        Object[] run = jdbc.query("select from_date, to_date from nba.backtest_runs where run_id = ?",
                rs -> rs.next() ? new Object[] {rs.getString(1), rs.getString(2)} : null, runId);
        Map<String, Double> all = new LinkedHashMap<>();
        Map<String, Interval> vs = new LinkedHashMap<>();
        Map<String, Map<String, Double>> slices = new LinkedHashMap<>();
        int[] rows = {0};
        jdbc.query("""
                select slice, metric, metric_value, ci_low, ci_high, n from nba.backtest_metrics
                where run_id = ? and market = ? order by slice, metric""", rs -> {
            String slice = rs.getString(1), metric = rs.getString(2);
            double v = rs.getDouble(3);
            if (slice.equals("all")) {
                all.put(metric, v);
                rows[0] = rs.getInt(6);
            } else if (slice.equals("vs_baseline")) {
                vs.put(metric, new Interval(v, (Double) rs.getObject(4, Double.class), (Double) rs.getObject(5, Double.class)));
            } else if (!slice.startsWith("p_over_bin=")) {
                slices.computeIfAbsent(slice, k -> new LinkedHashMap<>()).put(metric, v);
            }
        }, runId, market);
        return new Backtest(runId, (String) run[0], (String) run[1], rows[0], all, vs, slices, calibration(runId, market));
    }

    private List<Calibration> calibration(String runId, String market) {
        if (runId == null) return List.of();
        Map<String, double[]> bins = new java.util.TreeMap<>((a, b) -> Integer.compare(binOf(a), binOf(b)));
        jdbc.query("""
                select slice, metric, metric_value, n from nba.backtest_metrics
                where run_id = ? and market = ? and slice like 'p_over_bin=%'""", rs -> {
            double[] b = bins.computeIfAbsent(rs.getString(1), k -> new double[3]);
            b["predicted".equals(rs.getString(2)) ? 0 : 1] = rs.getDouble(3);
            b[2] = rs.getInt(4);
        }, runId, market);
        return bins.values().stream().map(b -> new Calibration(round(b[0]), round(b[1]), (int) b[2])).toList();
    }

    private static int binOf(String slice) {
        return Integer.parseInt(slice.substring(slice.indexOf('=') + 1));
    }

    // ------------------------------------------------------------------ helpers

    private JsonNode parse(String text) {
        return text == null ? null : json.readTree(text);
    }

    private static double round(double v) {
        return Math.round(v * 10000) / 10000.0;
    }

    private static OffsetDateTime ts(Instant t) {
        return t.atOffset(java.time.ZoneOffset.UTC);
    }

    private static Instant instant(ResultSet rs, int col) throws SQLException {
        OffsetDateTime t = rs.getObject(col, OffsetDateTime.class);
        return t == null ? null : t.toInstant();
    }

    private static Instant instant(ResultSet rs, String col) throws SQLException {
        OffsetDateTime t = rs.getObject(col, OffsetDateTime.class);
        return t == null ? null : t.toInstant();
    }
}
