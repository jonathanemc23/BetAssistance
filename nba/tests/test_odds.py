"""Bookmakers' prop odds from PropLine: parsing and matching (EV Engine, stage 2)."""
from nba_engine import odds as O


def outcome(player, side, point, price, pid=None):
    return {"name": side, "description": player, "point": point, "price": price, "player_id": pid}


def market(key, outcomes, line_type="main", period=None):
    return {"key": key, "line_type": line_type, "period": period, "outcomes": outcomes}


BODY = {
    "bookmakers": [
        {"key": "draftkings", "markets": [
            market("player_points", [outcome("Luka Dončić", "Over", 31.5, -115, "nba:1629029"),
                                     outcome("Luka Dončić", "Under", 31.5, -105, "nba:1629029")]),
            # An alternate line and a first-quarter line are not the main line.
            market("player_points", [outcome("Luka Dončić", "Over", 35.5, 160)], line_type="alternate"),
            market("player_points", [outcome("Luka Dončić", "Over", 8.5, -120)], period="q1"),
            market("player_threes", [outcome("Luka Dončić", "Over", 3.5, 110)]),
        ]},
        {"key": "prizepicks", "markets": [
            market("player_points", [outcome("Luka Dončić", "Over", 31.5, 100)]),
        ]},
        {"key": "fanduel", "markets": [
            market("player_rebounds", [outcome("Jaren Jackson Jr.", "Over", 6.5, 120)]),
        ]},
    ]
}


def test_american_odds_become_decimal():
    assert O.decimal(150) == 2.5
    assert O.decimal(-110) == round(1 + 100 / 110, 4)
    assert O.decimal(100) == 2.0
    assert O.decimal(None) is None


def test_names_and_teams_match_across_spellings():
    assert O.name_key("Luka Dončić") == O.name_key("Luka Doncic")
    assert O.name_key("Jaren Jackson Jr.") == O.name_key("Jaren Jackson")
    assert O.name_key("De'Aaron Fox") == O.name_key("DeAaron Fox")
    assert O.name_key("Nikola Jokic (DEN)") == O.name_key("Nikola Jokić")
    assert O.nickname("LA Clippers") == O.nickname("Los Angeles Clippers") == "clippers"


def test_only_main_full_game_lines_from_sportsbooks():
    q = {(x.bookmaker, x.market, x.line): x for x in O.parse_event_odds(BODY)}
    assert set(q) == {("draftkings", "points", 31.5), ("fanduel", "rebounds", 6.5)}
    dk = q[("draftkings", "points", 31.5)]
    assert dk.over_price == O.decimal(-115) and dk.under_price == O.decimal(-105)
    assert dk.source_player_id == "nba:1629029"
    # One side only: the other stays empty.
    assert q[("fanduel", "rebounds", 6.5)].under_price is None


def test_a_short_first_name_matches_only_when_one_player_fits():
    names = {"cameron johnson": ["p1"], "jalen johnson": ["p2"], "jalen williams": ["p3"], "jaylin williams": ["p4"]}
    assert O.match_player(names, "Cam Johnson (DEN)") == "p1"
    assert O.match_player(names, "C. Johnson") == "p1"
    assert O.match_player(names, "J. Williams") is None  # two players fit
    assert O.match_player(names, "Somebody Else") is None
