"""
PROPOSAL (not in the project yet): robust EMA crossover detection. Pure, offline, research only.

A crossover is the fast-minus-slow "gap" moving from one CLEAR side of zero to the other.
    * A gap of exactly 0 is a touch, not a side. It never creates a signal by itself.
    * We remember the last clear side (+1 fast above slow, -1 fast below slow).
    * A signal happens only on a bar whose clear side DIFFERS from the remembered side.
      That bar becomes the new remembered side, so the same crossover can never fire twice.
    * The very first clear side is only remembered (nothing to cross from yet).
    * An empty (NaN) gap means "unknown data": we forget the remembered side, so no signal spans a hole.
"""

import math

import pandas as pd

BULLISH = "BULLISH"      # fast moved from below slow to above slow
BEARISH = "BEARISH"      # fast moved from above slow to below slow


def gap_side(value: float) -> float:
    """+1 above zero, -1 below zero, 0 exactly zero, NaN if unknown."""
    if math.isnan(value):
        return math.nan
    return 1.0 if value > 0 else (-1.0 if value < 0 else 0.0)


def detect_crossovers(fast: pd.Series, slow: pd.Series) -> pd.Series:
    """Label every bar BULLISH, BEARISH or "" (nothing). Uses only this bar and earlier bars."""
    gap = fast - slow
    labels = [""] * len(gap)
    remembered_side = None                     # the last clear side we have seen
    for position, value in enumerate(gap.to_numpy(dtype=float)):
        side = gap_side(value)
        if math.isnan(side):                   # unknown data: forget, so no signal can span the hole
            remembered_side = None
        elif side == 0.0:                      # a touch is not a cross: change nothing
            continue
        elif remembered_side is None:          # first clear side: just remember it, no signal
            remembered_side = side
        elif side != remembered_side:          # clear side changed: that is a crossover
            labels[position] = BULLISH if side > 0 else BEARISH
            remembered_side = side
    return pd.Series(labels, index=gap.index, dtype=object)
