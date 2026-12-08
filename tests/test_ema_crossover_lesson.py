"""
Tests for Lesson 2 (EMA 12 / EMA 26 crossover lesson). No internet; all data is SYNTHETIC test data.
"""

import ast
import hashlib
import math
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from history_helpers import NOW, UTC
from src.data.data_quality import DEFAULT_CONFIG, require_valid_bars
from src.history.config import HistoryConfig
from src.history.loader import load_bars
from src.history.store import write_day
from src.learning import ema_crossover_lesson as lesson
from src.learning import moving_averages
from src.learning.ema_crossover_lesson import (BEARISH, BULLISH, crossover_table, detect_crossovers, summarize,
                                               warmup_bars_for, worked_example)
from src.research_views import bar_views
from src.research_views.bar_views import hourly_view, marked_view

START = datetime(2026, 11, 1, tzinfo=UTC)       # early enough that every synthetic bar is long finished (NOW is 24 Nov)


def wave_minutes(minutes, start=START, trade_every=3, amplitude=20.0, period_minutes=1100.0, base=1000.0):
    """Smooth synthetic 1-minute bars (a sine wave, so the fast and slow EMA really cross)."""
    rows = []
    for m in range(minutes):
        p = base + amplitude * math.sin(2 * math.pi * m / period_minutes)
        has = (m % trade_every == 0)
        rows.append({"timestamp": start + timedelta(minutes=m), "open": p, "high": p + 0.3, "low": p - 0.3,
                     "close": p + 0.05, "volume": 1.0 if has else 0.0, "trade_count": 2 if has else 0, "vwap": p})
    return pd.DataFrame(rows)


def gated(df, symbol="BTC/USD"):
    return require_valid_bars(df, symbol, DEFAULT_CONFIG, now=NOW, require_fresh=False)


def hourly(hours=120, **kw):
    return hourly_view(gated(wave_minutes(hours * 60, **kw)))


# ============================================================ the worked example
def test_worked_example_numbers():
    ex = worked_example()
    assert ex["fast_alpha"] == pytest.approx(2 / 13) and ex["slow_alpha"] == pytest.approx(2 / 27)
    assert ex["new_fast"] == pytest.approx(100.5308, abs=1e-3)
    assert ex["new_slow"] == pytest.approx(100.2963, abs=1e-3)
    assert ex["previous_gap"] == pytest.approx(-0.10) and ex["new_gap"] == pytest.approx(0.2345, abs=1e-3)
    assert ex["bullish"] is True


def test_existing_ema_obeys_the_recurrence_the_example_uses():
    prices = pd.Series([10.0, 11.0, 13.0, 12.0, 15.0, 14.0, 16.0, 18.0])
    ema = moving_averages.exponential_moving_average(prices, 3)
    alpha = 2 / 4
    for t in range(3, len(prices)):                   # first values are warm-up (NaN) for period 3
        assert ema.iloc[t] == pytest.approx(alpha * prices.iloc[t] + (1 - alpha) * ema.iloc[t - 1])


# ============================================================ the crossover rule
def labels(fast, slow):
    return detect_crossovers(pd.Series(fast, dtype=float), pd.Series(slow, dtype=float)).tolist()


def test_bullish_and_bearish_crossovers():
    assert labels([1, 1, 3, 3, 1], [2, 2, 2, 2, 2]) == ["", "", BULLISH, "", BEARISH]


def test_staying_on_one_side_is_no_crossover():
    assert labels([3, 3, 4, 5], [1, 1, 1, 1]) == ["", "", "", ""]
    assert labels([1, 1, 0, 0], [2, 2, 2, 2]) == ["", "", "", ""]


def test_equal_values_follow_the_written_rule_exactly():
    # Rule updated 2026-11-25: exactly equal lines are a touch, not a side. The first clear side only starts
    # the memory, so these start-up cases no longer signal. (They used to give BULLISH / BEARISH.)
    assert labels([2, 3], [2, 2]) == ["", ""]               # starts equal, first clear side: no signal
    assert labels([2, 1], [2, 2]) == ["", ""]
    assert labels([1, 2, 3], [2, 2, 2]) == ["", "", BULLISH]    # clearly below, equal, clearly above: ONE signal, after the touch
    assert labels([2, 2], [2, 2]) == ["", ""]               # staying equal is nothing


def test_empty_values_never_make_a_crossover():
    nan = float("nan")
    assert labels([nan, 3, 1], [nan, nan, 2]) == ["", "", ""]      # slow EMA not available yet
    assert labels([nan, 1, 3], [nan, 2, 2]) == ["", "", BULLISH]


def test_first_bar_is_never_a_crossover():
    assert labels([5], [1])[0] == ""


# ============================================================ the table
def test_table_columns_timing_and_warm_up():
    view = hourly(120)
    table = crossover_table(view)
    assert len(table) == 120
    assert list(table.columns) == ["bar_start", "signal_time", "close", "ema_fast", "ema_slow", "gap",
                                   "trade_minutes", "bars_so_far", "warmup_complete", "crossover"]
    assert (table["signal_time"] - table["bar_start"] == pd.Timedelta(hours=1)).all()
    assert table["ema_fast"].iloc[:11].isna().all() and table["ema_fast"].iloc[11:].notna().all()      # first EMA 12: bar 12
    assert table["ema_slow"].iloc[:25].isna().all() and table["ema_slow"].iloc[25:].notna().all()      # first EMA 26: bar 26
    assert warmup_bars_for() == 78
    assert (~table["warmup_complete"].iloc[:77]).all() and table["warmup_complete"].iloc[77:].all()
    assert table["bars_so_far"].tolist() == list(range(1, 121))


def test_table_uses_the_existing_ema_function_and_the_hourly_closes():
    view = hourly(100)
    table = crossover_table(view)
    close = view.closes()
    pd.testing.assert_series_equal(table["ema_fast"].reset_index(drop=True),
                                   moving_averages.exponential_moving_average(close, 12).reset_index(drop=True),
                                   check_names=False)
    pd.testing.assert_series_equal(table["ema_slow"].reset_index(drop=True),
                                   moving_averages.exponential_moving_average(close, 26).reset_index(drop=True),
                                   check_names=False)
    assert table["close"].tolist() == close.tolist()
    assert table["trade_minutes"].tolist() == view.bars["trade_minutes"].tolist()
    assert (table["gap"].dropna() == (table["ema_fast"] - table["ema_slow"]).dropna()).all()


def test_crossovers_match_an_independent_hand_loop_and_alternate():
    table = crossover_table(hourly(160))
    gap = table["gap"].tolist()
    expected = [""] * len(gap)
    for i in range(1, len(gap)):
        if math.isnan(gap[i]) or math.isnan(gap[i - 1]):
            continue
        if gap[i - 1] <= 0 < gap[i]:
            expected[i] = BULLISH
        elif gap[i - 1] >= 0 > gap[i]:
            expected[i] = BEARISH
    assert table["crossover"].tolist() == expected
    found = [c for c in expected if c]
    assert len(found) >= 3                                    # the sine wave really does cross
    assert all(a != b for a, b in zip(found, found[1:]))      # alternate on this smooth data
    assert table.loc[table["crossover"] != "", "ema_slow"].notna().all()
    first = table.index[table["crossover"] != ""][0]
    assert first >= 26                                        # earliest possible: the 27th bar (index 26)


def test_no_look_ahead_later_bars_do_not_change_earlier_rows():
    short = crossover_table(hourly(70))
    long_ = crossover_table(hourly(150))
    pd.testing.assert_frame_equal(short.drop(columns=["warmup_complete", "bars_so_far"]),
                                  long_.iloc[:70].drop(columns=["warmup_complete", "bars_so_far"]).reset_index(drop=True))


def test_summary_counts_and_the_warm_up_label():
    table = crossover_table(hourly(48))
    info = summarize(table)
    assert info["bars"] == 48 and info["warmup_bars_needed"] == 78 and info["warmup_complete_bars"] == 0
    assert info["comparisons_possible"] == 22                                  # bars 27..48
    assert info["bullish"] + info["bearish"] == len(info["crossovers"])
    assert info["crossovers_after_warmup"] == 0                                # two days can never pass the warm-up


def test_a_missing_hour_is_refused():
    view = hourly(60)
    holed = replace(view, bars=view.bars.drop(index=30).reset_index(drop=True))
    with pytest.raises(ValueError, match="hour is missing"):
        crossover_table(holed)


def test_only_the_hourly_view_is_accepted_and_periods_are_checked():
    with pytest.raises(ValueError, match="hourly view"):
        crossover_table(marked_view(gated(wave_minutes(300))))
    with pytest.raises(ValueError, match="smaller"):
        crossover_table(hourly(40), fast_period=26, slow_period=12)


# ============================================================ command line on a real (synthetic) store
def sha_tree(root: Path):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def store(tmp_path):
    cfg = HistoryConfig(root=tmp_path / "history")
    for symbol, base in (("BTC/USD", 60000.0), ("ETH/USD", 1700.0)):
        for day in (date(2026, 11, 22), date(2026, 11, 23)):
            start = datetime(day.year, day.month, day.day, tzinfo=UTC)
            df = wave_minutes(1440, start=start, base=base, amplitude=base * 0.01, period_minutes=1100.0)
            write_day(cfg, symbol, day, df, now=NOW, gate_counts={"FAIL": 0}, gate_warnings=[])
    return cfg


def run(argv, store, **kw):
    return lesson.main(argv + ["--root", str(store.root)], now=NOW, **kw)


def test_command_line_prints_both_symbols_and_writes_nothing(store, capsys):
    before = sha_tree(store.root)
    code = run(["--symbol", "BTC/USD", "ETH/USD", "--start", "2026-11-22", "--end", "2026-11-23"], store)
    out = capsys.readouterr().out
    assert code == 0
    assert "BTC/USD: EMA 12 vs EMA 26" in out and "ETH/USD: EMA 12 vs EMA 26" in out
    assert "Hourly bars: 48" in out and "78" in out
    assert "educational only" in out and "No backtest was run" in out and "not a trading signal" in out
    assert "Crossovers after the warm-up was complete: 0" in out
    assert sha_tree(store.root) == before


def test_every_crossover_line_carries_the_warm_up_star(store, capsys):
    run(["--symbol", "BTC/USD", "--start", "2026-11-22", "--end", "2026-11-23"], store)
    out = capsys.readouterr().out
    for line in out.splitlines():
        if line.strip().startswith(("BULLISH", "BEARISH")):
            assert "* educational only: warm-up incomplete" in line
        if (BULLISH + "*") in line or (BEARISH + "*") in line:
            assert line.rstrip().endswith("*")


def test_all_rows_option_shows_the_early_rows(store, capsys):
    run(["--start", "2026-11-22", "--end", "2026-11-23", "--all-rows"], store)
    all_rows = capsys.readouterr().out
    run(["--start", "2026-11-22", "--end", "2026-11-23"], store)
    default = capsys.readouterr().out
    assert len(all_rows.splitlines()) > len(default.splitlines()) + 20
    assert "11-22 00:00" in all_rows and "11-22 00:00" not in default


def test_command_line_toy_and_errors(store, capsys):
    assert lesson.main(["--toy"]) == 0
    assert "BULLISH crossover" in capsys.readouterr().out
    assert run(["--start", "2026-11-22", "--end", "2026-11-25"], store) == 2
    assert "Stopped" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        lesson.main(["--symbol", "BTC/USD"])


# ============================================================ boundaries
SOURCE = Path("src/learning/ema_crossover_lesson.py")


def test_lesson_imports_no_network_or_trading_code():
    forbidden = {"alpaca", "requests", "urllib", "urllib3", "http", "socket", "ssl", "subprocess", "sqlite3"}
    for node in ast.walk(ast.parse(SOURCE.read_text())):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        for name in names:
            assert name.split(".")[0] not in forbidden, name
            assert "execution" not in name and "strategy" not in name, name


def test_lesson_has_no_trading_or_writing_code():
    text = SOURCE.read_text()
    for token in ("to_csv(", "open(", "write_text(", "write_bytes(", "place_order", "submit_order", "TradingClient",
                  "stop_loss", "take_profit", "position_size", "pnl", "profit_factor", "equity"):
        assert token not in text, token


def test_existing_code_is_reused_unchanged():
    assert lesson.exponential_moving_average is moving_averages.exponential_moving_average
    assert lesson.hourly_view is bar_views.hourly_view
    assert (lesson.FAST_PERIOD, lesson.SLOW_PERIOD, warmup_bars_for()) == (12, 26, 78)
