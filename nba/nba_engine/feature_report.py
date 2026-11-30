"""The features report: coverage, the time check, and whether the features
carry signal (simple averages as predictors, and the direction of rest,
opponent and pace effects). Nothing here is a model; it only checks that
the inputs for stage 3 are sound.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import features as F

KEY = ["minutes_l10", "points_l10", "minutes_ewm", "points_season_blend", "rest_days", "opp_def_rtg",
       "game_pace", "missed_team_games"]


def played(x: pd.DataFrame, lab: pd.DataFrame) -> pd.DataFrame:
    """Rows where the player played and the line is clean, with outcomes."""
    d = x.merge(lab.rename(columns={s: f"y_{s}" for s in F.STATS}), on=["game_id", "player_id"])
    bad = d["flags"].fillna("").str.contains("|".join(F.BAD_FLAGS))
    return d[~d["did_not_play"].astype(bool) & d["y_minutes"].notna() & ~bad]


def leaks(x: pd.DataFrame) -> int:
    """Rows whose information is not strictly before tip-off (must be 0)."""
    return int((x["as_of"].notna() & (x["as_of"] >= x["tipoff_at"])).sum())


def _season(s: int) -> str:
    return f"{s - 1}-{s % 100:02d}"


def render(x: pd.DataFrame, lab: pd.DataFrame) -> str:
    out = [f"Features {F.VERSION}: {len(x):,} player lines, {len(F.FEATURE_NAMES)} features each.", ""]
    n_leak = leaks(x)
    out.append(f"Time check: {n_leak} rows use information from tip-off or later "
               f"({'ok' if n_leak == 0 else 'CRITICAL'}).")
    out += ["", "Season | Lines | With history | Played, 5+ games before",
            "--- | --- | --- | ---"]
    d = played(x, lab)
    d5 = d[d["games_played"] >= 5]
    for s, g in x.groupby("season"):
        out.append(f"{_season(s)} | {len(g):,} | {(g['games_played'] > 0).mean():.1%} | "
                   f"{int((d5['season'] == s).sum()):,}")

    if len(d5) < 100:
        out += ["", f"Only {len(d5)} played rows with 5+ earlier games: too few to check signal."]
        return "\n".join(out)
    out += ["", "Missing (played rows with 5+ earlier games): "
            + ", ".join(f"{c} {d5[c].isna().mean():.1%}" for c in KEY)]

    out += ["", "Simple averages as predictors (played rows, 5+ earlier games). MAE; correlation in brackets.",
            "", "Stat | Last 10 | Last 20 | Season blend | Exp. weighted", "--- | --- | --- | --- | ---"]
    for s in F.STATS:
        y = d5[f"y_{s}"]
        cells = []
        for c in (f"{s}_l10", f"{s}_l20", f"{s}_season_blend", "minutes_ewm" if s == "minutes" else None):
            if c is None:
                cells.append("")
                continue
            ok = d5[c].notna()
            mae = (d5.loc[ok, c] - y[ok]).abs().mean()
            r = np.corrcoef(d5.loc[ok, c], y[ok])[0, 1]
            cells.append(f"{mae:.2f} ({r:.2f})")
        out.append(f"{s} | " + " | ".join(cells))

    out += ["", "Effects (actual minus last-10 average, played rows with 5+ earlier games):"]
    res_m = d5["y_minutes"] - d5["minutes_l10"]
    res_p = d5["y_points"] - d5["points_l10"]
    b2b = d5["back_to_back"] == 1
    out.append(f"- minutes on a back-to-back {res_m[b2b].mean():+.2f}, otherwise {res_m[~b2b].mean():+.2f}")
    back = d5["missed_team_games"] >= 3
    out.append(f"- minutes back after missing 3+ team games {res_m[back].mean():+.2f} (n={int(back.sum()):,})")
    for name, col in (("opponent defence (points allowed / league)", "opp_def_rel"), ("game pace / league", "game_pace_rel")):
        q = pd.qcut(d5[col], 4, labels=False, duplicates="drop")
        cells = ", ".join(f"Q{int(k) + 1} {res_p[q == k].mean():+.2f}" for k in sorted(q.dropna().unique()))
        out.append(f"- points by {name}, lowest to highest quarter: {cells}")
    return "\n".join(out)
