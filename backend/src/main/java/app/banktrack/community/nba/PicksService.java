package app.banktrack.community.nba;

import app.banktrack.community.service.ApiException;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * The day's candidate lines from the NBA engine (nba.picks) and their running record. Read-only: the engine
 * writes the picks; nothing here places, sizes or logs a bet, and nothing touches the bankroll.
 *
 * <p>The pick of record for a player prop is the latest one written before tip-off. Once the game is final it is
 * graded against the box score: won, lost, push (the stat landed on the line), or void (he didn't play, the stake
 * comes back).
 */
@Service
public class PicksService {
    static final String NOTE = "Candidates, not recommendations. The chance comes from the model that also reads the "
            + "bookmakers' lines; in the backtest it was about as accurate as the books and a little better, but a "
            + "return has not been shown on the best-timed lines. Min odds = 1 / chance: below that price there is no "
            + "value. The record below is what these picks really did.";

    private final JdbcTemplate jdbc;
    private final Clock clock;

    public PicksService(JdbcTemplate jdbc, Clock clock) {
        this.jdbc = jdbc;
        this.clock = clock;
    }

    public record Pick(long id, String gameId, Instant tipoffAt, String gameStatus, String matchup, String playerId,
                       String playerName, String team, String market, String side, double line, double prob,
                       double probPush, double modelProb, double marketProb, double minOdds, String book, double odds,
                       double ev, int books, Instant createdAt, Double actual, String result) {}

    public record Picks(List<Pick> picks, Instant updatedAt, String note) {}

    public record Bucket(String name, int n, int won, int lost, int push, int voided, Double hitRate, Double meanProb,
                         Double roi) {}

    public record Evidence(String runId, String from, String to, Double roi, Double roiLow, Double roiHigh, Integer bets,
                           Double brierDiff, Double brierDiffLow, Double brierDiffHigh) {}

    public record Record(int days, List<Bucket> byEv, List<Bucket> byProb, List<Bucket> byMarket, Evidence backtest,
                         String note) {}

    // ------------------------------------------------------------------ picks

    private static final String PICKS = """
            select x.id, x.game_id, g.tipoff_at, g.status, h.abbreviation, a.abbreviation, x.player_id, pl.name,
                   t.abbreviation, x.market, x.side, x.line, x.prob, x.prob_push, x.model_prob, x.market_prob,
                   x.min_odds, x.book, x.odds, x.ev, x.books, x.created_at,
                   pg.did_not_play, pg.points, pg.rebounds, pg.assists
            from (select p.*, row_number() over (partition by p.game_id, p.player_id, p.market
                                                 order by p.created_at desc, p.id desc) rn
                  from nba.picks p join nba.games gg on gg.game_id = p.game_id
                  where p.created_at < gg.tipoff_at and gg.tipoff_at > ? and gg.tipoff_at <= ?) x
            join nba.games g on g.game_id = x.game_id
            join nba.teams h on h.team_id = g.home_team_id join nba.teams a on a.team_id = g.away_team_id
            join nba.players pl on pl.player_id = x.player_id
            left join nba.player_games pg on pg.game_id = x.game_id and pg.player_id = x.player_id
            left join nba.teams t on t.team_id = pg.team_id
            where x.rn = 1""";

    // Text blocks drop their common indent: the leading space before "and" is written out, or the
    // query reads "x.rn = 1and not exists", which H2 accepts and PostgreSQL refuses.
    private static final String WITHDRAWN = " " + """
            and not exists (select 1 from nba.player_availability a
                             where a.game_id = x.game_id and a.player_id = x.player_id
                               and a.reported_at > x.created_at
                               and (a.status = 'out' or coalesce(a.play_probability, 1) < 0.5)
                               and a.reported_at = (select max(b.reported_at) from nba.player_availability b
                                                    where b.game_id = x.game_id and b.player_id = x.player_id))""";

    static final String UPCOMING = PICKS + WITHDRAWN + " order by x.prob desc, x.id";

    private static Pick pick(ResultSet rs) throws SQLException {
        String status = rs.getString(4), market = rs.getString(10), side = rs.getString(11);
        double line = rs.getDouble(12);
        Double actual = null;
        String result = null;
        if ("final".equals(status)) {
            Boolean dnp = (Boolean) rs.getObject(23, Boolean.class);
            Integer v = (Integer) rs.getObject(switch (market) {
                case "points" -> 24;
                case "rebounds" -> 25;
                default -> 26;
            }, Integer.class);
            if (dnp == null || dnp || v == null) {
                result = "void";
            } else {
                actual = v.doubleValue();
                result = actual == line ? "push" : (actual > line) == side.equals("over") ? "won" : "lost";
            }
        }
        return new Pick(rs.getLong(1), rs.getString(2), instant(rs, 3), status, rs.getString(6) + " @ " + rs.getString(5),
                rs.getString(7), rs.getString(8), rs.getString(9), market, side, line, rs.getDouble(13),
                rs.getDouble(14), rs.getDouble(15), rs.getDouble(16), rs.getDouble(17), rs.getString(18),
                rs.getDouble(19), rs.getDouble(20), rs.getInt(21), instant(rs, 22), actual, result);
    }

    /** Picks for games from a few hours ago (on now) to `hours` ahead, the highest chance first. */
    public Picks upcoming(int hours) {
        if (hours < 1 || hours > 168) throw new ApiException(HttpStatus.BAD_REQUEST, "hours must be 1 to 168.");
        Instant now = clock.instant();
        // A player reported out (or doubtful) after his pick was saved leaves the list; his pick, if it
        // stays the pick of record, is graded void when he doesn't play.
        List<Pick> out = new ArrayList<>(jdbc.query(UPCOMING,
                (rs, i) -> pick(rs), ts(now.minus(Duration.ofHours(4))), ts(now.plus(Duration.ofHours(hours)))));
        Instant updated = jdbc.query("select max(created_at) from nba.picks", rs -> rs.next() ? instant(rs, 1) : null);
        return new Picks(out, updated, NOTE);
    }

    // ------------------------------------------------------------------ record

    /** How the picks of record did over the last `days`, graded against the box score. */
    public Record record(int days) {
        if (days < 1 || days > 3650) throw new ApiException(HttpStatus.BAD_REQUEST, "days must be 1 to 3650.");
        Instant now = clock.instant();
        List<Pick> graded = jdbc.query(PICKS + " and g.status = 'final' order by g.tipoff_at, x.id",
                (rs, i) -> pick(rs), ts(now.minus(Duration.ofDays(days))), ts(now));
        // The likeliest 5 of each day (US Eastern date of tip-off), as the screen lists them.
        Map<java.time.LocalDate, List<Pick>> byDay = new LinkedHashMap<>();
        for (Pick p : graded) {
            byDay.computeIfAbsent(p.tipoffAt().atZone(java.time.ZoneId.of("America/New_York")).toLocalDate(),
                    d -> new ArrayList<>()).add(p);
        }
        java.util.Set<Long> top = new java.util.HashSet<>();
        for (List<Pick> day : byDay.values()) {
            day.stream().sorted(java.util.Comparator.comparingDouble(Pick::prob).reversed().thenComparingLong(Pick::id))
                    .limit(5).forEach(p -> top.add(p.id()));
        }
        List<Bucket> byEv = List.of(bucket("all", graded, p -> true), bucket("top5", graded, p -> top.contains(p.id())),
                bucket("ev>0", graded, p -> p.ev() > 0), bucket("ev>5%", graded, p -> p.ev() > 0.05));
        List<Bucket> byProb = List.of(bucket("50-55%", graded, p -> p.prob() < 0.55),
                bucket("55-60%", graded, p -> p.prob() >= 0.55 && p.prob() < 0.60),
                bucket("60-65%", graded, p -> p.prob() >= 0.60 && p.prob() < 0.65),
                bucket("65%+", graded, p -> p.prob() >= 0.65));
        List<Bucket> byMarket = new ArrayList<>();
        for (String m : List.of("points", "rebounds", "assists")) byMarket.add(bucket(m, graded, p -> p.market().equals(m)));
        return new Record(days, byEv, byProb, byMarket, evidence(), NOTE);
    }

    private static Bucket bucket(String name, List<Pick> all, java.util.function.Predicate<Pick> keep) {
        int won = 0, lost = 0, push = 0, voided = 0;
        double profit = 0, probSum = 0;
        for (Pick p : all) {
            if (!keep.test(p)) continue;
            switch (p.result()) {
                case "won" -> { won++; profit += p.odds() - 1; }
                case "lost" -> { lost++; profit -= 1; }
                case "push" -> push++;
                default -> voided++;
            }
            if (!"void".equals(p.result())) probSum += p.prob();
        }
        int decided = won + lost, staked = won + lost + push;
        return new Bucket(name, won + lost + push + voided, won, lost, push, voided,
                decided == 0 ? null : round((double) won / decided), staked == 0 ? null : round(probSum / staked),
                staked == 0 ? null : round(profit / staked));
    }

    /** The backtest of the model that reads the market: return at EV above 5% and accuracy against the books. */
    private Evidence evidence() {
        Object[] run = jdbc.query("""
                select run_id, from_date, to_date from nba.backtest_runs where model_name = 'market-stacked' and status = 'ok'
                order by finished_at desc, run_id desc limit 1""",
                rs -> rs.next() ? new Object[] {rs.getString(1), rs.getString(2), rs.getString(3)} : null);
        if (run == null) return null;
        Map<String, Object[]> m = new LinkedHashMap<>();
        jdbc.query("select slice, metric, metric_value, ci_low, ci_high, n from nba.backtest_metrics where run_id = ? and market = 'all'",
                rs -> {
                    m.put(rs.getString(1) + "/" + rs.getString(2), new Object[] {rs.getDouble(3),
                            rs.getObject(4, Double.class), rs.getObject(5, Double.class), rs.getInt(6)});
                }, run[0]);
        Object[] roi = m.get("ev>0.05/roi"), brier = m.get("lines/brier_diff");
        return new Evidence((String) run[0], (String) run[1], (String) run[2],
                roi == null ? null : (Double) roi[0], roi == null ? null : (Double) roi[1],
                roi == null ? null : (Double) roi[2], roi == null ? null : (Integer) roi[3],
                brier == null ? null : (Double) brier[0], brier == null ? null : (Double) brier[1],
                brier == null ? null : (Double) brier[2]);
    }

    // ------------------------------------------------------------------ helpers

    private static double round(double v) {
        return Math.round(v * 10000) / 10000.0;
    }

    private static OffsetDateTime ts(Instant t) {
        return t.atOffset(ZoneOffset.UTC);
    }

    private static Instant instant(ResultSet rs, int col) throws SQLException {
        OffsetDateTime t = rs.getObject(col, OffsetDateTime.class);
        return t == null ? null : t.toInstant();
    }
}
