package app.banktrack.community.nba;

/**
 * Over/Under/Push for a line a user types, from a stored distribution. The same rules as the engine
 * (nba/nba_engine/dists.py): Over is X > line, Under is X < line, Push is X = line, which only an integer line
 * can give. Minutes are continuous, so they never push.
 */
public final class Probabilities {
    private Probabilities() {}

    public record Split(double over, double under, double push) {}

    /**
     * A count stat: p[i] = P(X = from + i). The engine drops tails below 1e-4 on each side, so the stored
     * probabilities are rescaled to add up to 1.
     */
    public static Split counts(int from, double[] p, double line) {
        double total = 0, over = 0, push = 0;
        for (int i = 0; i < p.length; i++) {
            int k = from + i;
            total += p[i];
            if (k > line) over += p[i];
            else if (k == line) push += p[i];
        }
        if (total <= 0) throw new IllegalArgumentException("empty distribution");
        over /= total;
        push /= total;
        return new Split(over, Math.max(0, 1 - over - push), push);
    }

    /** Minutes: a grid of quantiles at equally spaced levels; P(Over) is the share of the grid above the line. */
    public static Split minutes(double[] quantiles, double line) {
        if (quantiles.length == 0) throw new IllegalArgumentException("empty grid");
        int above = 0;
        for (double q : quantiles) if (q > line) above++;
        double over = (double) above / quantiles.length;
        return new Split(over, 1 - over, 0);
    }

    /**
     * What decimal odds say against the model, for one side. EV is per 1 unit staked and "if he plays": books
     * void a prop when the player doesn't play, which returns the stake. A push returns the stake too.
     *
     * @param win the model's chance this side wins
     * @param lose the model's chance this side loses (the other side, not a push)
     * @param odds decimal odds for this side
     * @param fair this side's chance with the bookmaker's margin taken out (both sides' odds known), else null
     */
    public record Side(double odds, double implied, Double fair, double edge, double ev) {}

    public static Side side(double win, double lose, double odds, Double fair) {
        if (!(odds > 1)) throw new IllegalArgumentException("odds must be above 1");
        double implied = 1 / odds;
        double edge = win - (fair != null ? fair : implied);
        return new Side(odds, implied, fair, edge, win * (odds - 1) - lose);
    }

    /** The bookmaker's margin from both sides' decimal odds: 1/over + 1/under - 1. */
    public static double margin(double overOdds, double underOdds) {
        return 1 / overOdds + 1 / underOdds - 1;
    }
}
