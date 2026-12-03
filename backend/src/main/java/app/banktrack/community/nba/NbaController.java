package app.banktrack.community.nba;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * NBA Intelligence, read-only: upcoming games, each player's distributions, Over/Under/Push for a line the user
 * types, and how the models did in the walk-forward backtest. Signed-in users only, like the rest of /api.
 * No bets are placed or logged here.
 */
@RestController
@RequestMapping("/api/nba")
public class NbaController {
    private final NbaService nba;
    private final PicksService picks;

    public NbaController(NbaService nba, PicksService picks) {
        this.nba = nba;
        this.picks = picks;
    }

    @GetMapping("/games")
    public NbaService.Games games(@RequestParam(defaultValue = "48") int hours) {
        return nba.games(hours);
    }

    @GetMapping("/games/{gameId}")
    public NbaService.GameDetail game(@PathVariable String gameId) {
        return nba.gameDetail(gameId);
    }

    @GetMapping("/games/{gameId}/players/{playerId}")
    public NbaService.PlayerDetail player(@PathVariable String gameId, @PathVariable String playerId) {
        return nba.playerDetail(gameId, playerId);
    }

    @GetMapping("/games/{gameId}/players/{playerId}/line")
    public NbaService.LineResult line(@PathVariable String gameId, @PathVariable String playerId,
                                      @RequestParam String market, @RequestParam double line,
                                      @RequestParam(required = false) Double overOdds,
                                      @RequestParam(required = false) Double underOdds) {
        return nba.line(gameId, playerId, market, line, overOdds, underOdds);
    }

    @GetMapping("/picks")
    public PicksService.Picks picks(@RequestParam(defaultValue = "36") int hours) {
        return picks.upcoming(hours);
    }

    @GetMapping("/picks/record")
    public PicksService.Record record(@RequestParam(defaultValue = "90") int days) {
        return picks.record(days);
    }

    @GetMapping("/models")
    public NbaService.Models models() {
        return nba.models();
    }
}
