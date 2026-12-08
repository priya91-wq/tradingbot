"""
crossover_detection.py -- robust EMA crossover detection. Pure, offline, RESEARCH ONLY.

No data files, no network, no orders, no position, no profit. It turns two lines (fast, slow) into labels.

THE IDEA
    The "gap" is fast minus slow. Think of the fast line as standing on one side of the slow line:
    ABOVE (gap > 0) or BELOW (gap < 0). A crossover is the move from one side to the other.

    * A gap of EXACTLY zero is a touch, not a side. It never creates a signal and changes nothing.
    * We remember the last CLEAR side. A signal happens only on a bar whose clear side DIFFERS from it,
      and that bar then becomes the remembered side, so one crossover can never fire twice.
    * The very first clear side is only remembered (nothing to cross from yet). So a trend that is
      already running when the data starts is ignored until a real crossover happens.
    * An empty (NaN) gap means "unknown". We forget the remembered side, so no signal can span it.

    Only the current bar and earlier bars are used (no peeking at the future).

WHAT THIS MODULE DOES NOT DO (read this before using it in a backtest)
    The reset on NaN is only a SAFETY NET. It is NOT how the Strategy 1 missing-hour rule is implemented.
    That rule ("a missing hour restarts the series: EMAs, 78-bar warm-up, and no signal across the gap")
    must be done by the CALLER, by cutting the data at every missing hour and handling each continuous piece
    on its own. Two small helpers below support that:
        continuous_segments(timestamps, step)   where the pieces are
        segment_bar_counts(length, segments)    1, 2, 3 ... restarting in every piece (use for the warm-up)
    Typical caller (for every piece separately): EMA 12 and EMA 26 -> detect_crossovers -> allow a signal only
    where the piece's own bar count is at least 78.

Compatible with Python 3.9+.
"""

import math
from typing import List, Tuple

import numpy as np
import pandas as pd

BULLISH = "BULLISH"      # fast moved from clearly below slow to clearly above slow
BEARISH = "BEARISH"      # fast moved from clearly above slow to clearly below slow


def gap_side(value: float) -> float:
    """+1.0 above zero, -1.0 below zero, 0.0 exactly zero, NaN if unknown."""
    if math.isnan(value):
        return math.nan
    return 1.0 if value > 0 else (-1.0 if value < 0 else 0.0)


def detect_crossovers(fast: pd.Series, slow: pd.Series) -> pd.Series:
    """Label every bar BULLISH, BEARISH or "" (nothing). Uses only this bar and earlier bars.

    `fast` and `slow` must be pandas Series of the same length with the SAME index, holding finite numbers
    or NaN (unknown). NaN is normal during an EMA's warm-up. Infinite values are refused, and so are
    mismatched inputs (they would otherwise silently turn into "unknown" and hide signals).
    """
    for name, series in (("fast", fast), ("slow", slow)):
        if not isinstance(series, pd.Series):
            raise TypeError(f"{name} must be a pandas Series")
    if len(fast) != len(slow):
        raise ValueError(f"fast has {len(fast)} values but slow has {len(slow)}")
    if not fast.index.equals(slow.index):
        raise ValueError("fast and slow must have the same index (same bars in the same order)")
    fast_values, slow_values = fast.to_numpy(dtype=float), slow.to_numpy(dtype=float)
    if np.isinf(fast_values).any() or np.isinf(slow_values).any():
        raise ValueError("fast or slow contains infinite values")

    gap = fast_values - slow_values
    labels = [""] * len(gap)
    remembered_side = None                     # the last clear side we have seen
    for position, value in enumerate(gap):
        side = gap_side(float(value))
        if math.isnan(side):                   # unknown data: forget, so no signal can span it
            remembered_side = None
        elif side == 0.0:                      # a touch is not a cross: change nothing
            continue
        elif remembered_side is None:          # first clear side: just remember it, no signal
            remembered_side = side
        elif side != remembered_side:          # clear side changed: that is a crossover
            labels[position] = BULLISH if side > 0 else BEARISH
            remembered_side = side
    return pd.Series(labels, index=fast.index, dtype=object)


# ============================================================ helpers for the CALLER (missing-hour rule)
def continuous_segments(timestamps, step: pd.Timedelta) -> List[Tuple[int, int]]:
    """Cut the bars into continuous pieces. Returns [(start, stop), ...] as row positions, stop excluded.

    A new piece starts after every place where two consecutive bars are NOT exactly `step` apart (a
    missing bar). Timestamps must be strictly increasing and unique, otherwise ValueError.
    Example: hourly bars at 00, 01, 03, 04 with step 1 hour -> [(0, 2), (2, 4)].
    """
    stamps = pd.DatetimeIndex(pd.to_datetime(pd.Series(timestamps), utc=True))
    if len(stamps) == 0:
        return []
    if not (stamps.is_monotonic_increasing and stamps.is_unique):
        raise ValueError("timestamps must be strictly increasing with no duplicates")
    breaks = [i for i in range(1, len(stamps)) if stamps[i] - stamps[i - 1] != step]
    edges = [0] + breaks + [len(stamps)]
    return list(zip(edges[:-1], edges[1:]))


def segment_bar_counts(length: int, segments: List[Tuple[int, int]]) -> pd.Series:
    """For each row: how many bars its continuous piece has had so far (1, 2, 3 ...), restarting per piece.

    Use it for the warm-up rule: a signal is allowed only where this count is at least 78.
    """
    counts = np.zeros(length, dtype=int)
    for start, stop in segments:
        counts[start:stop] = np.arange(1, stop - start + 1)
    if length and (counts == 0).any():
        raise ValueError("segments do not cover every row")
    return pd.Series(counts)
