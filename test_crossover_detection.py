"""Offline tests for the PROPOSED crossover logic. Invented numbers only. No data files, no network."""

import random

import pandas as pd
import pytest

from crossover_detection_proposal import BEARISH, BULLISH, detect_crossovers
from src.learning.ema_crossover_lesson import detect_crossovers as current_rule   # the existing literal rule

NAN = float("nan")


def labels(gaps):
    """Feed a list of gaps (fast minus slow) as fast = gap, slow = 0."""
    fast = pd.Series(gaps, dtype=float)
    return detect_crossovers(fast, pd.Series(0.0, index=fast.index)).tolist()


def current(gaps):
    fast = pd.Series(gaps, dtype=float)
    return current_rule(fast, pd.Series(0.0, index=fast.index)).tolist()


# ---------------------------------------------------------------- normal crossovers
def test_normal_bullish():
    assert labels([-2, -1, 1, 2]) == ["", "", BULLISH, ""]

def test_normal_bearish():
    assert labels([2, 1, -1, -2]) == ["", "", BEARISH, ""]

def test_staying_on_one_side_gives_nothing():
    assert labels([1, 2, 3, 1]) == ["", "", "", ""]
    assert labels([-1, -2, -3, -1]) == ["", "", "", ""]

def test_a_signal_needs_a_remembered_side_first_bar_never_signals():
    assert labels([5]) == [""]
    assert labels([5, 6]) == ["", ""]


# ---------------------------------------------------------------- reversals
def test_reversals_alternate():
    assert labels([-1, 1, -1, 1]) == ["", BULLISH, BEARISH, BULLISH]

def test_reversal_after_a_long_run():
    assert labels([1, 1, 1, -1, -1, -1, 1]) == ["", "", "", BEARISH, "", "", BULLISH]


# ---------------------------------------------------------------- exact-zero gaps
def test_cross_through_a_zero_signals_on_the_first_clear_bar_after_it():
    assert labels([-1, 0, 1]) == ["", "", BULLISH]
    assert labels([1, 0, -1]) == ["", "", BEARISH]

def test_touch_and_bounce_up_is_not_a_crossover():
    assert labels([1, 0, 1]) == ["", "", ""]          # the current rule wrongly says BULLISH here

def test_touch_and_bounce_down_is_not_a_crossover():
    assert labels([-1, 0, -1]) == ["", "", ""]        # the current rule wrongly says BEARISH here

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

def test_series_that_starts_with_zeros():
    assert labels([0, 0, 1]) == ["", "", ""]              # first clear side: remembered only
    assert labels([0, 0, 1, -1]) == ["", "", "", BEARISH]
    assert labels([0, 0, 0]) == ["", "", ""]              # all zeros: nothing, no crash

def test_zero_runs_between_several_reversals():
    assert labels([1, 0, -1, 0, 0, 1]) == ["", "", BEARISH, "", "", BULLISH]


# ---------------------------------------------------------------- unknown (NaN) data
def test_leading_unknown_values_are_the_warm_up_and_give_nothing():
    assert labels([NAN, NAN, 1, 1, -1]) == ["", "", "", "", BEARISH]

def test_no_signal_spans_a_hole_in_the_data():
    assert labels([1, NAN, -1]) == ["", "", ""]
    assert labels([1, NAN, 1, -1]) == ["", "", "", BEARISH]

def test_works_on_real_fast_and_slow_series_not_just_gaps():
    fast = pd.Series([99.0, 99.5, 100.5, 101.0, 100.0, 99.0])
    slow = pd.Series([100.0] * 6)
    assert detect_crossovers(fast, slow).tolist() == ["", "", BULLISH, "", "", BEARISH]


# ---------------------------------------------------------------- the "no duplicates" guarantee
def random_gaps(seed, length=60):
    rng = random.Random(seed)
    return [rng.choice([-2, -1, 0, 0, 1, 2]) for _ in range(length)]         # lots of exact zeros

@pytest.mark.parametrize("seed", range(200))
def test_signals_always_alternate_and_match_the_clear_side(seed):
    gaps = random_gaps(seed)
    found = [(i, label) for i, label in enumerate(labels(gaps)) if label]
    for (i, label), (j, nxt) in zip(found, found[1:]):
        assert label != nxt, "two signals of the same kind in a row"
    for i, label in found:
        assert gaps[i] != 0
        assert (label == BULLISH) == (gaps[i] > 0)

@pytest.mark.parametrize("seed", range(200))
def test_the_new_rule_only_removes_false_repeats_from_the_current_rule(seed):
    gaps = random_gaps(seed)
    new, old = labels(gaps), current(gaps)
    last_side = None
    for i, gap in enumerate(gaps):
        if new[i]:
            assert old[i] == new[i]                       # everything new reports, the old rule reported too
        if old[i] and not new[i]:
            assert last_side is None or last_side == (1 if gap > 0 else -1)   # a false repeat, or no side known yet
        if gap != 0:
            last_side = 1 if gap > 0 else -1

@pytest.mark.parametrize("seed", range(100))
def test_without_exact_zeros_the_new_rule_equals_the_current_rule(seed):
    rng = random.Random(seed)
    gaps = [rng.choice([-2.5, -1.1, -0.3, 0.3, 1.1, 2.5]) for _ in range(80)]
    assert labels(gaps) == current(gaps)                  # so our two-day real-data result cannot change

def test_the_current_rule_does_produce_false_signals_with_zeros():
    assert current([1, 0, 1]) == ["", "", BULLISH]        # documents the problem being fixed
    assert current([-1, 0, -1]) == ["", "", BEARISH]
    assert current([1, 0, 0, 1]) == ["", "", "", BULLISH]
    assert current([0, 1]) == ["", BULLISH]


# ---------------------------------------------------------------- no look-ahead
def test_later_bars_cannot_change_earlier_labels():
    gaps = random_gaps(7, 80)
    assert labels(gaps)[:50] == labels(gaps[:50])
