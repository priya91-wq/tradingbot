"""
Offline tests (no internet, no API keys). Run with:  pytest -v

Part 1 feeds the REAL data copied from the MCP test through the same SDK
parsing code that live responses use, then through our validators.
Part 2 feeds deliberately BROKEN, made-up data to prove each check can fail.
The made-up data is for testing only and is not market data.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
from alpaca.data.models.bars import BarSet
from alpaca.data.models.quotes import Quote

import fetch_crypto_data as fetch
import validate_crypto_data as val

SNAPSHOT = json.loads((Path(__file__).parent / "mcp_snapshot.json").read_text())


def frame_for(symbol):
    """Build the same DataFrame fetch_crypto_data.py would produce, from the MCP snapshot."""
    bar_set = BarSet(raw_data={symbol: SNAPSHOT["bars"][symbol]})
    return fetch.bars_to_frame(bar_set, symbol)


def validated(df):
    df = df.copy()
    df["timestamp_raw"] = df["timestamp"]
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    return df


def levels(results):
    return {r.check: r.level for r in results}


# ---------------------------------------------------------------- Part 1: real data
@pytest.mark.parametrize("symbol", ["BTC/USD", "ETH/USD"])
def test_real_mcp_data_passes_and_matches(symbol):
    df = validated(frame_for(symbol))
    assert len(df) == 20
    results = val.run_checks(df) + val.compare_with_mcp(df, symbol, SNAPSHOT["bars"][symbol])
    assert not [r for r in results if r.level == "FAIL"], results
    lv = levels(results)
    assert lv["Python vs MCP values"] == "PASS"
    assert lv["Duplicate timestamps"] == "PASS"
    assert lv["UTC timestamps"] == "PASS"


def test_quote_conversion():
    raw = SNAPSHOT["quotes"]["BTC/USD"]
    quotes = {"BTC/USD": Quote("BTC/USD", raw)}
    out = fetch.quotes_to_frame(quotes, datetime(2026, 11, 23, 15, 47, tzinfo=timezone.utc))
    row = out.iloc[0]
    assert row["bid_price"] == pytest.approx(62631.234)
    assert row["ask_price"] == pytest.approx(62647.74)
    assert row["spread"] == pytest.approx(16.506)
    assert row["quote_time_utc"].endswith("+00:00")


# ---------------------------------------------------------------- Part 2: broken data
def good_frame():
    return validated(frame_for("BTC/USD"))


def test_detects_duplicate_timestamp():
    df = good_frame()
    df = pd.concat([df, df.iloc[[3]]], ignore_index=True)
    assert levels(val.run_checks(df))["Duplicate timestamps"] == "FAIL"


def test_detects_missing_minute():
    df = good_frame().drop(index=7)
    assert levels(val.run_checks(df))["Missing timestamps"] == "WARN"


def test_detects_broken_ohlc():
    df = good_frame()
    df.loc[5, "high"] = df.loc[5, "low"] - 10     # high below low is impossible
    assert levels(val.run_checks(df))["OHLC consistency"] == "FAIL"


def test_detects_bad_prices():
    df = good_frame()
    df.loc[2, "close"] = 0
    assert levels(val.run_checks(df))["Price values"] == "FAIL"


def test_detects_non_utc_timestamp():
    df = good_frame()
    df.loc[0, "timestamp_raw"] = "2026-11-23T10:27:00-05:00"
    assert levels(val.run_checks(df))["UTC timestamps"] == "FAIL"


def test_detects_big_move():
    df = good_frame()
    df.loc[10, "close"] = df.loc[10, "close"] * 1.05
    assert levels(val.run_checks(df))["Big one-minute moves"] == "WARN"


RETRIEVED = SNAPSHOT["retrieved_at_utc"]


def test_detects_mcp_mismatch_in_settled_bar():
    df = good_frame()
    df.loc[4, "close"] = df.loc[4, "close"] + 1          # an old, settled bar
    results = val.compare_with_mcp(df, "BTC/USD", SNAPSHOT["bars"]["BTC/USD"], RETRIEVED)
    assert levels(results)["Python vs MCP values"] == "FAIL"


def test_revision_of_newest_bar_is_warning_not_failure():
    """The real case we met: MCP captured the 15:46 bar at 15:47:00; later its close became 62630.16."""
    df = good_frame()
    df.loc[df["timestamp"] == pd.Timestamp("2026-11-23T15:46:00Z"), "close"] = 62630.16
    results = val.compare_with_mcp(df, "BTC/USD", SNAPSHOT["bars"]["BTC/USD"], RETRIEVED)
    lv = levels(results)
    assert lv["Python vs MCP values"] == "PASS"
    assert lv["Provisional bar revised"] == "WARN"


def test_quote_check_skipped_when_quote_is_much_newer_than_bars():
    df = good_frame()
    quote = pd.Series({"quote_time_utc": "2026-11-23T16:06:13+00:00",
                       "bid_price": 62592.21, "ask_price": 62617.0})
    assert levels(val.run_checks(df, quote))["Last close vs quote midpoint"] == "INFO"


def test_zero_volume_is_info_not_failure():
    df = good_frame()
    lv = levels(val.run_checks(df))
    assert lv["Zero-volume bars"] == "INFO"
    assert lv["Zero-trade bars"] == "INFO"
