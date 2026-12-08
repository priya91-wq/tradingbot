"""
Tests for Lesson 1 (SMA and EMA). No internet, no keys, no trading.

The expected numbers in the small tests were worked out by hand so you can follow along:
    prices 1,2,3,4,5 with period 3
    SMA: (1+2+3)/3=2, (2+3+4)/3=3, (3+4+5)/3=4
    EMA: alpha = 2/(3+1) = 0.5
         e1=1, e2=0.5*2+0.5*1=1.5, e3=0.5*3+0.5*1.5=2.25, e4=3.125, e5=4.0625
"""

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.data.data_quality import DEFAULT_CONFIG, DataQualityError
from src.learning import demo_moving_averages
from src.learning.moving_averages import (DEFAULT_SAMPLE_PATH, build_average_table, closing_prices,
                                          describe_position, exponential_moving_average,
                                          exponential_moving_average_by_hand, load_historical_btc_bars,
                                          simple_moving_average)

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / DEFAULT_SAMPLE_PATH


def series(values):
    return pd.Series(values, index=pd.date_range("2026-01-01", periods=len(values), freq="h", tz="UTC"),
                     dtype=float)


# ============================================================ the arithmetic, by hand
def test_sma_matches_hand_calculation():
    result = simple_moving_average(series([1, 2, 3, 4, 5]), 3)
    assert result.isna().tolist() == [True, True, False, False, False]
    assert result.dropna().tolist() == [2.0, 3.0, 4.0]


def test_ema_matches_hand_calculation():
    result = exponential_moving_average(series([1, 2, 3, 4, 5]), 3)
    assert result.isna().tolist() == [True, True, False, False, False]
    assert result.dropna().tolist() == pytest.approx([2.25, 3.125, 4.0625])


def test_loop_version_agrees_with_pandas_version():
    prices = series(np.random.default_rng(1).normal(100, 5, 60))
    for period in (1, 3, 10, 20):
        pd.testing.assert_series_equal(exponential_moving_average(prices, period),
                                       exponential_moving_average_by_hand(prices, period))


def test_period_one_is_just_the_price():
    prices = series([5, 7, 6])
    assert simple_moving_average(prices, 1).tolist() == [5, 7, 6]
    assert exponential_moving_average(prices, 1).tolist() == [5, 7, 6]


def test_constant_prices_give_constant_averages():
    prices = series([42.0] * 30)
    assert simple_moving_average(prices, 10).dropna().eq(42.0).all()
    assert exponential_moving_average(prices, 10).dropna().apply(lambda v: math.isclose(v, 42.0)).all()


def test_ema_reacts_faster_than_sma_after_a_jump():
    prices = series([10] * 5 + [20] * 5)
    sma, ema = simple_moving_average(prices, 5), exponential_moving_average(prices, 5)
    assert sma.iloc[5] == pytest.approx(12.0)
    assert ema.iloc[5] == pytest.approx(13 + 1 / 3)
    assert ema.iloc[5] > sma.iloc[5]


def test_both_averages_lag_behind_a_jump():
    prices = series([10] * 5 + [20] * 5)
    assert simple_moving_average(prices, 5).iloc[5] < 20
    assert exponential_moving_average(prices, 5).iloc[5] < 20


def test_average_stays_between_lowest_and_highest_price_in_the_data():
    prices = series(np.random.default_rng(2).normal(100, 5, 80))
    for avg in (simple_moving_average(prices, 10), exponential_moving_average(prices, 10)):
        assert avg.dropna().between(prices.min(), prices.max()).all()


# ============================================================ warm-up and inputs
def test_warm_up_length_is_period_minus_one():
    prices = series(range(1, 41))
    for period in (10, 20):
        assert simple_moving_average(prices, period).isna().sum() == period - 1
        assert exponential_moving_average(prices, period).isna().sum() == period - 1


def test_period_longer_than_data_gives_all_empty_not_a_crash():
    assert simple_moving_average(series([1, 2, 3]), 10).isna().all()
    assert exponential_moving_average(series([1, 2, 3]), 10).isna().all()


@pytest.mark.parametrize("bad_period", [0, -3, 2.5, "10", True, None])
def test_bad_period_is_rejected(bad_period):
    with pytest.raises((ValueError, TypeError)):
        simple_moving_average(series([1, 2, 3]), bad_period)
    with pytest.raises((ValueError, TypeError)):
        exponential_moving_average(series([1, 2, 3]), bad_period)


def test_missing_or_infinite_prices_are_rejected_not_hidden():
    with pytest.raises(ValueError):
        simple_moving_average(series([1, np.nan, 3]), 2)
    with pytest.raises(ValueError):
        exponential_moving_average(series([1, np.inf, 3]), 2)


def test_input_must_be_a_series():
    with pytest.raises(TypeError):
        simple_moving_average([1, 2, 3], 2)


def test_functions_do_not_change_the_input():
    prices = series([3, 1, 4, 1, 5, 9, 2, 6])
    before = prices.copy()
    simple_moving_average(prices, 3)
    exponential_moving_average(prices, 3)
    pd.testing.assert_series_equal(prices, before)


# ============================================================ no peeking at the future
def test_changing_the_last_price_never_changes_earlier_values():
    prices = series(np.random.default_rng(3).normal(100, 5, 50))
    changed = prices.copy()
    changed.iloc[-1] += 1000
    for fn in (simple_moving_average, exponential_moving_average):
        before, after = fn(prices, 10), fn(changed, 10)
        pd.testing.assert_series_equal(before.iloc[:-1], after.iloc[:-1])
        assert before.iloc[-1] != after.iloc[-1]          # only the final value reacts


def test_value_does_not_depend_on_how_much_future_data_exists():
    prices = series(np.random.default_rng(4).normal(100, 5, 50))
    for fn in (simple_moving_average, exponential_moving_average):
        full, truncated = fn(prices, 10), fn(prices.iloc[:30], 10)
        pd.testing.assert_series_equal(full.iloc[:30], truncated)


# ============================================================ the table and wording
def test_table_has_expected_columns_and_alignment():
    prices = series(np.random.default_rng(5).normal(100, 5, 40))
    table = build_average_table(prices, periods=(10, 20))
    assert list(table.columns) == ["close", "sma_10", "ema_10", "close_vs_sma_10_pct",
                                   "sma_20", "ema_20", "close_vs_sma_20_pct"]
    assert table.index.equals(prices.index)
    last = table.iloc[-1]
    assert last["close_vs_sma_10_pct"] == pytest.approx((last["close"] / last["sma_10"] - 1) * 100)


def test_describe_position_words():
    assert describe_position(10, 9) == "above"
    assert describe_position(8, 9) == "below"
    assert describe_position(9, 9) == "equal to"
    assert describe_position(9, float("nan")) == "not enough history yet"


# ============================================================ real saved BTC/USD data, via the gate
def test_sample_file_loads_through_the_data_quality_gate():
    validated = load_historical_btc_bars(SAMPLE)
    assert validated.symbol == "BTC/USD"
    assert len(validated.bars) == 121 and validated.provisional_dropped == 0
    assert validated.report.counts()["FAIL"] == 0
    assert DEFAULT_CONFIG.finalization_delay_seconds == 60.0       # lesson did not touch the real setting


def test_sample_prices_are_hourly_utc_and_sorted():
    prices = closing_prices(load_historical_btc_bars(SAMPLE))
    assert str(prices.index.tz) == "UTC"
    assert prices.index.is_monotonic_increasing and prices.index.is_unique
    assert (prices.index.to_series().diff().dropna() == pd.Timedelta(hours=1)).all()
    assert (prices > 0).all()


def test_real_data_values_match_independent_calculation():
    prices = closing_prices(load_historical_btc_bars(SAMPLE))
    table = build_average_table(prices)
    assert table["sma_10"].iloc[-1] == pytest.approx(prices.iloc[-10:].mean())
    assert table["sma_20"].iloc[-1] == pytest.approx(prices.iloc[-20:].mean())
    assert table["sma_20"].isna().sum() == 19
    pd.testing.assert_series_equal(table["ema_20"], exponential_moving_average_by_hand(prices, 20))


def test_loader_refuses_other_symbols():
    with pytest.raises(ValueError, match="BTC/USD"):
        load_historical_btc_bars(SAMPLE, symbol="ETH/USD")


def test_loader_stops_on_broken_data(tmp_path):
    good = pd.read_csv(SAMPLE)
    duplicated = pd.concat([good, good.iloc[[5]]], ignore_index=True)
    duplicated.to_csv(tmp_path / "dup.csv", index=False)
    with pytest.raises(DataQualityError):
        load_historical_btc_bars(tmp_path / "dup.csv")

    no_utc = good.copy()
    no_utc["timestamp"] = no_utc["timestamp"].str.replace("Z", "", regex=False)
    no_utc.to_csv(tmp_path / "no_utc.csv", index=False)
    with pytest.raises(DataQualityError):
        load_historical_btc_bars(tmp_path / "no_utc.csv")

    broken_prices = good.copy()
    broken_prices.loc[10, "high"] = broken_prices.loc[10, "low"] - 1          # high below low
    broken_prices.to_csv(tmp_path / "ohlc.csv", index=False)
    with pytest.raises(DataQualityError):
        load_historical_btc_bars(tmp_path / "ohlc.csv")


def test_loader_rejects_an_empty_file(tmp_path):
    pd.read_csv(SAMPLE).iloc[0:0].to_csv(tmp_path / "empty.csv", index=False)
    with pytest.raises(ValueError):
        load_historical_btc_bars(tmp_path / "empty.csv")


# ============================================================ the demo and the safety promises
def test_demo_runs_and_says_it_is_not_a_signal(capsys):
    assert demo_moving_averages.main(["--rows", "5"]) == 0
    text = capsys.readouterr().out
    assert "NOT a buy or sell signal" in text and "PART 3" in text and "Data-quality gate" in text


def test_demo_reports_a_missing_file_politely(capsys):
    assert demo_moving_averages.main(["--csv", "does_not_exist.csv"]) == 2
    assert "Cannot find" in capsys.readouterr().out


def test_lesson_code_has_no_trading_or_network_code():
    """The lesson must stay educational: no broker, no orders, no internet, no secrets."""
    banned_imports = ("alpaca", "requests", "urllib", "socket", "http.client")
    banned_text = ("TradingClient", "submit_order", "place_order", "APCA_", "api_key", "os.environ")
    files = list((ROOT / "src/learning").glob("*.py"))
    assert len(files) >= 3                                   # __init__, moving_averages, demo
    for path in files:
        text = path.read_text()
        import_lines = [ln for ln in text.splitlines() if ln.startswith(("import ", "from "))]
        for word in banned_imports:
            assert not any(word in ln for ln in import_lines), f"{path.name} imports {word}"
        for word in banned_text:
            assert word not in text, f"{path.name} contains {word}"
