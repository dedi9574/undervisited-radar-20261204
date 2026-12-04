"""Undervisited Radar: rank the next Roblox breakout.

Reads one snapshot JSON {"snapshot_date", "games": [...]} from
/input/<id>.in (or argv[1] when testing locally) and writes
{"ranked": [...]} with at most 10 eligible game ids to /output/<id>.out.

Method (tuned on the 12 public practice snapshots):
  * A game breaks out when its visits at the snapshot plus its visits over
    the next 30 days reach 100,000. It needs roughly 3,000 extra visits a
    day, so the forecaster projects each game's daily visits 30 days out
    with a damped geometric growth fitted to its 14-day history.
  * One-day spikes are the big trap: a game that jumps 3x-50x in a day
    almost always fades within days. No breakout in the practice data ever
    jumped more than ~2.3x in one day, so any game with a single-day jump
    over 2.75x (from a base of at least 50) is dropped outright.
  * Growth is fitted on the nonzero days only, so a new launch's ramp from
    0 does not fake a growth rate; the slope is also capped against the
    smoothed-series slope. Staying power (favorites share, session length)
    multiplies the projection.
  * Brand-new launches (4 or fewer nonzero days) carry almost no signal
    beyond their last day's level and their quality, so they are ranked
    separately and only fill leftover slots in viral weeks.
  * The kind of week is read from the platform itself: the median
    log-growth slope of all games separates no-breakout weeks (median
    slope <= -0.011, answer empty), quiet weeks (few picks), normal weeks
    and viral weeks (up to 10 picks). Listing extra wrong picks costs
    points, so the list is kept short whenever the week looks quiet.

Standard library only. Deterministic: no randomness anywhere.
"""

import json
import math
import os
import sys

# --- tuned constants (fitted on the 12 public practice snapshots) ---
GROWTH_CAP = 0.13      # max daily log-growth used in the projection
DAMP_TAU = 30.0        # days over which excess growth decays toward flat
PROJ_BAR = 0.85        # projected total must reach 85% of 100k to be picked
JUMP_LIMIT = 2.75      # drop games whose daily visits jump more than this
FAV_WEIGHT = 3.0       # quality: favorites share above 5% boosts projection
SESS_WEIGHT = 0.3      # quality: session length above 13 min boosts it
NEW_FAV_WEIGHT = 6.0   # new-launch quality weight on favorites share
NEW_SESS_WEIGHT = 0.5  # new-launch quality weight on session length
NEW_MIN_SCORE = 600.0  # a new launch must score at least this to be listed
NONE_SLOPE = -0.011    # median platform slope at/below this: no breakouts
QUIET_SLOPE = 0.002    # median slope at/below this: quiet week
VIRAL_SLOPE = 0.02     # median slope above this: viral week
QUIET_MAX = 2          # max picks in a quiet week
NORMAL_MAX = 7         # max picks in a normal week
VIRAL_MAX = 10         # max picks in a viral week


def _median(values):
    vals = sorted(values)
    n = len(vals)
    if n == 0:
        return 0.0
    if n % 2:
        return vals[n // 2]
    return 0.5 * (vals[n // 2 - 1] + vals[n // 2])


def _loglin_slope(xs):
    """Slope of ln(x + 1) against the day index, over the nonzero days."""
    pts = [(i, math.log(x + 1.0)) for i, x in enumerate(xs) if x > 0]
    if len(pts) < 3:
        return None
    n = len(pts)
    sx = sum(p[0] for p in pts)
    sy = sum(p[1] for p in pts)
    sxx = sum(p[0] * p[0] for p in pts)
    sxy = sum(p[0] * p[1] for p in pts)
    den = n * sxx - sx * sx
    if den == 0:
        return 0.0
    return (n * sxy - sx * sy) / den


def _max_jump(daily):
    """Largest single-day jump, counting only jumps from a base of >= 50."""
    worst = 1.0
    for i in range(1, len(daily)):
        if daily[i - 1] >= 50:
            ratio = daily[i] / daily[i - 1]
            if ratio > worst:
                worst = ratio
    return worst


def _quality(game, fav_w, sess_w):
    """Staying-power multiplier from favorites share and session length."""
    visits = game["visits"]
    fav = game["favorites"] / visits if visits > 0 else 0.0
    sess = game["avg_session_min"]
    q = 1.0 + fav_w * (fav - 0.05) + sess_w * (sess - 13.0) / 13.0
    return max(0.7, min(1.4, q))


def _new_launch_score(game):
    """Score for a game with 4 or fewer days of history: last day's level
    times a strong quality factor. Returns None when there is no history."""
    daily = game["daily_visits"]
    nonzero = [x for x in daily if x > 0]
    if not nonzero:
        return None
    fav = game["favorites"] / game["visits"] if game["visits"] > 0 else 0.0
    sess = game["avg_session_min"]
    q = 0.4 + NEW_FAV_WEIGHT * fav + NEW_SESS_WEIGHT * sess / 20.0
    q = max(0.5, min(2.0, q))
    return nonzero[-1] * q


def _established_projection(game):
    """Projected visits at snapshot + 30 days for a game with real history."""
    daily = [float(x) for x in game["daily_visits"]]
    n = len(daily)
    if n == 0:
        return None
    # Growth fitted on the nonzero days only, keeping the true day indices:
    # a launch ramp from 0 would otherwise fake a huge slope. Cross-check
    # against the 3-day smoothed series and keep the smaller slope when
    # growth is positive.
    slope = _loglin_slope(daily)
    smoothed = [
        sum(daily[max(0, i - 2):i + 1]) / len(daily[max(0, i - 2):i + 1])
        for i in range(n)
    ]
    slope_smooth = _loglin_slope(smoothed)
    if slope is None:
        return None
    if slope_smooth is not None and slope > 0:
        slope = min(slope, slope_smooth)
    last3 = sum(daily[-3:]) / 3.0
    level = 0.6 * daily[-1] + 0.4 * last3
    growth = math.exp(min(max(slope, -0.05), GROWTH_CAP))
    total = 0.0
    current = level
    for t in range(1, 31):
        if growth > 1.0:
            step = 1.0 + (growth - 1.0) * math.exp(-t / DAMP_TAU)
        else:
            step = growth
        current *= step
        total += current
    q = _quality(game, FAV_WEIGHT, SESS_WEIGHT)
    return (game["visits"] + total) * q


def _median_platform_slope(games):
    """Median log-growth slope across every game in the snapshot. The
    platform's drift reveals the kind of week: viral weeks drift up,
    quiet weeks drift down, no-breakout weeks drift down hardest."""
    slopes = []
    for game in games:
        daily = game["daily_visits"]
        smoothed = [
            sum(daily[max(0, i - 2):i + 1]) / len(daily[max(0, i - 2):i + 1])
            for i in range(len(daily))
        ]
        slope = _loglin_slope(smoothed)
        if slope is not None:
            slopes.append(slope)
    return _median(slopes)


def rank_games(snapshot):
    games = snapshot.get("games", [])
    drift = _median_platform_slope(games)
    if drift <= NONE_SLOPE:
        max_picks = 0
    elif drift <= QUIET_SLOPE:
        max_picks = QUIET_MAX
    elif drift <= VIRAL_SLOPE:
        max_picks = NORMAL_MAX
    else:
        max_picks = VIRAL_MAX
    if max_picks == 0:
        return []

    established = []
    launches = []
    for game in snapshot.get("games", []):
        if game["visits"] >= 25000:
            continue
        if not game.get("daily_visits"):
            continue
        if _max_jump(game["daily_visits"]) > JUMP_LIMIT:
            continue
        nonzero = sum(1 for x in game["daily_visits"] if x > 0)
        if nonzero <= 4:
            score = _new_launch_score(game)
            if score is not None:
                launches.append((score, game["id"]))
            continue
        proj = _established_projection(game)
        if proj is not None:
            established.append((proj, game["id"]))

    established.sort(reverse=True)
    launches.sort(reverse=True)

    picks = []
    for proj, gid in established:
        if proj >= PROJ_BAR * 100000 and len(picks) < max_picks:
            picks.append(gid)
    # New launches are lottery tickets: only spend leftover slots on them
    # in a viral week, where the denominator is large and a hit pays off.
    if max_picks == VIRAL_MAX:
        for score, gid in launches:
            if len(picks) >= max_picks:
                break
            if score >= NEW_MIN_SCORE:
                picks.append(gid)
    return picks


def _find_input():
    if len(sys.argv) > 1:
        return sys.argv[1]
    in_dir = "/input"
    if os.path.isdir(in_dir):
        names = sorted(f for f in os.listdir(in_dir) if f.endswith(".in"))
        if names:
            return os.path.join(in_dir, names[0])
    raise SystemExit("no input file found (expected /input/<id>.in)")


def _output_path(case_id):
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR")
    if not out_dir:
        out_dir = "/output" if os.path.isdir("/output") else "."
    return os.path.join(out_dir, case_id + ".out")


def main():
    in_path = _find_input()
    case_id = os.path.basename(in_path)
    if case_id.endswith(".in"):
        case_id = case_id[:-3]
    with open(in_path, "r", encoding="utf-8") as fh:
        snapshot = json.load(fh)
    ranked = rank_games(snapshot)
    out_path = _output_path(case_id)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"ranked": ranked}, fh)
        fh.write("\n")
    try:
        os.chmod(out_path, 0o644)
    except OSError:
        pass


if __name__ == "__main__":
    main()
