"""
validate_crypto_data.py  --  checks the CSV files written by fetch_crypto_data.py.

It only READS files on your computer. It makes no network calls at all.

Each check returns a Result with one of four levels:
    PASS  the check found nothing unusual
    INFO  worth knowing, but NOT an error (zero-volume bars are reported here)
    WARN  looks unusual; a human should look at it
    FAIL  the data is internally impossible or inconsistent; do not trust it

Run examples
    python validate_crypto_data.py
    python validate_crypto_data.py --compare-mcp mcp_snapshot.json   # after fetch --replay-mcp
"""

import argparse
import json
import math
import sys
from collections import namedtuple
from pathlib import Path

import pandas as pd

Result = namedtuple("Result", ["level", "check", "message"])

BIG_MOVE_PCT = 1.0        # a close-to-close move above this % in one minute is flagged
QUOTE_GAP_PCT = 1.0       # last bar close vs current quote midpoint, flagged above this %
EPS = 1e-9                # tiny tolerance for floating-point comparisons


# ------------------------------------------------------------------ loading
def load_bars(path):
    """Read bars.csv. We keep the raw timestamp text so we can check it is really UTC."""
    df = pd.read_csv(path, dtype={"timestamp": str})
    df["timestamp_raw"] = df["timestamp"]
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    return df


# ------------------------------------------------------------------ the checks
def check_timestamps_utc(df):
    raw = df["timestamp_raw"]
    not_utc = raw[~raw.str.endswith(("+00:00", "Z"))]
    off_minute = df[(df["timestamp"].dt.second != 0) | (df["timestamp"].dt.microsecond != 0)]
    results = []
    if len(not_utc):
        results.append(Result("FAIL", "UTC timestamps",
                              f"{len(not_utc)} timestamps do not carry a UTC offset, e.g. {not_utc.iloc[0]}"))
    else:
        results.append(Result("PASS", "UTC timestamps", "all timestamps end in +00:00 or Z (UTC)"))
    if len(off_minute):
        results.append(Result("WARN", "Minute alignment",
                              f"{len(off_minute)} bars do not start exactly on a minute boundary"))
    else:
        results.append(Result("PASS", "Minute alignment", "every bar starts exactly on a minute (seconds = 0)"))
    return results


def check_duplicates(df):
    dupes = df[df["timestamp"].duplicated(keep=False)]
    if len(dupes):
        return [Result("FAIL", "Duplicate timestamps",
                       f"{dupes['timestamp'].nunique()} timestamps appear more than once")]
    return [Result("PASS", "Duplicate timestamps", "none")]


def check_missing(df):
    expected = pd.date_range(df["timestamp"].min(), df["timestamp"].max(), freq="1min", tz="UTC")
    missing = expected.difference(pd.DatetimeIndex(df["timestamp"]))
    if len(missing):
        shown = ", ".join(t.strftime("%H:%M") for t in missing[:10])
        return [Result("WARN", "Missing timestamps",
                       f"{len(missing)} minute(s) absent between first and last bar: {shown}")]
    return [Result("PASS", "Missing timestamps",
                   f"all {len(expected)} minutes between first and last bar are present")]


def check_zero_volume_and_trades(df):
    n = len(df)
    zero_vol = int((df["volume"] == 0).sum())
    zero_trd = int((df["trade_count"] == 0).sum())
    mismatch = int(((df["volume"] == 0) != (df["trade_count"] == 0)).sum())
    results = [Result("INFO", "Zero-volume bars", f"{zero_vol} of {n} ({zero_vol / n:.0%})"),
               Result("INFO", "Zero-trade bars", f"{zero_trd} of {n} ({zero_trd / n:.0%})")]
    if mismatch:
        results.append(Result("WARN", "Volume vs trade count",
                              f"{mismatch} bar(s) have volume>0 with 0 trades, or 0 volume with trades>0"))
    else:
        results.append(Result("PASS", "Volume vs trade count",
                              "volume is 0 exactly when trade_count is 0 (consistent)"))
    return results


def check_prices(df):
    cols = ["open", "high", "low", "close", "vwap"]
    results = []
    bad = df[cols].isna().any(axis=1).sum()
    nonpos = (df[cols] <= 0).any(axis=1).sum()
    if bad or nonpos:
        results.append(Result("FAIL", "Price values",
                              f"{bad} bar(s) with missing prices, {nonpos} with prices <= 0"))
    else:
        results.append(Result("PASS", "Price values", "no missing, zero or negative prices"))
    ordered = df.sort_values("timestamp")
    moves = ordered["close"].pct_change().abs() * 100
    big = ordered[moves > BIG_MOVE_PCT]
    if len(big):
        results.append(Result("WARN", "Big one-minute moves",
                              f"{len(big)} bar(s) moved more than {BIG_MOVE_PCT}% vs the previous close"))
    else:
        results.append(Result("PASS", "Big one-minute moves",
                              f"largest close-to-close move is {moves.max():.3f}% (limit {BIG_MOVE_PCT}%)"))
    return results


def check_ohlc(df):
    tol = df["close"].abs() * EPS
    high_bad = df["high"] < df[["open", "close", "low"]].max(axis=1) - tol
    low_bad = df["low"] > df[["open", "close", "high"]].min(axis=1) + tol
    vwap_bad = (df["vwap"] < df["low"] - tol) | (df["vwap"] > df["high"] + tol)
    results = []
    if high_bad.any() or low_bad.any():
        results.append(Result("FAIL", "OHLC consistency",
                              f"{int(high_bad.sum())} bar(s) with high below open/close/low, "
                              f"{int(low_bad.sum())} with low above open/close/high"))
    else:
        results.append(Result("PASS", "OHLC consistency",
                              "high >= open, close, low and low <= open, close, high in every bar"))
    if vwap_bad.any():
        results.append(Result("WARN", "VWAP inside range", f"{int(vwap_bad.sum())} bar(s) have vwap outside low..high"))
    else:
        results.append(Result("PASS", "VWAP inside range", "vwap lies between low and high in every bar"))
    return results


def check_open_vs_previous_close(df):
    ordered = df.sort_values("timestamp")
    gap = ((ordered["open"] - ordered["close"].shift()) / ordered["close"].shift()).abs() * 100
    gap = gap.dropna()
    if gap.empty:
        return []
    return [Result("INFO", "Open vs previous close",
                   f"average gap {gap.mean():.4f}%, largest {gap.max():.4f}% "
                   "(a bar's open need not equal the previous close in this data)")]


def check_against_quote(df, quote_row):
    if quote_row is None:
        return []
    last = df.sort_values("timestamp").iloc[-1]
    quote_time = pd.Timestamp(quote_row["quote_time_utc"])
    age_min = (quote_time - last["timestamp"]).total_seconds() / 60
    if age_min > 3:
        return [Result("INFO", "Last close vs quote midpoint",
                       f"skipped: the quote is {age_min:.0f} min newer than the last bar "
                       "(normal after --replay-mcp, because the bars are old)")]
    mid = (quote_row["bid_price"] + quote_row["ask_price"]) / 2
    diff = abs(last["close"] - mid) / mid * 100
    level = "PASS" if diff <= QUOTE_GAP_PCT else "WARN"
    return [Result(level, "Last close vs quote midpoint",
                   f"last close {last['close']:,.2f} vs quote midpoint {mid:,.2f}  ({diff:.3f}% apart)")]


def run_checks(df, quote_row=None):
    """Run every check on ONE symbol's bars (a DataFrame) and return a list of Results."""
    results = []
    results += check_timestamps_utc(df)
    results += check_duplicates(df)
    results += check_missing(df)
    results += check_zero_volume_and_trades(df)
    results += check_prices(df)
    results += check_ohlc(df)
    results += check_open_vs_previous_close(df)
    results += check_against_quote(df, quote_row)
    return results


# ------------------------------------------------------------------ MCP comparison
FIELD_MAP = {"o": "open", "h": "high", "l": "low", "c": "close",
             "v": "volume", "n": "trade_count", "vw": "vwap"}


PROVISIONAL_SECONDS = 30   # a bar captured less than this long after it closed may still be revised


def compare_with_mcp(df, symbol, mcp_bars, retrieved_at=None):
    """Compare Python bars against the bars copied from the MCP test (matched by timestamp).

    A bar that the MCP returned within PROVISIONAL_SECONDS of its own closing time may
    have been revised afterwards, so a difference there is a WARN, not a FAIL.
    """
    mcp = {pd.Timestamp(b["t"]): b for b in mcp_bars}
    py = {row.timestamp: row for row in df.itertuples()}
    window_ok = [t for t in py if min(mcp) <= t <= max(mcp)]
    overlap = sorted(set(mcp) & set(py))
    only_mcp = sorted(set(mcp) - set(py))
    only_py = sorted(set(window_ok) - set(mcp))

    if not overlap:
        return [Result("WARN", "Python vs MCP",
                       "no timestamps in common. The latest-20 window has moved on. "
                       "Run: python fetch_crypto_data.py --replay-mcp")]

    retrieved = pd.Timestamp(retrieved_at) if retrieved_at else None
    hard, provisional = [], []
    for t in overlap:
        is_provisional = (retrieved is not None and
                          retrieved < t + pd.Timedelta(minutes=1, seconds=PROVISIONAL_SECONDS))
        for mcp_key, py_col in FIELD_MAP.items():
            a, b = float(mcp[t][mcp_key]), float(getattr(py[t], py_col))
            if not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9):
                (provisional if is_provisional else hard).append(
                    f"{t:%H:%M} {py_col}: MCP {a} vs Python {b}")

    results = []
    if hard:
        results.append(Result("FAIL", "Python vs MCP values",
                              f"{len(hard)} differing value(s); first: {hard[0]}"))
    else:
        results.append(Result("PASS", "Python vs MCP values",
                              f"{len(overlap)} bars x 7 fields compared; no differences in settled bars"))
    if provisional:
        results.append(Result("WARN", "Provisional bar revised",
                              f"{len(provisional)} value(s) differ in a bar that was captured within "
                              f"{PROVISIONAL_SECONDS}s of its close: {'; '.join(provisional)}"))
    if only_mcp or only_py:
        results.append(Result("WARN", "Python vs MCP timestamps",
                              f"{len(only_mcp)} timestamp(s) only in MCP, {len(only_py)} only in Python"))
    else:
        results.append(Result("PASS", "Python vs MCP timestamps", "same set of timestamps in the window"))
    return results


# ------------------------------------------------------------------ output
def print_results(title, results):
    print(f"\n--- {title} ---")
    for r in results:
        print(f"[{r.level:<4}] {r.check}: {r.message}")


def main():
    parser = argparse.ArgumentParser(description="Validate bars saved by fetch_crypto_data.py")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--compare-mcp", metavar="SNAPSHOT_JSON",
                        help="also compare against the bars copied from the MCP test")
    args = parser.parse_args()

    bars_path = Path(args.data_dir) / "bars.csv"
    quotes_path = Path(args.data_dir) / "quotes.csv"
    if not bars_path.exists():
        print(f"{bars_path} not found. Run fetch_crypto_data.py first.")
        sys.exit(1)

    bars = load_bars(bars_path)
    quotes = pd.read_csv(quotes_path) if quotes_path.exists() else None
    snapshot = json.loads(Path(args.compare_mcp).read_text()) if args.compare_mcp else None

    all_results = []
    for symbol, df in bars.groupby("symbol"):
        quote_row = None
        if quotes is not None and symbol in set(quotes["symbol"]):
            quote_row = quotes[quotes["symbol"] == symbol].iloc[0]
        results = run_checks(df, quote_row)
        if snapshot:
            results += compare_with_mcp(df, symbol, snapshot["bars"][symbol],
                                        snapshot.get("retrieved_at_utc"))
        print_results(f"{symbol}: {len(df)} bars, {df['timestamp'].min():%H:%M} to "
                      f"{df['timestamp'].max():%H:%M} UTC", results)
        all_results += results

    counts = {lvl: sum(r.level == lvl for r in all_results) for lvl in ("PASS", "INFO", "WARN", "FAIL")}
    print("\nSummary: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    sys.exit(1 if counts["FAIL"] else 0)


if __name__ == "__main__":
    main()
