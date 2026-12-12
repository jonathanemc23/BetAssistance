package app.banktrack.community.nba;

import static org.hamcrest.Matchers.closeTo;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.nullValue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class PicksApiTest {
    @Autowired MockMvc mvc;
    @Autowired JdbcTemplate jdbc;

    static final Instant NOW = Instant.now().truncatedTo(ChronoUnit.SECONDS);

    static OffsetDateTime at(Instant t) {
        return t.atOffset(ZoneOffset.UTC);
    }

    MockHttpServletRequestBuilder as(MockHttpServletRequestBuilder req) {
        return req.header("X-Dev-User", "ana");
    }

    long prediction(String player, String game) {
        jdbc.update("""
                insert into nba.predictions (player_id, game_id, market, model_name, model_version, predicted_at, as_of,
                    mean, median, distribution, dist_params_json, pmf_json, features_json, data_quality, run_id)
                values (?, ?, 'points', 'points', 'pk-v', ?, ?, 20, 20, 'negbin_mixture', '{}', '{"from":0,"p":[1]}', '{}',
                    'high', 'r')""", player, game, at(NOW.minus(3, ChronoUnit.DAYS)), at(NOW.minus(3, ChronoUnit.DAYS)));
        return jdbc.queryForObject("select max(id) from nba.predictions", Long.class);
    }

    void pick(String game, String player, String market, String side, double line, double prob, double odds,
              Instant created, long pred) {
        jdbc.update("""
                insert into nba.picks (game_id, player_id, market, side, line, prob, prob_push, model_prob, market_prob,
                    min_odds, book, odds, ev, books, prediction_id, stacker_version, odds_fetched_at, created_at, run_id)
                values (?, ?, ?, ?, ?, ?, 0.02, 0.6, 0.5, ?, 'draftkings', ?, ?, 3, ?, 'stacker-x', ?, ?, 'r')""",
                game, player, market, side, line, prob, 1 / prob, odds, prob * (odds - 1) - (1 - prob), pred,
                at(created), at(created));
    }

    /** The other NBA tests share this database: take out what was put in. */
    @AfterAll
    void unload() {
        jdbc.update("delete from nba.picks where game_id in ('g_pk_past', 'g_pk_next')");
        jdbc.update("delete from nba.player_availability where game_id = 'g_pk_next'");
        jdbc.update("delete from nba.predictions where game_id in ('g_pk_past', 'g_pk_next')");
        jdbc.update("delete from nba.player_games where game_id = 'g_pk_past'");
        jdbc.update("delete from nba.games where game_id in ('g_pk_past', 'g_pk_next')");
        jdbc.update("delete from nba.players where player_id in ('p_7', 'p_8', 'p_9', 'p_10')");
        jdbc.update("delete from nba.models where name = 'points' and version = 'pk-v'");
        jdbc.update("delete from nba.backtest_metrics where run_id = 'mb-stacked'");
        jdbc.update("delete from nba.backtest_runs where run_id = 'mb-stacked'");
        jdbc.update("delete from nba.teams where team_id in ('t_ccc', 't_ddd')");
    }

    @BeforeAll
    void load() {
        jdbc.update("insert into nba.teams values ('t_ccc', 'CCC', 'Charlie'), ('t_ddd', 'DDD', 'Delta')");
        jdbc.update("insert into nba.players (player_id, name, position) values ('p_7', 'Gus Won', 'G'),"
                + " ('p_8', 'Hal Lost', 'F'), ('p_9', 'Ike Push', 'C'), ('p_10', 'Jo Out', 'G')");
        jdbc.update("""
                insert into nba.models (name, version, family, params_json, code_hash, trained_at, status)
                values ('points', 'pk-v', 'gbm', '{}', 'h', ?, 'production')""", at(NOW));
        Instant past = NOW.minus(2, ChronoUnit.DAYS), next = NOW.plus(5, ChronoUnit.HOURS);
        String game = """
                insert into nba.games (game_id, season, season_type, home_team_id, away_team_id, tipoff_at, status,
                    source, fetched_at) values (?, 2026, 'regular', 't_ccc', 't_ddd', ?, ?, 'test', ?)""";
        jdbc.update(game, "g_pk_past", at(past), "final", at(NOW));
        jdbc.update(game, "g_pk_next", at(next), "scheduled", at(NOW));
        String line = """
                insert into nba.player_games (game_id, player_id, team_id, opponent_id, home, starter, did_not_play,
                    minutes, points, rebounds, assists, available_at, source, fetched_at)
                values ('g_pk_past', ?, 't_ccc', 't_ddd', true, true, ?, ?, ?, ?, ?, ?, 'test', ?)""";
        Instant done = past.plus(3, ChronoUnit.HOURS);
        jdbc.update(line, "p_7", false, 30.0, 24, 6, 2, at(done), at(NOW));
        jdbc.update(line, "p_8", false, 30.0, 10, 7, 2, at(done), at(NOW));
        jdbc.update(line, "p_9", false, 30.0, 10, 4, 3, at(done), at(NOW));
        jdbc.update(line, "p_10", true, null, null, null, null, at(done), at(NOW));
        long pp = prediction("p_7", "g_pk_past"), pn = prediction("p_7", "g_pk_next");
        Instant before = past.minus(2, ChronoUnit.HOURS);
        // Superseded by a newer pick for the same prop, and a pick written after tip-off: neither counts.
        pick("g_pk_past", "p_7", "points", "under", 20.5, 0.55, 1.9, before.minus(5, ChronoUnit.HOURS), pp);
        pick("g_pk_past", "p_7", "points", "over", 20.5, 0.6, 1.9, before, pp);
        pick("g_pk_past", "p_7", "points", "under", 30.5, 0.9, 1.5, past.plus(10, ChronoUnit.MINUTES), pp);
        pick("g_pk_past", "p_8", "rebounds", "under", 5.5, 0.62, 1.95, before, pp);
        pick("g_pk_past", "p_9", "assists", "over", 3.0, 0.52, 2.1, before, pp);
        pick("g_pk_past", "p_10", "points", "over", 9.5, 0.66, 1.8, before, pp);
        pick("g_pk_next", "p_7", "points", "over", 21.5, 0.57, 1.95, NOW.minus(1, ChronoUnit.HOURS), pn);
        pick("g_pk_next", "p_8", "assists", "under", 2.5, 0.64, 1.8, NOW.minus(1, ChronoUnit.HOURS), pn);
        // Reported out after his pick was saved: off the list. Reported questionable before: stays.
        pick("g_pk_next", "p_9", "rebounds", "over", 4.5, 0.7, 1.9, NOW.minus(2, ChronoUnit.HOURS), pn);
        pick("g_pk_next", "p_10", "points", "over", 9.5, 0.5, 2.1, NOW.minus(1, ChronoUnit.HOURS), pn);
        String report = """
                insert into nba.player_availability (player_id, game_id, status, play_probability, note, source, reported_at)
                values (?, 'g_pk_next', ?, ?, '', 'espn', ?)""";
        jdbc.update(report, "p_9", "questionable", null, at(NOW.minus(3, ChronoUnit.HOURS)));
        jdbc.update(report, "p_9", "out", null, at(NOW.minus(30, ChronoUnit.MINUTES)));
        jdbc.update(report, "p_10", "questionable", null, at(NOW.minus(3, ChronoUnit.HOURS)));
        jdbc.update("""
                insert into nba.backtest_runs (run_id, model_name, model_version, from_date, to_date, window_days,
                    started_at, finished_at, status, config_json)
                values ('mb-stacked', 'market-stacked', 'x', '2023-10-01', '2026-12-02', 30, ?, ?, 'ok', '{}')""",
                at(NOW), at(NOW));
        jdbc.update("insert into nba.backtest_metrics values ('mb-stacked', 'all', 'ev>0.05', 'roi', 0.053, 0.005, 0.104, 1575),"
                + " ('mb-stacked', 'all', 'lines', 'brier_diff', -0.0004, -0.0006, -0.0002, 147729)");
    }

    @Test
    void upcomingPicksComeHighestChanceFirstWithTheirMinimumOdds() throws Exception {
        mvc.perform(as(get("/api/nba/picks").param("hours", "24")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.picks", hasSize(3)))
                .andExpect(jsonPath("$.picks[0].playerName").value("Hal Lost"))
                .andExpect(jsonPath("$.picks[0].prob").value(closeTo(0.64, 1e-9)))
                .andExpect(jsonPath("$.picks[0].minOdds").value(closeTo(1 / 0.64, 1e-9)))
                .andExpect(jsonPath("$.picks[0].matchup").value("DDD @ CCC"))
                .andExpect(jsonPath("$.picks[0].result").value(nullValue()))
                .andExpect(jsonPath("$.picks[1].side").value("over"))
                .andExpect(jsonPath("$.picks[2].playerName").value("Jo Out"))
                .andExpect(jsonPath("$.note").exists());
    }

    @Test
    void picksOfRecordAreGradedAgainstTheBoxScore() throws Exception {
        mvc.perform(as(get("/api/nba/picks/record").param("days", "30")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.byEv[0].name").value("all"))
                .andExpect(jsonPath("$.byEv[0].n").value(4))
                .andExpect(jsonPath("$.byEv[0].won").value(1))
                .andExpect(jsonPath("$.byEv[0].lost").value(1))
                .andExpect(jsonPath("$.byEv[0].push").value(1))
                .andExpect(jsonPath("$.byEv[0].voided").value(1))
                .andExpect(jsonPath("$.byEv[0].hitRate").value(closeTo(0.5, 1e-9)))
                .andExpect(jsonPath("$.byEv[0].roi").value(closeTo((0.9 - 1) / 3, 1e-4)))
                .andExpect(jsonPath("$.byEv[1].name").value("top5"))
                .andExpect(jsonPath("$.byEv[1].n").value(4))
                .andExpect(jsonPath("$.byMarket[2].name").value("assists"))
                .andExpect(jsonPath("$.byMarket[2].push").value(1))
                .andExpect(jsonPath("$.backtest.roi").value(closeTo(0.053, 1e-9)))
                .andExpect(jsonPath("$.backtest.bets").value(1575))
                .andExpect(jsonPath("$.backtest.brierDiffHigh").value(closeTo(-0.0002, 1e-9)));
    }

    @Test
    void badRangesAreRefusedAndOnlySignedInUsersCanRead() throws Exception {
        mvc.perform(get("/api/nba/picks")).andExpect(status().isUnauthorized());
        mvc.perform(as(get("/api/nba/picks").param("hours", "0"))).andExpect(status().isBadRequest());
        mvc.perform(as(get("/api/nba/picks/record").param("days", "0"))).andExpect(status().isBadRequest());
    }
}
