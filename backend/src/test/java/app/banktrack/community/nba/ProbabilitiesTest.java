package app.banktrack.community.nba;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class ProbabilitiesTest {
    // P(X = 20..24) = 0.1, 0.2, 0.4, 0.2, 0.1
    static final double[] P = {0.1, 0.2, 0.4, 0.2, 0.1};

    @Test
    void aHalfLineNeverPushes() {
        var s = Probabilities.counts(20, P, 21.5);
        assertEquals(0.7, s.over(), 1e-9);
        assertEquals(0.3, s.under(), 1e-9);
        assertEquals(0, s.push(), 1e-9);
    }

    @Test
    void anIntegerLinePushesOnExactlyThatCount() {
        var s = Probabilities.counts(20, P, 22);
        assertEquals(0.3, s.over(), 1e-9);
        assertEquals(0.4, s.push(), 1e-9);
        assertEquals(0.3, s.under(), 1e-9);
    }

    @Test
    void trimmedTailsAreRescaled() {
        var s = Probabilities.counts(0, new double[] {0.25, 0.25}, 0.5);
        assertEquals(0.5, s.over(), 1e-9);
        assertEquals(0.5, Probabilities.counts(0, new double[] {0.5, 0.5}, 0.5).over(), 1e-9);
        // A line beyond the stored range is all Under or all Over.
        assertEquals(1, Probabilities.counts(20, P, 99.5).under(), 1e-9);
        assertEquals(1, Probabilities.counts(20, P, 3.5).over(), 1e-9);
    }

    @Test
    void minutesAreTheShareOfTheGridAboveTheLine() {
        var s = Probabilities.minutes(new double[] {20, 25, 30, 35}, 28.5);
        assertEquals(0.5, s.over(), 1e-9);
        assertEquals(0, s.push(), 1e-9);
    }
}
