"""
Tests for src/research/crossover_detection.py. Offline; invented numbers and synthetic data only.
"""

import ast
import itertools
import math
import random
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from history_helpers import NOW, UTC
from src.data.data_quality import DEFAULT_CONFIG, require_valid_bars
from src.learning import ema_crossover_lesson as lesson
from src.learning.moving_averages import exponential_moving_average
from src.research import crossover_detection as detection
from src.research.crossover_detection import (BEARISH, BULLISH, continuous_segments, detect_crossovers,
                                              segment_bar_counts)
from src.research_views.bar_views import hourly_view

NAN = float("nan")


def labels(gaps):
    """Feed a list of gaps (fast minus slow) as fast = gap, slow = 0."""
    fast = pd.Series(gaps, dtype=float)
    return detect_crossovers(fast, pd.Series(0.0, index=fast.index)).tolist()


# ---------------------------------------------------------------- a FROZEN copy of the old (2026-11-24) rule
def old_literal_rule(gaps):
    """The rule the lesson used before 2026-11-25, copied here so comparisons stay meaningful forever.

        BULLISH: previous gap <= 0 and gap > 0      BEARISH: previous gap >= 0 and gap < 0
    """
    gap = pd.Series(gaps, dtype=float)
    previous = gap.shift(1)
    out = pd.Series("", index=gap.index, dtype=object)
    out[(previous <= 0) & (gap > 0)] = BULLISH
    out[(previous >= 0) & (gap < 0)] = BEARISH
    return out.tolist()


def oracle(gaps):
    """A second, differently written implementation: cut at NaN, then compare consecutive CLEAR bars."""
    out = [""] * len(gaps)
    chunks, current = [], []
    for i, g in enumerate(gaps):
        if math.isnan(g):
            chunks.append(current)
            current = []
        else:
            current.append(i)
    chunks.append(current)
    for chunk in chunks:
        clear = [i for i in chunk if gaps[i] != 0]
        for a, b in zip(clear, clear[1:]):
            if (gaps[a] > 0) != (gaps[b] > 0):
                out[b] = BULLISH if gaps[b] > 0 else BEARISH
    return out


# ---------------------------------------------------------------- normal crossovers
def test_normal_bullish_and_bearish():
    assert labels([-2, -1, 1, 2]) == ["", "", BULLISH, ""]
    assert labels([2, 1, -1, -2]) == ["", "", BEARISH, ""]


def test_staying_on_one_side_gives_nothing():
    assert labels([1, 2, 3, 1]) == ["", "", "", ""]
    assert labels([-1, -2, -3, -1]) == ["", "", "", ""]


def test_the_first_bar_never_signals():
    assert labels([5]) == [""]
    assert labels([5, 6]) == ["", ""]


def test_works_on_real_fast_and_slow_lines_not_just_gaps():
    fast = pd.Series([99.0, 99.5, 100.5, 101.0, 100.0, 99.0])
    slow = pd.Series([100.0] * 6)
    assert detect_crossovers(fast, slow).tolist() == ["", "", BULLISH, "", "", BEARISH]


# ---------------------------------------------------------------- reversals
def test_reversals_alternate():
    assert labels([-1, 1, -1, 1]) == ["", BULLISH, BEARISH, BULLISH]
    assert labels([1, 1, 1, -1, -1, -1, 1]) == ["", "", "", BEARISH, "", "", BULLISH]


def test_reversals_with_zero_runs_between():
    assert labels([1, 0, -1, 0, 0, 1]) == ["", "", BEARISH, "", "", BULLISH]
    assert labels([1, 0, -1, 0, 1]) == ["", "", BEARISH, "", BULLISH]


# ---------------------------------------------------------------- exact-zero gaps
def test_crossing_through_a_zero_signals_on_the_first_clear_bar_after_it():
    assert labels([-1, 0, 1]) == ["", "", BULLISH]
    assert labels([1, 0, -1]) == ["", "", BEARISH]


def test_touch_and_bounce_is_not_a_crossover():
    assert labels([1, 0, 1]) == ["", "", ""]
    assert labels([-1, 0, -1]) == ["", "", ""]


def test_the_zero_bar_itself_never_carries_a_signal():
    for gaps in ([-1, 0, 1], [1, 0, -1], [1, 0, 1], [-1, 0, -1], [0, 0, 1, 0, -1, 0]):
        for gap, label in zip(gaps, labels(gaps)):
            if gap == 0:
                assert label == ""


# ---------------------------------------------------------------- consecutive zero gaps
def test_several_zeros_between_opposite_sides_give_exactly_one_signal():
    assert labels([-1, 0, 0, 0, 1]) == ["", "", "", "", BULLISH]
    assert labels([1, 0, 0, -1]) == ["", "", "", BEARISH]


def test_several_zeros_then_the_same_side_give_nothing():
    assert labels([1, 0, 0, 1]) == ["", "", "", ""]
    assert labels([-1, 0, 0, 0, -1]) == ["", "", "", "", ""]


def test_series_that_starts_with_zeros_or_is_all_zeros():
    assert labels([0, 0, 1]) == ["", "", ""]                  # first clear side: remembered only
    assert labels([0, 0, 1, -1]) == ["", "", "", BEARISH]
    assert labels([0, 0, 0]) == ["", "", ""]


def test_two_exactly_equal_lines():
    flat = pd.Series([100.0] * 5)
    assert detect_crossovers(flat, flat.copy()).tolist() == [""] * 5


# ---------------------------------------------------------------- NaN and NaN + zero combinations
def test_leading_unknown_values_are_the_warm_up_and_give_nothing():
    assert labels([NAN, NAN, 1, 1, -1]) == ["", "", "", "", BEARISH]


def test_no_signal_spans_a_hole():
    assert labels([1, NAN, -1]) == ["", "", ""]
    assert labels([1, NAN, 1, -1]) == ["", "", "", BEARISH]
    assert labels([-1, NAN, 1, -1, 1]) == ["", "", "", BEARISH, BULLISH]


def test_nan_and_zero_together():
    assert labels([-1, NAN, 0, 1]) == ["", "", "", ""]          # the old rule said BULLISH across the hole
    assert labels([-1, 0, NAN, 1]) == ["", "", "", ""]
    assert labels([1, NAN, 0, 0, -1]) == ["", "", "", "", ""]
    assert labels([NAN, 0, 1, 0, -1]) == ["", "", "", "", BEARISH]
    assert labels([0, NAN, 0, 1]) == ["", "", "", ""]


def test_every_short_sequence_with_nan_and_zero_matches_an_independent_oracle():
    checked = 0
    for n in range(1, 7):
        for gaps in itertools.product((-1.0, 0.0, 1.0, NAN), repeat=n):
            assert labels(list(gaps)) == oracle(list(gaps)), gaps
            checked += 1
    assert checked == 5460


# ---------------------------------------------------------------- the no-duplicates guarantee
def random_gaps(seed, length=60):
    rng = random.Random(seed)
    return [rng.choice([-2, -1, 0, 0, 1, 2]) for _ in range(length)]          # lots of exact zeros


def test_signals_always_alternate_and_sit_on_the_correct_side():
    for seed in range(300):
        gaps = random_gaps(seed)
        found = [(i, label) for i, label in enumerate(labels(gaps)) if label]
        for (_, a), (_, b) in zip(found, found[1:]):
            assert a != b, f"seed {seed}: two {a} signals in a row"
        for i, label in found:
            assert gaps[i] != 0 and (label == BULLISH) == (gaps[i] > 0), f"seed {seed}"


# ---------------------------------------------------------------- comparison with the FROZEN old rule
def test_the_old_rule_really_did_produce_false_signals_with_zeros():
    assert old_literal_rule([1, 0, 1]) == ["", "", BULLISH]
    assert old_literal_rule([-1, 0, -1]) == ["", "", BEARISH]
    assert old_literal_rule([1, 0, 0, 1]) == ["", "", "", BULLISH]
    assert old_literal_rule([0, 1]) == ["", BULLISH]


def test_every_short_sequence_new_signals_are_a_subset_of_old_and_dropped_ones_are_false_repeats():
    for n in range(1, 8):
        for gaps in itertools.product((-1, 0, 1), repeat=n):
            new, old = labels(list(gaps)), old_literal_rule(list(gaps))
            last_side = None
            for i, gap in enumerate(gaps):
                if new[i]:
                    assert old[i] == new[i], gaps                                # nothing new that old lacked
                if old[i] and not new[i]:
                    current = 1 if gap > 0 else -1
                    assert last_side is None or last_side == current, gaps      # a repeat, or no side known yet
                if gap != 0:
                    last_side = 1 if gap > 0 else -1


def test_without_exact_zeros_new_and_old_are_identical():
    for seed in range(200):
        rng = random.Random(seed)
        gaps = [rng.choice([-2.5, -1.1, -0.3, 0.3, 1.1, 2.5]) for _ in range(80)]
        assert labels(gaps) == old_literal_rule(gaps), f"seed {seed}"
    assert labels([NAN, NAN, -1.0, 1.0, -1.0]) == old_literal_rule([NAN, NAN, -1.0, 1.0, -1.0])


# ---------------------------------------------------------------- no look-ahead
def test_later_bars_cannot_change_earlier_labels():
    gaps = random_gaps(7, 90)
    assert labels(gaps)[:55] == labels(gaps[:55])


# ---------------------------------------------------------------- input validation
def test_inputs_must_be_series_of_equal_length_and_index():
    good = pd.Series([1.0, 2.0, 3.0])
    with pytest.raises(TypeError, match="pandas Series"):
        detect_crossovers([1.0, 2.0, 3.0], good)
    with pytest.raises(TypeError, match="pandas Series"):
        detect_crossovers(good, np.array([1.0, 2.0, 3.0]))
    with pytest.raises(ValueError, match="values but slow has"):
        detect_crossovers(good, pd.Series([1.0, 2.0]))
    with pytest.raises(ValueError, match="same index"):
        detect_crossovers(good, pd.Series([1.0, 2.0, 3.0], index=[1, 2, 3]))
    with pytest.raises(ValueError, match="same index"):
        detect_crossovers(good, pd.Series([1.0, 2.0, 3.0], index=[2, 1, 0]))      # same labels, different order


def test_infinite_values_are_refused_but_nan_is_allowed():
    good = pd.Series([1.0, 2.0, 3.0])
    with pytest.raises(ValueError, match="infinite"):
        detect_crossovers(pd.Series([1.0, np.inf, 3.0]), good)
    with pytest.raises(ValueError, match="infinite"):
        detect_crossovers(good, pd.Series([1.0, -np.inf, 3.0]))
    assert detect_crossovers(pd.Series([NAN, 2.0, 3.0]), good).tolist() == ["", "", ""]


def test_empty_input_and_index_are_preserved_and_inputs_untouched():
    empty = pd.Series([], dtype=float)
    assert detect_crossovers(empty, empty.copy()).tolist() == []
    idx = pd.date_range("2026-11-01", periods=4, freq="h", tz="UTC")
    fast, slow = pd.Series([1.0, 3.0, 1.0, 3.0], index=idx), pd.Series([2.0] * 4, index=idx)
    before = (fast.copy(), slow.copy())
    result = detect_crossovers(fast, slow)
    assert result.index.equals(idx) and result.tolist() == ["", BULLISH, BEARISH, BULLISH]
    pd.testing.assert_series_equal(fast, before[0])
    pd.testing.assert_series_equal(slow, before[1])


# ---------------------------------------------------------------- caller helpers: missing-hour rule
def hours(*positions):
    base = datetime(2026, 11, 1, tzinfo=UTC)
    return pd.Series([base + timedelta(hours=h) for h in positions])


def test_continuous_segments_cut_at_every_missing_bar():
    step = pd.Timedelta(hours=1)
    assert continuous_segments(hours(0, 1, 3, 4), step) == [(0, 2), (2, 4)]
    assert continuous_segments(hours(0, 1, 2, 3), step) == [(0, 4)]
    assert continuous_segments(hours(0, 2, 4), step) == [(0, 1), (1, 2), (2, 3)]
    assert continuous_segments(hours(5), step) == [(0, 1)]
    assert continuous_segments(hours(), step) == []


def test_continuous_segments_refuse_unsorted_or_duplicate_timestamps():
    step = pd.Timedelta(hours=1)
    for bad in (hours(1, 0, 2), hours(0, 1, 1, 2)):
        with pytest.raises(ValueError, match="strictly increasing"):
            continuous_segments(bad, step)


def test_segment_bar_counts_restart_in_every_piece():
    assert segment_bar_counts(7, [(0, 3), (3, 4), (4, 7)]).tolist() == [1, 2, 3, 1, 1, 2, 3]
    assert segment_bar_counts(0, []).tolist() == []
    with pytest.raises(ValueError, match="do not cover"):
        segment_bar_counts(5, [(0, 3)])


# ---------------------------------------------------------------- the CALLER contract on synthetic hourly data
def wave_minutes(minutes, skip_hours=(), start=datetime(2026, 11, 1, tzinfo=UTC), base=1000.0):
    rows = []
    for m in range(minutes):
        if m // 60 in skip_hours:
            continue
        p = base + 20.0 * math.sin(2 * math.pi * m / 1100.0)
        has = (m % 3 == 0)
        rows.append({"timestamp": start + timedelta(minutes=m), "open": p, "high": p + 0.3, "low": p - 0.3,
                     "close": p + 0.05, "volume": 1.0 if has else 0.0, "trade_count": 2 if has else 0, "vwap": p})
    return pd.DataFrame(rows)


def gated_hourly(minutes, **kw):
    return hourly_view(require_valid_bars(wave_minutes(minutes, **kw), "BTC/USD", DEFAULT_CONFIG,
                                          now=NOW, require_fresh=False))


def test_caller_splits_at_a_missing_hour_and_restarts_ema_warm_up_and_side():
    """What the detector alone cannot do: the CALLER cuts the data and restarts everything per piece."""
    view = gated_hourly(160 * 60, skip_hours=(40,))
    assert len(view.bars) == 159
    pieces = continuous_segments(view.bars["timestamp"], pd.Timedelta(hours=1))
    assert pieces == [(0, 40), (40, 159)]
    counts = segment_bar_counts(len(view.bars), pieces)
    assert counts.iloc[39] == 40 and counts.iloc[40] == 1                       # the warm-up count restarts
    close = view.closes().reset_index(drop=True)
    allowed = pd.Series(False, index=close.index)
    labels_by_row = pd.Series("", index=close.index, dtype=object)
    first_slow_value = []
    for start, stop in pieces:
        part = close.iloc[start:stop].reset_index(drop=True)
        fast = exponential_moving_average(part, 12)
        slow = exponential_moving_average(part, 26)
        first_slow_value.append(start + int(slow.first_valid_index()))
        labels_by_row.iloc[start:stop] = detect_crossovers(fast, slow).to_numpy()
        allowed.iloc[start:stop] = (counts.iloc[start:stop] >= 78).to_numpy()
        assert labels_by_row.iloc[start] == ""                                   # no signal on a piece's first bar
    assert first_slow_value == [25, 40 + 25]                                     # EMA 26 starts again in the new piece
    assert not allowed.iloc[:40].any()                                           # the 40-bar piece never passes the warm-up
    assert allowed.iloc[40 + 77] and not allowed.iloc[40 + 76]                   # the next piece: 78th bar of its own
    assert not (labels_by_row.iloc[40:65] != "").any()                           # nothing while the new piece warms up
    naive = detect_crossovers(exponential_moving_average(close, 12), exponential_moving_average(close, 26))
    assert (naive.iloc[40:65] != "").any()                                       # running straight through the gap WOULD signal


def test_the_nan_reset_alone_is_not_enough_a_gap_does_not_make_the_emas_nan():
    view = gated_hourly(100 * 60, skip_hours=(50,))
    close = view.closes().reset_index(drop=True)
    fast, slow = exponential_moving_average(close, 12), exponential_moving_average(close, 26)
    assert fast.iloc[40:].notna().all() and slow.iloc[40:].notna().all()         # nothing tells the detector about the gap
    assert continuous_segments(view.bars["timestamp"], pd.Timedelta(hours=1)) == [(0, 50), (50, 99)]


# ---------------------------------------------------------------- warm-up behaviour at table level
def test_warm_up_crossovers_are_hidden_but_the_remembered_side_carries_through():
    view = gated_hourly(160 * 60)
    table = lesson.crossover_table(view)
    gap = table["gap"].to_numpy()
    assert (table["crossover"].iloc[:77] != "").any()                          # some crossovers happen during warm-up ...
    assert not table["warmup_complete"].iloc[:77].any()                         # ... and are flagged as educational only
    side = None
    for g in gap[:77]:                                                          # the side we hold when warm-up ends
        if not math.isnan(g) and g != 0:
            side = 1 if g > 0 else -1
    expected = [""] * 160
    for i in range(77, 160):
        g = gap[i]
        if g != 0 and (1 if g > 0 else -1) != side:
            expected[i] = BULLISH if g > 0 else BEARISH
        if g != 0:
            side = 1 if g > 0 else -1
    assert table["crossover"].iloc[77:].tolist() == expected[77:]
    assert any(expected[77:])                                                   # the check is not vacuous


# ---------------------------------------------------------------- boundaries
SOURCE = Path("src/research/crossover_detection.py")


def test_module_imports_no_network_trading_or_lesson_code():
    forbidden = {"alpaca", "requests", "urllib", "urllib3", "http", "socket", "ssl", "subprocess", "sqlite3"}
    for node in ast.walk(ast.parse(SOURCE.read_text())):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        for name in names:
            assert name.split(".")[0] not in forbidden, name
            assert not name.startswith("src."), f"detector must stay independent of project code: {name}"


def test_module_has_no_writing_or_trading_code():
    text = SOURCE.read_text()
    for token in ("to_csv(", "open(", "write_text(", "write_bytes(", "place_order", "submit_order", "TradingClient",
                  "stop_loss", "take_profit", "position_size", "pnl", "profit_factor", "equity"):
        assert token not in text, token


def test_the_lesson_uses_this_one_detector_and_these_constants():
    assert lesson.detect_crossovers is detection.detect_crossovers
    assert (lesson.BULLISH, lesson.BEARISH) == (BULLISH, BEARISH)
