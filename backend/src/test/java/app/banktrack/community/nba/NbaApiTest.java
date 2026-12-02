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
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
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
class NbaApiTest {
    @Autowired MockMvc mvc;
    @Autowired JdbcTemplate jdbc;

    static boolean loaded;
    static final Instant NOW = Instant.now().truncatedTo(ChronoUnit.SECONDS);
    static final String V = "gbm-f1-abcd1234";
    static final String PMF = "{\"from\":20,\"p\":[0.1,0.2,0.4,0.2,0.1]}";

    static OffsetDateTime at(Instant t) {
        return t.atOffset(ZoneOffset.UTC);
    }

    MockHttpServletRequestBuilder as(MockHttpServletRequestBuilder req) {
        return req.header("X-Dev-User", "ana");
    }

    @BeforeEach
    void load() {
        if (loaded) return;
        loaded = true;
        jdbc.update("insert into nba.teams values ('t_aaa', 'AAA', 'Alpha'), ('t_bbb', 'BBB', 'Bravo')");
        jdbc.update("insert into nba.players (player_id, name, position) values ('p_1', 'Ann Star', 'G'),"
                + " ('p_2', 'Bo Bench', 'F'), ('p_3', 'Cy Hurt', 'C')");
        Instant past = NOW.minus(2, ChronoUnit.DAYS), next = NOW.plus(5, ChronoUnit.HOURS);
        String game = """
                insert into nba.games (game_id, season, season_type, home_team_id, away_team_id, tipoff_at, status,
                    home_score, away_score, final_at, source, fetched_at) values (?, 2026, 'regular', ?, ?, ?, ?, ?, ?, ?, 'test', ?)""";
        jdbc.update(game, "g_past", "t_aaa", "t_bbb", at(past), "final", 101, 99, at(past.plus(3, ChronoUnit.HOURS)), at(NOW));
        jdbc.update(game, "g_next", "t_bbb", "t_aaa", at(next), "scheduled", null, null, null, at(NOW));
        jdbc.update(game, "g_far", "t_aaa", "t_bbb", at(NOW.plus(5, ChronoUnit.DAYS)), "scheduled", null, null, null, at(NOW));
        String line = """
                insert into nba.player_games (game_id, player_id, team_id, opponent_id, home, starter, did_not_play,
                    minutes, points, rebounds, assists, available_at, source, fetched_at)
                values ('g_past', ?, 't_aaa', 't_bbb', true, ?, false, ?, ?, 5, 3, ?, 'test', ?)""";
        jdbc.update(line, "p_1", true, 34.0, 24, at(past.plus(3, ChronoUnit.HOURS)), at(NOW));
        jdbc.update(line, "p_2", false, 12.0, 4, at(past.plus(3, ChronoUnit.HOURS)), at(NOW));
        jdbc.update(line, "p_3", true, 30.0, 15, at(past.plus(3, ChronoUnit.HOURS)), at(NOW));
        jdbc.update("""
                insert into nba.player_availability (player_id, game_id, status, note, source, reported_at)
                values ('p_3', 'g_next', 'questionable', 'ankle', 'manual', ?), ('p_3', 'g_next', 'out', 'ankle', 'manual', ?)""",
                at(NOW.minus(3, ChronoUnit.HOURS)), at(NOW.minus(1, ChronoUnit.HOURS)));
        for (String m : NbaService.MARKETS) {
            jdbc.update("""
                    insert into nba.models (name, version, family, params_json, code_hash, trained_to, trained_at, status)
                    values (?, ?, 'gbm', '{}', 'h', ?, ?, 'production')""", m, V, at(past), at(NOW));
            jdbc.update("insert into nba.models (name, version, family, params_json, code_hash, trained_at, status)"
                    + " values (?, 'old', 'baseline', '{}', 'h', ?, 'retired')", m, at(NOW));
        }
        String pred = """
                insert into nba.predictions (player_id, game_id, market, model_name, model_version, predicted_at, as_of,
                    mean, median, p10, p90, distribution, dist_params_json, pmf_json, features_json, data_quality,
                    play_probability, run_id) values (?, 'g_next', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{"points_l5":22.4}',
                    'high', 1, 'r')""";
        for (String pid : new String[] {"p_1", "p_2"}) {
            double scale = pid.equals("p_1") ? 1 : 0.4;
            jdbc.update(pred, pid, "minutes", "minutes", V, at(NOW.minus(2, ChronoUnit.HOURS)), at(past), 32 * scale, 32 * scale,
                    26 * scale, 37 * scale, "quantile_grid", "{\"q\":[20,25,30,35]}", null);
            for (String m : new String[] {"points", "rebounds", "assists"}) {
                // An older prediction that a newer one replaces.
                jdbc.update(pred, pid, m, m, "old", at(NOW.minus(20, ChronoUnit.HOURS)), at(past), 1, 1, 0, 2,
                        "negbin_mixture", "{}", "{\"from\":0,\"p\":[0.5,0.5]}");
                jdbc.update(pred, pid, m, m, V, at(NOW.minus(2, ChronoUnit.HOURS)), at(past), 22 * scale, 22 * scale,
                        20 * scale, 24 * scale, "negbin_mixture", "{}", PMF);
            }
        }
        jdbc.update("""
                insert into nba.backtest_runs (run_id, model_name, model_version, from_date, to_date, window_days,
                    started_at, finished_at, status, config_json) values ('bt-gbm', 'gbm', ?, '2023-10-01', '2026-12-01', 30, ?, ?, 'ok', '{}')""",
                V, at(NOW), at(NOW));
        String metric = "insert into nba.backtest_metrics values ('bt-gbm', 'points', ?, ?, ?, ?, ?, 1000)";
        jdbc.update(metric, "all", "crps", 3.202, null, null);
        jdbc.update(metric, "all", "gap_above_60", 0.034, null, null);
        jdbc.update(metric, "vs_baseline", "crps_diff", -0.067, -0.075, -0.059);
        jdbc.update(metric, "season=2026", "crps", 3.19, null, null);
        jdbc.update(metric, "p_over_bin=6", "predicted", 0.64, null, null);
        jdbc.update(metric, "p_over_bin=6", "observed", 0.61, null, null);
        jdbc.update(metric, "p_over_bin=4", "predicted", 0.45, null, null);
        jdbc.update(metric, "p_over_bin=4", "observed", 0.45, null, null);
    }

    @Test
    void onlySignedInUsersCanRead() throws Exception {
        mvc.perform(get("/api/nba/games")).andExpect(status().isUnauthorized());
    }

    @Test
    void upcomingGamesSayHowManyPlayersArePredicted() throws Exception {
        mvc.perform(as(get("/api/nba/games"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.games", hasSize(1)))
                .andExpect(jsonPath("$.games[0].game.gameId").value("g_next"))
                .andExpect(jsonPath("$.games[0].game.home.abbreviation").value("BBB"))
                .andExpect(jsonPath("$.games[0].playersPredicted").value(2))
                .andExpect(jsonPath("$.dataUpdatedAt").exists());
        mvc.perform(as(get("/api/nba/games?hours=168"))).andExpect(jsonPath("$.games", hasSize(2)));
        mvc.perform(as(get("/api/nba/games?hours=0"))).andExpect(status().isBadRequest());
    }

    @Test
    void aGameListsEachTeamsPlayersWithTheirLatestPredictionAndWhoIsOut() throws Exception {
        mvc.perform(as(get("/api/nba/games/g_next"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.teams[0].team.teamId").value("t_aaa"))
                .andExpect(jsonPath("$.teams[0].players", hasSize(3)))
                // Most minutes first; the player reported out comes last, without numbers.
                .andExpect(jsonPath("$.teams[0].players[0].name").value("Ann Star"))
                .andExpect(jsonPath("$.teams[0].players[0].markets.points.mean").value(22.0))
                .andExpect(jsonPath("$.teams[0].players[1].name").value("Bo Bench"))
                .andExpect(jsonPath("$.teams[0].players[2].availability.status").value("out"))
                .andExpect(jsonPath("$.teams[0].players[2].playProbability").value(0.0))
                .andExpect(jsonPath("$.teams[1].players", hasSize(0)))
                .andExpect(jsonPath("$.note").exists());
        mvc.perform(as(get("/api/nba/games/g_nope"))).andExpect(status().isNotFound());
    }

    @Test
    void aPlayerHasWholeDistributionsTheModelAndHisRecentGames() throws Exception {
        mvc.perform(as(get("/api/nba/games/g_next/players/p_1"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.teamId").value("t_aaa"))
                .andExpect(jsonPath("$.markets.points.pmf.from").value(20))
                .andExpect(jsonPath("$.markets.points.pmf.p", hasSize(5)))
                .andExpect(jsonPath("$.markets.points.model.version").value(V))
                .andExpect(jsonPath("$.markets.points.model.family").value("gbm"))
                .andExpect(jsonPath("$.markets.points.features.points_l5").value(22.4))
                .andExpect(jsonPath("$.markets.minutes.minutesQuantiles", hasSize(4)))
                .andExpect(jsonPath("$.recent", hasSize(1)))
                .andExpect(jsonPath("$.recent[0].opponent").value("BBB"))
                .andExpect(jsonPath("$.recent[0].points").value(24));
        mvc.perform(as(get("/api/nba/games/g_next/players/p_nope"))).andExpect(status().isNotFound());
    }

    @Test
    void aTypedLineGivesOverUnderPushWithTheBacktestBesideIt() throws Exception {
        String url = "/api/nba/games/g_next/players/p_1/line";
        mvc.perform(as(get(url + "?market=points&line=21.5"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.over", closeTo(0.7, 1e-9)))
                .andExpect(jsonPath("$.under", closeTo(0.3, 1e-9)))
                .andExpect(jsonPath("$.push").value(0.0))
                .andExpect(jsonPath("$.modelVersion").value(V))
                .andExpect(jsonPath("$.caution").value("over_above_60"))
                .andExpect(jsonPath("$.backtest", nullValue()));
        mvc.perform(as(get(url + "?market=points&line=22"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.push", closeTo(0.4, 1e-9)))
                .andExpect(jsonPath("$.backtest", nullValue()));
        mvc.perform(as(get(url + "?market=points&line=22.5")))
                .andExpect(jsonPath("$.over", closeTo(0.3, 1e-9)))
                .andExpect(jsonPath("$.caution", nullValue()));
        mvc.perform(as(get(url + "?market=minutes&line=28.5")))
                .andExpect(jsonPath("$.over", closeTo(0.5, 1e-9)))
                .andExpect(jsonPath("$.caution", nullValue()));
        // Typed odds: implied chance, margin, edge and EV per unit, if he plays.
        mvc.perform(as(get(url + "?market=points&line=21.5&overOdds=1.90&underOdds=1.90")))
                .andExpect(jsonPath("$.pricing.margin", closeTo(0.0526, 1e-4)))
                .andExpect(jsonPath("$.pricing.over.fair", closeTo(0.5, 1e-9)))
                .andExpect(jsonPath("$.pricing.over.edge", closeTo(0.2, 1e-9)))
                .andExpect(jsonPath("$.pricing.over.ev", closeTo(0.33, 1e-9)))
                .andExpect(jsonPath("$.pricing.under.ev", closeTo(-0.43, 1e-9)))
                .andExpect(jsonPath("$.pricing.over.evBacktest", nullValue()));
        mvc.perform(as(get(url + "?market=points&line=21.5&overOdds=2.10")))
                .andExpect(jsonPath("$.pricing.over.fair", nullValue()))
                .andExpect(jsonPath("$.pricing.under", nullValue()))
                .andExpect(jsonPath("$.pricing.margin", nullValue()));
        mvc.perform(as(get(url + "?market=points&line=21.5")))
                .andExpect(jsonPath("$.pricing", nullValue()));
        mvc.perform(as(get(url + "?market=points&line=21.5&overOdds=0.9"))).andExpect(status().isBadRequest());
        mvc.perform(as(get(url + "?market=steals&line=1.5"))).andExpect(status().isBadRequest());
        mvc.perform(as(get(url + "?market=points&line=-1"))).andExpect(status().isBadRequest());
        mvc.perform(as(get("/api/nba/games/g_next/players/p_3/line?market=points&line=10.5"))).andExpect(status().isNotFound());
    }

    @Test
    void aLineNearTheBacktestBinsShowsHowOftenOverCameTrue() throws Exception {
        // Bo Bench: points pmf the same shape; 0.6..0.7 falls in bin 6 of the stored calibration.
        jdbc.update("""
                insert into nba.predictions (player_id, game_id, market, model_name, model_version, predicted_at, as_of,
                    mean, median, distribution, dist_params_json, pmf_json, features_json, data_quality, run_id)
                values ('p_2', 'g_next', 'points', 'points', ?, ?, ?, 9, 9, 'negbin_mixture', '{}',
                    '{"from":8,"p":[0.35,0.3,0.35]}', '{}', 'high', 'r2')""", V, at(NOW), at(NOW));
        mvc.perform(as(get("/api/nba/games/g_next/players/p_2/line?market=points&line=8.5")))
                .andExpect(jsonPath("$.over", closeTo(0.65, 1e-9)))
                .andExpect(jsonPath("$.backtest.predictedOver").value(0.64))
                .andExpect(jsonPath("$.backtest.observedOver").value(0.61));
        // EV with how often Over really came true at this probability (61%), beside the model's own (65%).
        mvc.perform(as(get("/api/nba/games/g_next/players/p_2/line?market=points&line=8.5&overOdds=1.80")))
                .andExpect(jsonPath("$.pricing.over.ev", closeTo(0.65 * 0.8 - 0.35, 1e-4)))
                .andExpect(jsonPath("$.pricing.over.evBacktest", closeTo(0.61 * 0.8 - 0.39, 1e-4)));
    }

    @Test
    void theModelsPageShowsTheProductionModelAndItsBacktest() throws Exception {
        mvc.perform(as(get("/api/nba/models"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.markets", hasSize(4)))
                .andExpect(jsonPath("$.markets[1].market").value("points"))
                .andExpect(jsonPath("$.markets[1].model.version").value(V))
                .andExpect(jsonPath("$.markets[1].backtest.metrics.crps").value(3.202))
                .andExpect(jsonPath("$.markets[1].backtest.vsBaseline.crps_diff.low").value(-0.075))
                .andExpect(jsonPath("$.markets[1].backtest.bySlice['season=2026'].crps").value(3.19))
                .andExpect(jsonPath("$.markets[1].backtest.calibration", hasSize(2)))
                .andExpect(jsonPath("$.markets[1].backtest.calibration[1].observedOver").value(0.61))
                .andExpect(jsonPath("$.markets[1].backtest.rows").value(1000))
                .andExpect(jsonPath("$.note").exists());
    }
}
