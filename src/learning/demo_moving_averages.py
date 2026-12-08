"""
demo_moving_averages.py -- prints Lesson 1 so you can SEE what SMA and EMA do.

Run from the project root:

    python -m src.learning.demo_moving_averages
    python -m src.learning.demo_moving_averages --rows 24      # show more recent bars

Educational only. Reads a saved CSV, uses no internet and no keys, and never creates
or suggests an order. Python 3.9+.
"""

import argparse
import sys
from pathlib import Path

import pandas as pd

from src.learning.moving_averages import (DEFAULT_SAMPLE_PATH, build_average_table, closing_prices,
                                          describe_position, exponential_moving_average,
                                          load_historical_btc_bars, simple_moving_average)


def tiny_examples() -> None:
    """Part 1: numbers small enough to check by hand."""
    print("PART 1 - tiny example, period 3 (check these by hand)")
    steady = pd.Series([10.0, 12.0, 14.0, 16.0, 18.0], name="price")
    table = pd.DataFrame({"price": steady,
                          "SMA3": simple_moving_average(steady, 3),
                          "EMA3": exponential_moving_average(steady, 3)})
    print(table.round(3).to_string())
    print("  SMA3 on the 3rd row = (10 + 12 + 14) / 3 = 12. The first two rows are empty (NaN):")
    print("  there are not yet 3 prices to average.\n")

    print("PART 2 - a sudden jump: price sits at 10, then jumps to 20 (period 5)")
    jump = pd.Series([10.0] * 5 + [20.0] * 5, name="price")
    table = pd.DataFrame({"price": jump,
                          "SMA5": simple_moving_average(jump, 5),
                          "EMA5": exponential_moving_average(jump, 5)})
    print(table.round(2).to_string())
    print("  Both averages LAG: they need time to catch up with the new price level.")
    print("  Just after the jump the EMA moves faster (13.33 vs 12.00), because it weights the")
    print("  newest price more. Faster is not 'better': it also reacts faster to noise.\n")


def real_data(rows: int, csv_path: Path) -> None:
    """Part 3: real historical BTC/USD hourly bars."""
    validated = load_historical_btc_bars(csv_path)
    prices = closing_prices(validated)
    table = build_average_table(prices, periods=(10, 20))
    counts = validated.report.counts()

    print("PART 3 - real historical BTC/USD, 1-hour bars")
    print(f"  {len(prices)} bars, {prices.index[0]:%Y-%m-%d %H:%M} to {prices.index[-1]:%Y-%m-%d %H:%M} UTC")
    print(f"  Data-quality gate: {dict(counts)}  (it must have no FAIL to continue)")
    for result in validated.report.results:
        if result.status.name == "WARN":
            print(f"  WARN noted: {result.check}: {result.message}")
    print("  Note: the gate's 1% big-move warning was tuned for 1-minute bars; hourly BTC bars")
    print("  often move more than 1%, so this warning is expected here.\n")

    shown = table.tail(rows).copy()
    shown.index = shown.index.strftime("%m-%d %H:%M")
    columns = ["close", "sma_10", "ema_10", "sma_20", "ema_20", "close_vs_sma_20_pct"]
    print(f"  Last {len(shown)} bars (times are the START of each hourly bar, UTC):")
    print(shown[columns].round(2).to_string())

    last = table.iloc[-1]
    print("\n  Reading the latest bar (a description of the PAST, not a prediction):")
    for name in ("sma_10", "ema_10", "sma_20", "ema_20"):
        print(f"    close {last['close']:,.2f} is {describe_position(last['close'], last[name])} "
              f"{name.upper().replace('_', ' ')} ({last[name]:,.2f})")
    short_vs_long = "above" if last["sma_10"] > last["sma_20"] else "below"
    print(f"    The 10-bar average is {short_vs_long} the 20-bar average: recent hours have been "
          f"{'higher' if short_vs_long == 'above' else 'lower'} than the last ~20 hours on average.")

    warm = table[["sma_20", "ema_20"]].isna().sum()
    print(f"\n  Empty (NaN) values at the start: {int(warm['sma_20'])} for the 20-bar averages, as expected.")
    print("\n  Remember: this is NOT a buy or sell signal. No orders exist anywhere in this program.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Lesson 1: SMA and EMA on historical BTC/USD (educational).")
    parser.add_argument("--rows", type=int, default=12, help="how many recent bars to print (default 12)")
    parser.add_argument("--csv", default=str(DEFAULT_SAMPLE_PATH), help="CSV of hourly BTC/USD bars")
    args = parser.parse_args(argv)
    if not Path(args.csv).exists():
        print(f"Cannot find {args.csv}. Run this from the project root folder.")
        return 2
    tiny_examples()
    real_data(max(args.rows, 1), Path(args.csv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
