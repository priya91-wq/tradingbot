"""
check_data_quality.py -- run the data-quality gate on the CSV files saved by
market_data_check/fetch_crypto_data.py.  Read-only: no network, no orders.

Run from the PROJECT ROOT (the folder that contains src/ and market_data_check/):

    python -m src.data.check_data_quality
    python -m src.data.check_data_quality --historical        # old data, e.g. after --replay-mcp
    python -m src.data.check_data_quality --delay 120         # try a longer finalization delay
    python -m src.data.check_data_quality --strict            # WARN also counts as rejected

"As of" time: by default the data is judged as of the moment it was fetched
(fetched_at_utc in quotes.csv), so you get an honest answer about whether it was
fresh THEN. Use --now to judge it against the clock right now instead.
"""

import argparse
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from src.data.data_quality import (DEFAULT_CONFIG, QuoteSnapshot, Status, require_valid_bars,
                                   validate_bars)


def load_quotes(path):
    """Read quotes.csv into {symbol: QuoteSnapshot} plus the fetch time (or None)."""
    if not path.exists():
        return {}, None
    df = pd.read_csv(path)
    quotes = {}
    for row in df.itertuples():
        when = pd.Timestamp(row.quote_time_utc).to_pydatetime(warn=False)
        quotes[row.symbol] = QuoteSnapshot(row.symbol, when, row.bid_price, row.ask_price,
                                           row.bid_size, row.ask_size)
    fetched = pd.Timestamp(df["fetched_at_utc"].iloc[0]).to_pydatetime(warn=False) if len(df) else None
    return quotes, fetched


def main(argv=None):
    parser = argparse.ArgumentParser(description="Data-quality gate for saved bars (read-only).")
    parser.add_argument("--data-dir", default="market_data_check/data")
    parser.add_argument("--delay", type=float, default=DEFAULT_CONFIG.finalization_delay_seconds,
                        help="seconds after a bar closes before we call it settled")
    parser.add_argument("--historical", action="store_true", help="skip the bar-freshness requirement")
    parser.add_argument("--now", action="store_true", help="judge against the current clock, not the fetch time")
    parser.add_argument("--strict", action="store_true", help="reject on WARN as well as FAIL")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    bars_path = data_dir / "bars.csv"
    if not bars_path.exists():
        print(f"{bars_path} not found. Run market_data_check/fetch_crypto_data.py first.")
        return 2

    bars = pd.read_csv(bars_path, dtype={"timestamp": str})
    quotes, fetched_at = load_quotes(data_dir / "quotes.csv")
    now = datetime.now(timezone.utc) if (args.now or fetched_at is None) else fetched_at
    config = replace(DEFAULT_CONFIG, finalization_delay_seconds=args.delay)
    reject_at = Status.WARN if args.strict else Status.FAIL

    print(f"Judged as of {now.isoformat()}  |  finalization delay {config.finalization_delay_seconds:.0f}s  |  "
          f"historical={args.historical}  |  reject at {reject_at.name}\n")

    rejected = False
    for symbol, part in bars.groupby("symbol"):
        quote = quotes.get(symbol)
        report = validate_bars(part, symbol, config, quote, now, require_fresh=not args.historical)
        print(report.format())
        try:
            gated = require_valid_bars(part, symbol, config, quote, now,
                                       require_fresh=not args.historical, reject_at=reject_at)
            print(f"GATE: ACCEPTED -> {len(gated.bars)} settled bars passed on, "
                  f"{gated.provisional_dropped} provisional bar(s) held back\n")
        except Exception as err:      # DataQualityError carries the reason
            rejected = True
            print(f"GATE: REJECTED -> {err}\n")
    return 1 if rejected else 0


if __name__ == "__main__":
    sys.exit(main())
