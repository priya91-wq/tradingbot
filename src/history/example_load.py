"""
example_load.py -- two ways to load a saved day into pandas. Read-only; no network.

    python -m src.history.example_load --symbol BTC/USD --day 2026-11-18

WAY 1 (plain pandas) is how any CSV is read. It is simple, but it performs NO safety checks.
WAY 2 (our loader) checks fingerprints and runs the data-quality gate. Research code should
use way 2.
"""

import argparse
import sys
from pathlib import Path

import pandas as pd

from src.history.config import DEFAULT_HISTORY_CONFIG, SUPPORTED_SYMBOLS, HistoryConfig
from src.history.download import parse_day
from src.history.loader import list_stored_days, load_bars
from src.history.store import day_paths


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Example: load saved bars with pandas.")
    p.add_argument("--symbol", default="BTC/USD", choices=SUPPORTED_SYMBOLS)
    p.add_argument("--day", type=parse_day, help="UTC day, e.g. 2026-11-18 (default: the first saved day)")
    p.add_argument("--root", default=str(DEFAULT_HISTORY_CONFIG.root))
    args = p.parse_args(argv)
    cfg = HistoryConfig(root=Path(args.root))

    day = args.day or next(iter(list_stored_days(cfg, args.symbol)), None)
    if day is None:
        print("Nothing saved yet. First run:\n  python -m src.history.download --symbol BTC/USD "
              "--start 2026-11-17 --end 2026-11-18")
        return 0
    csv_path, _ = day_paths(cfg, args.symbol, day)

    print("WAY 1: plain pandas (no safety checks)")
    print(f"    df = pd.read_csv({str(csv_path)!r}, parse_dates=['timestamp'])")
    df = pd.read_csv(csv_path, parse_dates=["timestamp"])
    print(f"    {len(df)} rows; timestamp dtype = {df['timestamp'].dtype}  (UTC, because the file says 'Z')")
    print(df.head(3).to_string(index=False))

    print("\nWAY 2: our loader (fingerprint + data-quality gate)")
    print(f"    loaded = load_bars({args.symbol!r}, date({day.year}, {day.month}, {day.day}), "
          f"date({day.year}, {day.month}, {day.day}))")
    loaded = load_bars(args.symbol, day, day, cfg)
    bars = loaded.bars.set_index("timestamp")
    print(f"    {len(bars)} bars; gate result {loaded.report.counts()}")
    print(f"    mean close this day: {bars['close'].mean():,.2f}")
    print("    Tip: bars.resample('1h')['volume'].sum() adds the volume up per hour.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
