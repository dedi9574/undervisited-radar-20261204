# Undervisited Radar

[![make.fun · u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/dedi9574/undervisited-radar-20261204/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/dedi9574/undervisited-radar-20261204/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

A forecaster for make.fun's [Undervisited Radar: Rank the Next Roblox Breakout](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4) bounty ($500 in USDC).

`main.py` (Python 3.13, standard library only) reads one snapshot
`{"snapshot_date", "games": [...]}` and writes a ranked list of at most
10 eligible games (under 25,000 visits) expected to pass 100,000 visits
within the 30 days after the snapshot.

How it picks:

- **Damped-growth projection.** For each game it fits a log-linear
  slope on the nonzero days of its 14 daily visit counts, caps the
  slope at 0.13/day, and projects the next 30 days with growth that
  decays exponentially (time constant 30 days) from a starting level
  of 0.6 × the last day + 0.4 × the last three days' average.
- **Staying power.** The projection is scaled by the favorites share
  and the average session length, which signal whether players stick
  around.
- **Spike filter.** A game that jumps more than 2.75× in a single day
  is discarded: real breakouts climb steadily, spikes fade.
- **Threshold.** A game is picked only when its visits plus the
  projected 30 days reach at least 85% of the 100,000 breakout line.
- **Week calibration.** The platform-wide median log-growth slope
  reveals the week's kind: at or below −0.011 the week has no
  breakouts, so the answer is the empty list; otherwise the pick cap
  is 2 (quiet), 7 (normal) or 10 (viral).
- **New launches** (at most 4 days of history) carry almost no
  signal, so they only fill leftover slots in viral weeks.

Usage: `python3 main.py <input-file>` writes `<id>.out` to
`$MAKEFUN_OUTPUT_DIR` when set, otherwise to the current directory.
Deterministic and fast (about 0.05 s per snapshot).
