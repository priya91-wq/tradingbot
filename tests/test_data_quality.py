"""
Tests for src/data/data_quality.py.  Run from the project root with:  pytest -v

Valid-data tests use REAL bars copied from the earlier MCP test (tests/fixtures).
Malformed-data tests change one thing in those real bars to prove each check can
fire. The changed values are made up for testing and are not market data.
No internet and no API keys are needed.
"""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.data.data_quality import (
    DEFAULT_CONFIG, DataQualityError, QualityConfig, QuoteSnapshot, Status,
    ValidatedBars, check_quote_freshness, provisional_mask, require_valid_bars,
    validate_bars, validate_quote)

SNAPSHOT = json.loads((Path(__file__).parent / "fixtures" / "mcp_snapshot.json").read_text())
COLUMN_NAMES = {"t": "timestamp", "o": "open", "h": "high", "l": "low", "c": "close",
                "v": "volume", "n": "trade_count", "vw": "vwap"}


def utc(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


# "now" values used below. The newest real bar is 15:46 and it closes at 15:47:00.
ALL_SETTLED = utc("2026-11-23T15:49:00Z")      # 2 min after the last close: everything settled
JUST_AFTER = utc("2026-11-23T15:47:02Z")       # 2 s after the last close: newest bar is provisional


def real_bars(symbol="BTC/USD"):
    df = pd.DataFrame(SNAPSHOT["bars"][symbol]).rename(columns=COLUMN_NAMES)
    df = df.sort_values("timestamp").reset_index(drop=True)
    df.insert(0, "symbol", symbol)
    return df          # timestamps are strings ending in "Z", like the real feed


def real_quote(symbol="BTC/USD"):
    q = SNAPSHOT["quotes"][symbol]
    when = pd.Timestamp(q["t"]).to_pydatetime(warn=False)       # drop the nanoseconds Python cannot hold
    return QuoteSnapshot(symbol, when, q["bp"], q["ap"], q["bs"], q["as"])


def status_of(report, check):
    matches = [r.status for r in report.results if r.check == check]
    assert matches, f"no result named {check!r}; have {[r.check for r in report.results]}"
    return matches[0]


# ============================================================ valid data
@pytest.mark.parametrize("symbol", ["BTC/USD", "ETH/USD"])
def test_real_data_has_no_fail_or_warn(symbol):
    report = validate_bars(real_bars(symbol), symbol, now=ALL_SETTLED)
    assert report.worst <= Status.INFO, report.format()
    assert status_of(report, "Duplicate timestamps") == Status.PASS
    assert status_of(report, "UTC timestamps") == Status.PASS


def test_gate_returns_settled_bars_for_valid_data():
    v = require_valid_bars(real_bars(), "BTC/USD", now=ALL_SETTLED)
    assert isinstance(v, ValidatedBars)
    assert len(v.bars) == 20 and v.provisional_dropped == 0
    assert v.bars["timestamp"].is_monotonic_increasing


def test_zero_volume_bars_are_reported_but_never_rejected():
    df = real_bars("ETH/USD")
    zero = int((df["volume"] == 0).sum())
    assert zero >= 10                                           # real ETH data is mostly zero-volume
    v = require_valid_bars(df, "ETH/USD", now=ALL_SETTLED)
    assert status_of(v.report, "Zero-volume bars") == Status.INFO
    assert int((v.bars["volume"] == 0).sum()) == zero           # none were dropped


def test_zero_volume_warning_is_opt_in():
    cfg = replace(DEFAULT_CONFIG, zero_volume_warn_fraction=0.5)
    report = validate_bars(real_bars("ETH/USD"), "ETH/USD", cfg, now=ALL_SETTLED)
    assert status_of(report, "Zero-volume bars") == Status.WARN
    assert report.ok()                                          # a WARN does not reject by default


def test_csv_style_timestamps_with_offset_pass():
    df = real_bars()
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True).map(lambda t: t.isoformat())   # ...+00:00
    assert validate_bars(df, "BTC/USD", now=ALL_SETTLED).ok()


def test_checks_do_not_modify_the_callers_dataframe():
    df = real_bars()
    before = df.copy()
    validate_bars(df, "BTC/USD", now=ALL_SETTLED)
    pd.testing.assert_frame_equal(df, before)


# ============================================================ malformed data -> FAIL
def test_duplicate_timestamp_fails():
    df = pd.concat([real_bars(), real_bars().iloc[[3]]], ignore_index=True)
    assert status_of(validate_bars(df, "BTC/USD", now=ALL_SETTLED), "Duplicate timestamps") == Status.FAIL


def test_non_utc_offset_fails():
    df = real_bars()
    df.loc[0, "timestamp"] = "2026-11-23T10:27:00-05:00"
    assert status_of(validate_bars(df, "BTC/USD", now=ALL_SETTLED), "UTC timestamps") == Status.FAIL


def test_naive_timestamps_fail():
    df = real_bars()
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True).dt.tz_localize(None)
    assert status_of(validate_bars(df, "BTC/USD", now=ALL_SETTLED), "UTC timestamps") == Status.FAIL


def test_unparseable_timestamp_fails_and_stops_early():
    df = real_bars()
    df.loc[2, "timestamp"] = "not a time"
    report = validate_bars(df, "BTC/USD", now=ALL_SETTLED)
    assert report.worst == Status.FAIL
    with pytest.raises(DataQualityError):
        require_valid_bars(df, "BTC/USD", now=ALL_SETTLED)


def test_high_below_low_fails():
    df = real_bars()
    df.loc[5, "high"] = df.loc[5, "low"] - 10
    assert status_of(validate_bars(df, "BTC/USD", now=ALL_SETTLED), "OHLC consistency") == Status.FAIL


@pytest.mark.parametrize("bad", [0, -5])
def test_non_positive_price_fails(bad):
    df = real_bars()
    df.loc[2, "close"] = bad
    assert status_of(validate_bars(df, "BTC/USD", now=ALL_SETTLED), "Price sanity") == Status.FAIL


@pytest.mark.parametrize("bad", [np.nan, np.inf, "abc"])
def test_missing_or_non_numeric_value_fails(bad):
    df = real_bars()
    df["close"] = df["close"].astype(object)
    df.loc[4, "close"] = bad
    report = validate_bars(df, "BTC/USD", now=ALL_SETTLED)
    assert status_of(report, "Numeric values") == Status.FAIL


def test_negative_volume_fails():
    df = real_bars()
    df.loc[1, "volume"] = -1
    assert status_of(validate_bars(df, "BTC/USD", now=ALL_SETTLED), "Volume/trade counts") == Status.FAIL


def test_empty_data_fails():
    report = validate_bars(real_bars().iloc[0:0], "BTC/USD", now=ALL_SETTLED)
    assert report.worst == Status.FAIL


def test_missing_column_fails():
    df = real_bars().drop(columns=["vwap"])
    report = validate_bars(df, "BTC/USD", now=ALL_SETTLED)
    assert report.worst == Status.FAIL and "vwap" in report.format()


def test_wrong_symbol_rows_fail():
    report = validate_bars(real_bars("ETH/USD"), "BTC/USD", now=ALL_SETTLED)
    assert report.worst == Status.FAIL


def test_non_dataframe_is_a_programming_error():
    with pytest.raises(TypeError):
        validate_bars([1, 2, 3], "BTC/USD", now=ALL_SETTLED)


def test_naive_now_is_rejected():
    with pytest.raises(ValueError):
        validate_bars(real_bars(), "BTC/USD", now=datetime(2026, 11, 23, 15, 49))


# ============================================================ suspicious data -> WARN
def test_missing_bar_warns():
    df = real_bars().drop(index=7).reset_index(drop=True)
    assert status_of(validate_bars(df, "BTC/USD", now=ALL_SETTLED), "Missing bars") == Status.WARN


def test_big_move_warns():
    df = real_bars()
    df.loc[10:, ["open", "high", "low", "close", "vwap"]] *= 1.05
    assert status_of(validate_bars(df, "BTC/USD", now=ALL_SETTLED), "Big one-bar moves") == Status.WARN


def test_volume_trade_disagreement_warns():
    df = real_bars()
    df.loc[0, "volume"] = 0.5
    df.loc[0, "trade_count"] = 0
    assert status_of(validate_bars(df, "BTC/USD", now=ALL_SETTLED), "Volume/trade counts") == Status.WARN


def test_out_of_order_bars_warn_and_are_sorted():
    df = real_bars().iloc[::-1].reset_index(drop=True)
    v = require_valid_bars(df, "BTC/USD", now=ALL_SETTLED)
    assert status_of(v.report, "Ordering") == Status.WARN
    assert v.bars["timestamp"].is_monotonic_increasing


def test_strict_gate_rejects_warnings():
    df = real_bars().drop(index=7).reset_index(drop=True)
    require_valid_bars(df, "BTC/USD", now=ALL_SETTLED)                         # default: WARN allowed
    with pytest.raises(DataQualityError):
        require_valid_bars(df, "BTC/USD", now=ALL_SETTLED, reject_at=Status.WARN)


# ============================================================ staleness
def test_stale_bars_fail_closed():
    much_later = ALL_SETTLED + timedelta(minutes=30)
    report = validate_bars(real_bars(), "BTC/USD", now=much_later)
    assert status_of(report, "Bar freshness") == Status.FAIL
    with pytest.raises(DataQualityError) as err:
        require_valid_bars(real_bars(), "BTC/USD", now=much_later)
    assert "STALE" in str(err.value)
    assert err.value.report.worst == Status.FAIL                               # report travels with the error


def test_historical_mode_skips_freshness_openly():
    much_later = ALL_SETTLED + timedelta(days=3)
    report = validate_bars(real_bars(), "BTC/USD", now=much_later, require_fresh=False)
    assert status_of(report, "Bar freshness") == Status.INFO
    assert "skipped" in [r.message for r in report.results if r.check == "Bar freshness"][0]
    assert report.ok()


def test_future_bars_fail():
    too_early = utc("2026-11-23T15:00:00Z")
    assert status_of(validate_bars(real_bars(), "BTC/USD", now=too_early), "Bar freshness") == Status.FAIL


# ============================================================ provisional bars
def test_newest_bar_is_provisional_and_excluded():
    v = require_valid_bars(real_bars(), "BTC/USD", now=JUST_AFTER, require_fresh=True)
    assert v.provisional_dropped == 1
    assert len(v.bars) == 19
    assert v.bars["timestamp"].max() == pd.Timestamp("2026-11-23T15:45:00Z")
    assert status_of(v.report, "Provisional bars") == Status.INFO


def test_finalization_delay_is_configurable():
    ts = pd.to_datetime(real_bars()["timestamp"], utc=True)
    now = utc("2026-11-23T15:48:00Z")             # the 15:46 bar closed 60 s ago
    assert provisional_mask(ts, now, replace(DEFAULT_CONFIG, finalization_delay_seconds=0)).sum() == 0
    assert provisional_mask(ts, now, replace(DEFAULT_CONFIG, finalization_delay_seconds=60)).sum() == 0
    assert provisional_mask(ts, now, replace(DEFAULT_CONFIG, finalization_delay_seconds=120)).sum() == 1
    assert provisional_mask(ts, now, replace(DEFAULT_CONFIG, finalization_delay_seconds=600)).sum() == 9


def test_bar_that_is_still_forming_is_provisional():
    ts = pd.to_datetime(real_bars()["timestamp"], utc=True)
    now = utc("2026-11-23T15:46:30Z")             # the 15:46 bar has not closed yet
    mask = provisional_mask(ts, now, replace(DEFAULT_CONFIG, finalization_delay_seconds=0))
    assert bool(mask.iloc[-1]) and int(mask.sum()) == 1


def test_too_few_settled_bars_fails():
    df = real_bars().tail(1).reset_index(drop=True)
    with pytest.raises(DataQualityError):
        require_valid_bars(df, "BTC/USD", now=JUST_AFTER)            # its only bar is provisional


def test_bad_config_is_rejected():
    with pytest.raises(ValueError):
        QualityConfig(bar_interval_seconds=0)
    with pytest.raises(ValueError):
        QualityConfig(finalization_delay_seconds=-1)
    with pytest.raises(ValueError):
        QualityConfig(zero_volume_warn_fraction=2)


# ============================================================ quotes
def test_fresh_real_quote_passes_with_bars():
    v = require_valid_bars(real_bars(), "BTC/USD", quote=real_quote(), now=JUST_AFTER)
    assert status_of(v.report, "Quote freshness") == Status.PASS
    assert status_of(v.report, "Bar vs quote") == Status.PASS


def test_stale_quote_fails():
    report = validate_quote(real_quote(), now=real_quote().timestamp + timedelta(seconds=30))
    assert status_of(report, "Quote freshness") == Status.FAIL


def test_crossed_quote_fails():
    q = replace(real_quote(), bid_price=100.0, ask_price=99.0)
    results = check_quote_freshness(q, q.timestamp + timedelta(seconds=1))
    assert any(r.status == Status.FAIL and r.check == "Quote prices" for r in results)


def test_wide_spread_warns():
    q = replace(real_quote(), bid_price=60000.0, ask_price=62000.0)
    report = validate_quote(q, now=q.timestamp + timedelta(seconds=1))
    assert status_of(report, "Quote spread") == Status.WARN


def test_naive_quote_time_fails():
    q = replace(real_quote(), timestamp=datetime(2026, 11, 23, 15, 47, 0))
    assert validate_quote(q, now=JUST_AFTER).worst == Status.FAIL


def test_stale_quote_blocks_the_gate():
    q = real_quote()
    with pytest.raises(DataQualityError):
        require_valid_bars(real_bars(), "BTC/USD", quote=q, now=q.timestamp + timedelta(seconds=45),
                           config=replace(DEFAULT_CONFIG, max_bar_staleness_seconds=600))


# ============================================================ the gate itself
def test_validated_bars_cannot_be_built_directly():
    with pytest.raises(TypeError):
        ValidatedBars("BTC/USD", real_bars(), None, 0, ALL_SETTLED)


def test_failed_data_never_produces_validated_bars():
    df = real_bars()
    df.loc[5, "high"] = df.loc[5, "low"] - 10
    with pytest.raises(DataQualityError):
        require_valid_bars(df, "BTC/USD", now=ALL_SETTLED)


def test_report_format_lists_every_level_counts():
    text = validate_bars(real_bars(), "BTC/USD", now=ALL_SETTLED).format()
    assert "Summary:" in text and "FAIL=0" in text
