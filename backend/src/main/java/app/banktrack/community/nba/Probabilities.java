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
}
