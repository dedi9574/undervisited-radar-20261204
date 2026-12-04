#!/usr/bin/env python3
"""Undervisited Radar: damped-growth breakout forecaster.

Reads one snapshot {"snapshot_date", "games": [...]} from the input file
given as argv[1] and writes {"ranked": [...]} (at most 10 eligible game
ids expected to pass 100,000 visits within 30 days) to
$MAKEFUN_OUTPUT_DIR/<id>.out, or ./<id>.out when that variable is unset.

Method, in short: for every eligible game (visits < 25,000) fit a
log-linear slope on its nonzero daily visits, project the next 30 days
with exponentially damped growth (time constant 30 days), scale the
projection by staying-power signals (favorites share and session
length), and keep the games whose projected total reaches 85% of the
100,000 breakout line. One-day spikes above 2.75x are discarded as
fading noise. Very new launches (at most 4 days of history) carry
almost no signal, so they only fill leftover slots in viral weeks.
The week's kind is read from the platform-wide median log-growth
slope: a deeply negative median means a week with no breakouts at
all, so the answer is the empty list.

Standard library only. Deterministic: no randomness, no wall clock.
"""

import json
import math
import os
import sys

ELIGIBLE_MAX = 25000
TARGET = 100000
PICK_LINE = 0.85 * TARGET
SLOPE_CAP = 0.13
TAU = 30.0
HORIZON = 30
SPIKE_MAX = 2.75
FAV_WEIGHT = 3.0
SESS_WEIGHT = 0.3
SESS_SCALE = 10.0
NO_BREAK_MEDIAN = -0.011
QUIET_MEDIAN = 0.001
VIRAL_MEDIAN = 0.015
MAX_PICK_QUIET = 2
MAX_PICK_NORMAL = 7
MAX_PICK_VIRAL = 10
NEW_LAUNCH_DAYS = 4


def log_slope(daily):
    """Least-squares slope of log(daily visits) over nonzero days.

    Uses the original day indices, so gaps before a launch do not
    bend the fit. Returns None when fewer than two nonzero days.
    """
    xs = []
    ys = []
    for i, v in enumerate(daily):
        if v > 0:
            xs.append(float(i))
            ys.append(math.log(float(v)))
    if len(xs) < 2:
        return None
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0.0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def start_level(daily):
    """Level the projection starts from: mostly the latest day, with
    a little of the last three days' average to soften one-day noise."""
    last = float(daily[-1]) if daily else 0.0
    tail = daily[-3:] if daily else []
    avg3 = sum(float(v) for v in tail) / len(tail) if tail else 0.0
    return 0.6 * last + 0.4 * avg3


def damped_total(level, slope):
    """Visits over the next HORIZON days if the daily growth rate
    decays exponentially with time constant TAU.

    Day t's level is level * exp(slope * TAU * (1 - exp(-t / TAU))):
    the growth rate on day t is slope * exp(-t / TAU), so early
    growth counts almost in full and late growth fades out.
    """
    if level <= 0.0:
        return 0.0
    s = min(slope, SLOPE_CAP)
    total = 0.0
    for t in range(1, HORIZON + 1):
        total += level * math.exp(s * TAU * (1.0 - math.exp(-t / TAU)))
    return total


def quality(game):
    """Staying-power multiplier from the favorites share and the
    average session length. Both are noisy on their own, so they
    scale the projection rather than deciding it."""
    visits = game.get("visits") or 0
    fav = game.get("favorites") or 0
    fav_ratio = (fav / visits) if visits > 0 else 0.0
    sess = game.get("avg_session_min") or 0.0
    return (1.0 + FAV_WEIGHT * fav_ratio) * (1.0 + SESS_WEIGHT * float(sess) / SESS_SCALE)


def has_spike(daily):
    """True when any single day jumps more than SPIKE_MAX times the
    previous day's visits. Real breakouts climb steadily; a lone
    spike fades within days."""
    prev = None
    for v in daily:
        if prev is not None and prev > 0 and v > SPIKE_MAX * prev:
            return True
        prev = v
    return False


def median(values):
    vals = sorted(values)
    n = len(vals)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2:
        return vals[mid]
    return 0.5 * (vals[mid - 1] + vals[mid])


def rank_games(games):
    """Return the ranked pick list for one snapshot."""
    slopes = []
    for g in games:
        s = log_slope(g.get("daily_visits") or [])
        if s is not None:
            slopes.append(s)
    week_median = median(slopes)
    if week_median <= NO_BREAK_MEDIAN:
        return []
    if week_median < QUIET_MEDIAN:
        max_picks = MAX_PICK_QUIET
    elif week_median < VIRAL_MEDIAN:
        max_picks = MAX_PICK_NORMAL
    else:
        max_picks = MAX_PICK_VIRAL

    main = []
    launches = []
    for g in games:
        visits = g.get("visits") or 0
        if visits >= ELIGIBLE_MAX:
            continue
        daily = g.get("daily_visits") or []
        nonzero = sum(1 for v in daily if v > 0)
        if nonzero <= NEW_LAUNCH_DAYS:
            # Rank a launch by its smoothed level, not one raw day:
            # a single-day blip should not outrank a steadier start.
            launches.append((start_level(daily) * quality(g), g["id"]))
            continue
        if has_spike(daily):
            continue
        slope = log_slope(daily)
        if slope is None:
            continue
        level = start_level(daily)
        projected = damped_total(level, slope) * quality(g)
        total = visits + projected
        if total >= PICK_LINE:
            main.append((total, g["id"]))

    main.sort(key=lambda p: (-p[0], p[1]))
    picks = [gid for _, gid in main[:max_picks]]
    if len(picks) < max_picks and week_median >= VIRAL_MEDIAN:
        launches.sort(key=lambda p: (-p[0], p[1]))
        seen = set(picks)
        for _, gid in launches:
            if len(picks) >= max_picks:
                break
            if gid not in seen:
                picks.append(gid)
                seen.add(gid)
    return picks


def main(argv):
    if len(argv) < 2:
        sys.stderr.write("usage: main.py <input-file>\n")
        return 2
    in_path = argv[1]
    with open(in_path, "r", encoding="utf-8") as fh:
        snap = json.load(fh)
    games = snap.get("games") or []
    ranked = rank_games(games)
    base = os.path.basename(in_path)
    if base.endswith(".in"):
        base = base[:-3]
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "."
    out_path = os.path.join(out_dir, base + ".out")
    os.makedirs(out_dir, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"ranked": ranked}))
        fh.write("\n")
    os.chmod(out_path, 0o644)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
