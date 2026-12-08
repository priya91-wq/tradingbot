"""
show_history.py -- look at what is saved, and load a range to see it is healthy.

    python -m src.history.show_history --symbol BTC/USD                       # list saved days
    python -m src.history.show_history --symbol BTC/USD --start 2026-11-17 --end 2026-11-19

Read-only: no network, writes nothing. Loading goes through the safety checks (fingerprints
+ data-quality gate), so a damaged or incomplete range stops here with a clear message.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional, Sequence

from src.data.data_quality import DataQualityError
from src.history.config import DEFAULT_HISTORY_CONFIG, SUPPORTED_SYMBOLS, HistoryConfig
from src.history.download import parse_day
from src.history.loader import inventory, list_stored_days, load_bars
from src.history.store import HistoryError


def main(argv: Optional[Sequence[str]] = None, *, out: Callable[[str], None] = print) -> int:
    p = argparse.ArgumentParser(description="Inspect saved historical bars (read-only).")
    p.add_argument("--symbol", required=True, choices=SUPPORTED_SYMBOLS)
    p.add_argument("--start", type=parse_day)
    p.add_argument("--end", type=parse_day)
    p.add_argument("--root", default=str(DEFAULT_HISTORY_CONFIG.root))
    args = p.parse_args(argv)
    cfg = HistoryConfig(root=Path(args.root))

    stored = list_stored_days(cfg, args.symbol)
    if not stored:
        out(f"No saved days for {args.symbol} under {cfg.root}. Download some first:\n"
            f"  python -m src.history.download --symbol {args.symbol} --start 2026-11-17 --end 2026-11-19")
        return 0
    start, end = args.start or stored[0], args.end or stored[-1]
    out(f"{args.symbol}: {len(stored)} saved day(s), {stored[0]} to {stored[-1]} (UTC days)\n")
    out("day         state     rows  missing  fingerprint")
    for line in inventory(cfg, args.symbol, start, end):
        out(f"{line['day']}  {line['state']:<8} {line['rows'] if line['rows'] is not None else '-':>5} "
            f"{line['missing_bars'] if line['missing_bars'] is not None else '-':>8}  {line['sha256'] or '-'}")
    if not (args.start and args.end):
        out("\nAdd --start and --end to load a range and run the quality checks.")
        return 0

    try:
        loaded = load_bars(args.symbol, start, end, cfg)
    except (HistoryError, DataQualityError) as error:
        out(f"\nCannot load this range: {error}")
        return 1
    bars = loaded.bars
    out(f"\nLoaded {len(bars)} bars, {bars['timestamp'].iloc[0]:%Y-%m-%d %H:%M} to "
        f"{bars['timestamp'].iloc[-1]:%Y-%m-%d %H:%M} UTC")
    out(f"Quality gate: {loaded.report.counts()}")
    for result in loaded.report.results:
        if result.status.name == "WARN":
            out(f"  WARN {result.check}: {result.message}")
    zero = int((bars["volume"] == 0).sum())
    out(f"Zero-volume bars: {zero} of {len(bars)} (kept; their prices come from quote midpoints)")
    out(f"Close range: {bars['close'].min():,.2f} to {bars['close'].max():,.2f}")
    out("\nFirst 3 and last 3 bars:")
    shown = bars[["timestamp", "open", "high", "low", "close", "volume", "trade_count", "vwap"]]
    out(shown.head(3).to_string(index=False))
    out(shown.tail(3).to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
