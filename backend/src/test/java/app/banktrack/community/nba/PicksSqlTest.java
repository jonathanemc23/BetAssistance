package app.banktrack.community.nba;

import static org.junit.jupiter.api.Assertions.assertFalse;

import org.junit.jupiter.api.Test;

/** The tests run on H2, which reads "x.rn = 1and" as "x.rn = 1 and"; PostgreSQL refuses it. */
class PicksSqlTest {

    @Test
    void the_joined_query_keeps_a_space_between_a_number_and_the_next_word() {
        assertFalse(PicksService.UPCOMING.matches("(?s).*\\d[A-Za-z_].*"), PicksService.UPCOMING);
    }
}
