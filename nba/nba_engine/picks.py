"""The day's candidate lines (EV Engine, stage 4).

For every player prop of the next games with bookmakers' odds stored, the
model that also reads the market (market.fit_stacker, the production
'stacker' in nba.models) gives the chance of each side at each book's line.
The pick for the prop is the likelier side of the line most books quote
(the line to beat, whatever the book), with the best price found for it; it
is stored with its chance, the lowest odds worth taking (1 / chance), and what
the model alone and the books said, in nba.picks (insert-only: the latest
row before tip-off is the pick of record, graded later against the box
score).

Inputs, all known before tip-off: the latest production prediction for the
player, game and market (nba.predictions), and the latest line of each book
(nba.odds_snapshots), with lines far from every other book's left out as
data errors (market.clean).

Not a recommendation to bet and not a stake: the screens show each pick
with the backtest's evidence and its own running record.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from . import market as M
from .odds import NOT_SPORTSBOOKS
from .owls import BOOKS

log = logging.getLogger("nba.picks")

HOURS = 36
# A prop needs its main line quoted by this many sportsbooks to be picked: with fewer the market's
# chance is noisier and the graded record was worse (fewer than 6: return -5.5%, t -2.0; 6 or
# more: +3.2%, t +1.2, Dec 2-14 2026).
MIN_BOOKS = 6


def stacker(conn) -> tuple[str, dict] | None:
    row = conn.execute("select version, params_json from nba.models where name = 'stacker' and status = 'production' "
                       "order by trained_at desc limit 1").fetchone()
    return (row[0], json.loads(row[1])) if row else None


def _pmf(js: str) -> np.ndarray:
    d = json.loads(js)
    p = np.zeros(d["from"] + len(d["p"]))
    p[d["from"]:] = d["p"]
    return p / p.sum()


def candidates(conn, now: datetime, hours: int = HOURS) -> pd.DataFrame:
    """One row per line offered for the next games, with the prediction it is read against."""
    rows = conn.execute(
        """with lines as (
             select distinct on (o.game_id, o.player_id, o.market, o.bookmaker)
                    o.game_id, o.player_id, o.market, o.bookmaker, o.line, o.over_price, o.under_price, o.fetched_at
             from nba.odds_snapshots o join nba.games g using (game_id)
             where g.tipoff_at > %(now)s and g.tipoff_at <= %(until)s and o.fetched_at <= %(now)s
               and o.player_id is not null and o.over_price is not null and o.under_price is not null
             order by o.game_id, o.player_id, o.market, o.bookmaker, o.fetched_at desc, o.id desc),
           preds as (
             select distinct on (p.game_id, p.player_id, p.market)
                    p.id, p.game_id, p.player_id, p.market, p.mean, p.pmf_json, p.features_json
             from nba.predictions p
             where not p.backtest and p.pmf_json is not null and p.predicted_at <= %(now)s
             order by p.game_id, p.player_id, p.market, p.predicted_at desc, p.id desc),
           reports as (
             select distinct on (a.game_id, a.player_id) a.game_id, a.player_id, a.status, a.play_probability
             from nba.player_availability a
             where a.reported_at <= %(now)s
             order by a.game_id, a.player_id, a.reported_at desc, a.id desc)
           select l.game_id, l.player_id, l.market, l.bookmaker, l.line, l.over_price, l.under_price, l.fetched_at,
                  p.id, p.mean, p.pmf_json, p.features_json
           from lines l join preds p using (game_id, player_id, market)
           left join reports r using (game_id, player_id)
           -- out, or unlikely to play (doubtful): no pick
           where r.status is null or not (r.status = 'out' or coalesce(r.play_probability, 1) < 0.5)""",
        {"now": now, "until": now + timedelta(hours=hours)}).fetchall()
    return pd.DataFrame(rows, columns=["game_id", "player_id", "market", "book", "line", "over_odds", "under_odds",
                                       "fetched_at", "prediction_id", "mean", "pmf_json", "features_json"])


def score(c: pd.DataFrame, st: dict) -> pd.DataFrame:
    """Chances of each side at each line: the model alone, the books, and the model that reads both."""
    pmfs = [_pmf(js) for js in c["pmf_json"]]
    k = max(len(p) for p in pmfs)
    pmf = np.zeros((len(c), k))
    for i, p in enumerate(pmfs):
        pmf[i, :len(p)] = p
    from . import dists
    po, pu, pp = dists.over_under_push(pmf, c["line"].to_numpy(float))
    io, iu = 1 / c["over_odds"].to_numpy(float), 1 / c["under_odds"].to_numpy(float)
    l10 = [json.loads(f).get(f"{m}_l10") for f, m in zip(c["features_json"], c["market"])]
    r = c.assign(p_push=pp, model_over=po / np.maximum(po + pu, 1e-9), market_over=io / (io + iu),
                 l10=pd.to_numeric(pd.Series(l10, index=c.index), errors="coerce").fillna(c["mean"]))
    r["q_over"] = M.apply_stacker(st, r)
    return r


def choose_best_ev(r: pd.DataFrame) -> pd.DataFrame:
    """The first rule, kept for the check: per prop, the side and book with the highest EV.

    It shops across books and lines, so it lands on the line that stands out from the other
    books', where the model that reads the market moves the most: the EV it shows is inflated."""
    live = 1 - r["p_push"]
    ev_o = r["q_over"] * live * (r["over_odds"] - 1) - (1 - r["q_over"]) * live
    ev_u = (1 - r["q_over"]) * live * (r["under_odds"] - 1) - r["q_over"] * live
    over = ev_o >= ev_u
    books = r.groupby(["game_id", "player_id", "market"])["book"].transform("size")
    mkt = r.groupby(["game_id", "player_id", "market"])["market_over"].transform("mean")
    x = pd.DataFrame({
        "game_id": r["game_id"], "player_id": r["player_id"], "market": r["market"],
        "side": np.where(over, "over", "under"), "line": r["line"],
        "prob": np.where(over, r["q_over"], 1 - r["q_over"]), "prob_push": r["p_push"],
        "model_prob": np.where(over, r["model_over"], 1 - r["model_over"]),
        "market_prob": np.where(over, mkt, 1 - mkt),
        "book": r["book"], "odds": np.where(over, r["over_odds"], r["under_odds"]),
        "ev": np.where(over, ev_o, ev_u), "books": books, "prediction_id": r["prediction_id"],
        "odds_fetched_at": r["fetched_at"]})
    x["min_odds"] = 1 / x["prob"]
    x = x.sort_values("ev", ascending=False, kind="stable")
    return x.drop_duplicates(["game_id", "player_id", "market"]).reset_index(drop=True)


def choose(r: pd.DataFrame) -> pd.DataFrame:
    """Per prop, the line most books quote (the line to beat, whatever the book) and its likelier
    side under the stacked chance; the best price for that side at that line, and its EV.

    Ties between lines: the one whose odds are most even."""
    key = ["game_id", "player_id", "market"]
    r = r.assign(even=(r["market_over"] - 0.5).abs())
    by_line = r.groupby(key + ["line"]).agg(k=("book", "size"), even=("even", "mean")).reset_index()
    main = by_line.sort_values(key + ["k", "even", "line"], ascending=[True, True, True, False, True, True],
                               kind="stable").drop_duplicates(key)
    x = r.merge(main[key + ["line", "k"]], on=key + ["line"])
    g = x.groupby(key)
    q, model, mkt = g["q_over"].transform("mean"), g["model_over"].transform("mean"), g["market_over"].transform("mean")
    over = q >= 0.5
    x = x.assign(side=np.where(over, "over", "under"), prob=np.where(over, q, 1 - q),
                 model_prob=np.where(over, model, 1 - model), market_prob=np.where(over, mkt, 1 - mkt),
                 odds=np.where(over, x["over_odds"], x["under_odds"]))
    live = 1 - x["p_push"]
    x["ev"] = x["prob"] * live * (x["odds"] - 1) - (1 - x["prob"]) * live
    x = x.sort_values(key + ["odds", "book"], ascending=[True, True, True, False, True], kind="stable")
    x = x.drop_duplicates(key)
    out = pd.DataFrame({
        "game_id": x["game_id"], "player_id": x["player_id"], "market": x["market"], "side": x["side"],
        "line": x["line"], "prob": x["prob"], "prob_push": x["p_push"], "model_prob": x["model_prob"],
        "market_prob": x["market_prob"], "book": x["book"], "odds": x["odds"], "ev": x["ev"], "books": x["k"],
        "prediction_id": x["prediction_id"], "odds_fetched_at": x["fetched_at"]})
    out["min_odds"] = 1 / out["prob"]
    return out.sort_values("prob", ascending=False, kind="stable").reset_index(drop=True)


def check(r: pd.DataFrame, st: dict, picks: pd.DataFrame) -> str:
    """What the day's lines look like to the model that reads the market: how many books quote
    each prop, how far books' lines are from each other, which features move the chance, and
    the picks with the highest EV. Printed by `picks --dry-run`; no odds are stored or shown
    beyond the model's own numbers."""
    key = ["game_id", "player_id", "market"]
    f = M.stack_features(r)[st["features"]]
    contrib = (f * np.asarray(st["coef"])).abs().mean().sort_values(ascending=False)
    books = r.groupby(key)["book"].size()
    lines = r.groupby(key)["line"].nunique()
    old = choose_best_ev(r)
    out = [f"{len(r)} lines, {len(books)} props, books per prop: "
           + ", ".join(f"{k}: {v}" for k, v in books.value_counts().sort_index().items()),
           f"props with more than one line among books: {int((lines > 1).sum())}",
           f"best-EV rule (old): EV>5% on {(old['ev'] > .05).mean():.0%}, mean EV {old['ev'].mean():+.3f}, "
           f"mean chance {old['prob'].mean():.3f}",
           f"main-line rule (new): EV>5% on {(picks['ev'] > .05).mean():.0%}, mean EV {picks['ev'].mean():+.3f}, "
           f"mean chance {picks['prob'].mean():.3f}",
           "", "Mean |coef x feature| (what moves the chance, in log-odds):"]
    out += [f"  {k}: {v:.3f}" for k, v in contrib.items()]
    out += ["", "Old rule, highest EV: side line (main line) book odds | model market stacked | EV"]
    main = picks.set_index(key)["line"]
    for p in old.head(10).itertuples():
        m = main.get((p.game_id, p.player_id, p.market))
        out.append(f"  {p.market} {p.side} {p.line} ({m}) {p.book} {p.odds:.2f} | "
                   f"{p.model_prob:.2f} {p.market_prob:.2f} {p.prob:.2f} | {p.ev:+.3f}")
    return "\n".join(out)


def stored(conn, now: datetime, hours: int = HOURS, limit: int = 15) -> str:
    """The picks of record already stored for the games still to start, the likeliest first per game."""
    rows = conn.execute(
        """select g.tipoff_at, a.abbreviation || ' @ ' || h.abbreviation, pl.name, x.market, x.side, x.line, x.prob,
                  x.min_odds, x.book, x.odds, x.ev, x.books, x.created_at
           from (select p.*, row_number() over (partition by p.game_id, p.player_id, p.market
                                                order by p.created_at desc, p.id desc) rn
                 from nba.picks p) x
           join nba.games g using (game_id) join nba.players pl using (player_id)
           join nba.teams h on h.team_id = g.home_team_id join nba.teams a on a.team_id = g.away_team_id
           where x.rn = 1 and g.tipoff_at > %s and g.tipoff_at <= %s
           order by g.tipoff_at, x.prob desc""", (now, now + timedelta(hours=hours))).fetchall()
    out, seen = ["Stored picks of record, games still to start (likeliest first):"], {}
    for t, m, name, mk, side, line, prob, mn, book, odds, ev, books, at in rows:
        seen[m] = seen.get(m, 0) + 1
        if seen[m] <= limit:
            out.append(f"  {t:%Y-%m-%d %H:%M}Z {m} | {name} {mk} {side} {line} | chance {prob:.3f} min {mn:.2f} | "
                       f"{book} {odds:.2f} ({books} books) EV {ev:+.3f} | saved {at:%H:%M}Z")
    return "\n".join(out)


def record(conn, days: int = 30) -> str:
    """The picks of record of final games, graded against the box score, per day and in all
    (the same grading as the app's record page)."""
    rows = conn.execute(
        """with x as (select p.*, row_number() over (partition by p.game_id, p.player_id, p.market
                                                     order by p.created_at desc, p.id desc) rn
                      from nba.picks p join nba.games g using (game_id) where p.created_at < g.tipoff_at)
           select (g.tipoff_at at time zone 'America/New_York')::date d, x.prob, x.odds, x.ev, x.side, x.line,
                  x.market, x.books, x.market_prob,
                  case x.market when 'points' then pg.points when 'rebounds' then pg.rebounds else pg.assists end v,
                  pg.did_not_play
           from x join nba.games g using (game_id)
           left join nba.player_games pg on pg.game_id = x.game_id and pg.player_id = x.player_id
           where x.rn = 1 and g.status = 'final' and g.tipoff_at > now() - make_interval(days => %s)
           order by 1""", (days,)).fetchall()
    r = pd.DataFrame(rows, columns=["day", "prob", "odds", "ev", "side", "line", "market", "books", "market_prob",
                                    "v", "dnp"])
    if r.empty:
        return "No graded picks yet."
    void = r["v"].isna() | r["dnp"].fillna(True)
    push = ~void & (r["v"] == r["line"])
    won = ~void & ~push & ((r["v"] > r["line"]) == (r["side"] == "over"))
    lost = ~void & ~push & ~won
    r = r.assign(won=won, lost=lost, profit=np.where(won, r["odds"] - 1, np.where(lost, -1.0, 0.0)))
    def line(name, g):
        dec = g[g.won | g.lost]
        d = len(dec)
        # t: how many standard errors the hit rate is from what was said, and the return from zero.
        gap = dec.won.astype(float) - dec.prob
        t_hit = gap.mean() / (gap.std(ddof=1) / np.sqrt(d)) if d > 1 and gap.std(ddof=1) > 0 else float("nan")
        t_ret = (dec.profit.mean() / (dec.profit.std(ddof=1) / np.sqrt(d))
                 if d > 1 and dec.profit.std(ddof=1) > 0 else float("nan"))
        return (f"  {name}: {d} decided, {int(g.won.sum())} won ({g.won.sum() / max(d, 1):.1%}), "
                f"said {dec.prob.mean():.1%} (t {t_hit:+.1f}), return {g.profit.sum() / max(d, 1):+.1%} (t {t_ret:+.1f})")
    out = ["Graded picks of record:", line("all", r)]
    for lo, hi in ((0, .55), (.55, .6), (.6, .65), (.65, 1.01)):
        out.append(line(f"chance {lo:.0%}-{min(hi, 1):.0%}", r[(r.prob >= lo) & (r.prob < hi)]))
    out.append(line("top 5 per day", r.sort_values("prob", ascending=False).groupby("day").head(5)))
    # Where the chance holds and where it doesn't: by market and side, by how low the line is,
    # by how many books quote it.
    for (m, sd), g in r.groupby(["market", "side"]):
        out.append(line(f"{m} {sd}", g))
    low = r["line"] <= 2.5
    out.append(line("assists/rebounds line 2.5 or lower, under", r[low & (r.side == "under") & (r.market != "points")]))
    out.append(line("assists/rebounds line 2.5 or lower, over", r[low & (r.side == "over") & (r.market != "points")]))
    out.append(line("quoted by fewer than 6 books", r[r["books"] < 6]))
    out.append(line("quoted by 6 or more books", r[r["books"] >= 6]))
    strong = (r.prob >= .58) & (r["books"] >= 6)
    out.append(line("chance 58%+ and 6+ books", r[strong]))
    out.append(line("same, under", r[strong & (r.side == "under")]))
    out.append(line("same, over", r[strong & (r.side == "over")]))
    # Where the model stands over the books (its chance minus theirs for the side taken): the
    # rule under trial (Dec 20: the books moved toward the model where it stood 1+ points over).
    edge = (r["prob"] - r["market_prob"]) * 100
    out.append(line("model 1+ points over the books, 6+ books", r[(edge >= 1) & (r["books"] >= 6)]))
    out.append(line("model 3+ points over the books, 6+ books", r[(edge >= 3) & (r["books"] >= 6)]))
    out.append(line("EV above 5% at the best price, 6+ books (the backtest's rule)", r[(r["ev"] > .05) & (r["books"] >= 6)]))
    out.append(line("model 1+ points over, rebounds", r[(edge >= 1) & (r["books"] >= 6) & (r["market"] == "rebounds")]))
    for day, g in r.groupby("day"):
        out.append(line(str(day), g))
    out += ["", clv(conn, days), "", timing(conn, days)]
    return "\n".join(out)


def clv(conn, days: int = 30) -> str:
    """Closing line value: did the books move toward the model's side after it picked?

    For the first pick of each prop (the model's earliest call) and for the pick of record, the
    books' no-vig chance of the side taken when it was picked, against the same at the last
    lines stored before tip-off (same line, sportsbooks only). Positive = the market moved our way.
    Outcomes are noisy; prices are calmer, so this shows an edge (or its absence) much sooner."""
    rows = conn.execute(
        """with x as (select p.*, g.tipoff_at,
                             row_number() over (partition by p.game_id, p.player_id, p.market
                                                order by p.created_at, p.id) first_rn,
                             row_number() over (partition by p.game_id, p.player_id, p.market
                                                order by p.created_at desc, p.id desc) last_rn
                      from nba.picks p join nba.games g using (game_id)
                      where p.created_at < g.tipoff_at and g.tipoff_at < now()
                        and g.tipoff_at > now() - make_interval(days => %s)),
                c as (select distinct on (o.game_id, o.player_id, o.market, o.bookmaker, o.line)
                             o.game_id, o.player_id, o.market, o.bookmaker, o.line, o.over_price, o.under_price,
                             o.fetched_at
                      from nba.odds_snapshots o join nba.games g using (game_id)
                      where o.fetched_at <= g.tipoff_at and o.over_price > 1 and o.under_price > 1
                        and g.tipoff_at > now() - make_interval(days => %s)
                      order by o.game_id, o.player_id, o.market, o.bookmaker, o.line, o.fetched_at desc)
           select x.first_rn = 1, x.last_rn = 1, x.side, x.market_prob, x.created_at, c.bookmaker,
                  c.over_price, c.under_price, c.fetched_at
           from x join c on c.game_id = x.game_id and c.player_id = x.player_id and c.market = x.market
                        and c.line = x.line
           where x.first_rn = 1 or x.last_rn = 1""", (days, days)).fetchall()
    c = pd.DataFrame(rows, columns=["first", "last", "side", "then", "at", "book", "o", "u", "fetched"])
    c = c[~c["book"].isin(NOT_SPORTSBOOKS)]
    if c.empty:
        return "Closing line value: no closing lines yet."
    over = (1 / c["o"]) / (1 / c["o"] + 1 / c["u"])
    c["close"] = np.where(c["side"] == "over", over, 1 - over)
    c["moved"] = c["fetched"] > c["at"]
    out = ["Closing line value (the books' chance of our side at the close minus when picked, in points):"]
    for name, sel in (("first pick of each prop", c["first"]), ("pick of record", c["last"])):
        g = c[sel].groupby(["at", "then", "side"], as_index=False).agg(close=("close", "mean"), moved=("moved", "max"))
        g = g[g["moved"]]
        v = (g["close"] - g["then"]) * 100
        if len(v) < 2:
            out.append(f"  {name}: too few with a later line")
            continue
        t = v.mean() / (v.std(ddof=1) / np.sqrt(len(v)))
        out.append(f"  {name}: {len(v)} props with a later line, mean {v.mean():+.2f} points (t {t:+.1f}), "
                   f"moved our way {(v > 0).mean():.0%}, against {(v < 0).mean():.0%}")
    return "\n".join(out)


def timing(conn, days: int = 30) -> str:
    """Does the model get ahead of the books close to tip-off? For every stored pick (each run
    writes one per prop), by how long before tip-off it was made and by how far the model's chance
    stood from the books' then:
    - clv: the books' no-vig chance of the side at the close (same line, last lines before
      tip-off, sportsbooks only) minus at the pick; positive = the books moved our way after it;
    - beat: the result (1 won, 0 lost) minus the books' chance at the pick; positive = the side
      won more often than the books said.
    Also the picks where the model's own chance moved 3+ points since the previous pick of the
    same prop and line (news reached the model: a report, a lineup), split by whether the books
    had moved as much by then. One row per prop and bucket (the latest), so a prop counts once."""
    rows = conn.execute(
        """with x as (select p.id, p.game_id, p.player_id, p.market, p.side, p.line, p.prob, p.model_prob,
                             p.market_prob, p.created_at, g.tipoff_at,
                             lag(p.model_prob) over w prev_model, lag(p.market_prob) over w prev_market,
                             lag(p.side) over w prev_side, lag(p.line) over w prev_line
                      from nba.picks p join nba.games g using (game_id)
                      where p.created_at < g.tipoff_at and g.status = 'final'
                        and g.tipoff_at > now() - make_interval(days => %s)
                      window w as (partition by p.game_id, p.player_id, p.market order by p.created_at, p.id)),
                c as (select distinct on (o.game_id, o.player_id, o.market, o.bookmaker, o.line)
                             o.game_id, o.player_id, o.market, o.bookmaker, o.line, o.over_price, o.under_price,
                             o.fetched_at
                      from nba.odds_snapshots o join nba.games g using (game_id)
                      where o.fetched_at <= g.tipoff_at and o.over_price > 1 and o.under_price > 1
                        and g.tipoff_at > now() - make_interval(days => %s)
                      order by o.game_id, o.player_id, o.market, o.bookmaker, o.line, o.fetched_at desc)
           select x.id, x.game_id, x.player_id, x.market, x.side, x.line, x.prob, x.model_prob, x.market_prob,
                  extract(epoch from x.tipoff_at - x.created_at) / 3600, x.created_at,
                  x.prev_model, x.prev_market, x.prev_side, x.prev_line,
                  case x.market when 'points' then pg.points when 'rebounds' then pg.rebounds else pg.assists end,
                  pg.did_not_play, c.bookmaker, c.over_price, c.under_price, c.fetched_at
           from x left join nba.player_games pg on pg.game_id = x.game_id and pg.player_id = x.player_id
           left join c on c.game_id = x.game_id and c.player_id = x.player_id and c.market = x.market
                      and c.line = x.line""", (days, days)).fetchall()
    cols = ["id", "game_id", "player_id", "market", "side", "line", "prob", "model_prob", "market_prob", "hours",
            "at", "prev_model", "prev_market", "prev_side", "prev_line", "v", "dnp", "book", "o", "u", "fetched"]
    c = pd.DataFrame(rows, columns=cols)
    if c.empty:
        return "Timing: no picks of final games yet."
    later = c["book"].notna() & ~c["book"].isin(NOT_SPORTSBOOKS) & (c["fetched"] > c["at"])
    over = (1 / c["o"]) / (1 / c["o"] + 1 / c["u"])
    c["close"] = np.where(later, np.where(c["side"] == "over", over, 1 - over), np.nan)
    keys = [k for k in cols if k not in ("book", "o", "u", "fetched")]
    p = c.groupby("id", as_index=False).agg({**{k: "first" for k in keys if k != "id"}, "close": "mean"})
    void = p["v"].isna() | p["dnp"].fillna(True).astype(bool) | (p["v"] == p["line"])
    won = (p["v"] > p["line"]) == (p["side"] == "over")
    p["beat"] = np.where(void, np.nan, won.astype(float) - p["market_prob"])
    p["clv"] = (p["close"] - p["market_prob"]) * 100
    p["gap"] = (p["prob"] - p["market_prob"]) * 100
    p["bucket"] = pd.cut(p["hours"], [0, .5, 2, 6, 1e9], labels=["under 30 min", "30 min-2 h", "2-6 h", "6 h+"])

    def stat(v):
        v = v.dropna()
        if len(v) < 2 or v.std(ddof=1) == 0:
            return f"{len(v)}, too few"
        return f"{len(v)}, mean {v.mean():+.2f} (t {v.mean() / (v.std(ddof=1) / np.sqrt(len(v))):+.1f})"

    def line(name, g):
        g = g.sort_values("at").groupby(["game_id", "player_id", "market"]).tail(1)
        return (f"  {name}: clv points {stat(g['clv'])}; beat the books' chance, points "
                f"{stat(g['beat'] * 100)}")

    out = ["Timing (does the model get ahead of the books close to tip-off?):"]
    for b, g in p.groupby("bucket", observed=True):
        out.append(line(f"picked {b} before tip-off", g))
        for lo, hi, name in ((-100, 1, "model within 1 point of the books"), (1, 3, "model 1-3 points over"),
                             (3, 100, "model 3+ points over")):
            out.append("  " + line(name, g[(g["gap"] >= lo) & (g["gap"] < hi)]))
    same = (p["prev_side"] == p["side"]) & (p["prev_line"] == p["line"])
    dm = (p["model_prob"] - p["prev_model"]) * 100            # both for the side taken
    dk = (p["market_prob"] - p["prev_market"]) * 100
    news = same & (np.abs(dm) >= 3)
    ahead = news & ((np.sign(dm) != np.sign(dk)) | (np.abs(dk) < np.abs(dm) / 2))
    out.append(line("model moved 3+ points since its previous pick (news)", p[news]))
    out.append(line("  ...and the books had moved less than half as much", p[ahead]))
    out.append(line("  ...and the books had already moved with it", p[news & ~ahead]))
    return "\n".join(out)


def run(conn, now: datetime, run_id: str, hours: int = HOURS, dry: bool = False,
        min_books: int = MIN_BOOKS) -> dict:
    s = stacker(conn)
    if s is None:
        log.warning("no production stacker yet (run market-backtest): no picks")
        return {"picks": 0, "reason": "no stacker"}
    ver, st = s
    c = candidates(conn, now, hours)
    if c.empty:
        if dry:                           # the graded record still shows before the day's lines are in
            print(record(conn) + "\n")
        return {"picks": 0, "lines": 0}
    # Only the sportsbooks the stacker learned from: PropLine also lists exchanges, prediction
    # markets and pick'em sites, whose prices aren't a book's and whose count would put the
    # books feature far outside what was learned.
    known = set(st.get("books") or BOOKS) - NOT_SPORTSBOOKS
    seen = c["book"].value_counts()
    c = c[c["book"].isin(known)].reset_index(drop=True)
    if c.empty:
        return {"picks": 0, "lines": 0, "reason": "no line from a known sportsbook"}
    c, dropped = M.clean(c)
    scored = score(c, st)
    picks = choose(scored)
    few = int((picks["books"] < min_books).sum())
    picks = picks[picks["books"] >= min_books].reset_index(drop=True)
    if dry:
        print(record(conn) + "\n")
        print(stored(conn, now, hours) + "\n")
        print("Books in the day's lines (kept: *): "
              + ", ".join(f"{b}{'*' if b in known else ''} {n}" for b, n in seen.items()) + "\n")
        print(check(scored, st, picks))
        return {"lines": len(c), "left_out": dropped, "picks": len(picks), "few_books": few, "stored": 0,
                "stacker": ver}
    rows = [(p.game_id, p.player_id, p.market, p.side, float(p.line), float(p.prob), float(p.prob_push),
             float(p.model_prob), float(p.market_prob), float(p.min_odds), p.book, float(p.odds), float(p.ev),
             int(p.books), int(p.prediction_id), ver, p.odds_fetched_at, now, run_id) for p in picks.itertuples()]
    with conn.cursor() as cur:
        cur.executemany(
            """insert into nba.picks (game_id, player_id, market, side, line, prob, prob_push, model_prob, market_prob,
                   min_odds, book, odds, ev, books, prediction_id, stacker_version, odds_fetched_at, created_at, run_id)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", rows)
    return {"lines": len(c), "left_out": dropped, "picks": len(rows), "few_books": few,
            "ev_above_5": int((picks["ev"] > 0.05).sum()),
            "stacker": ver}
