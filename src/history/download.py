"""
download.py -- command-line tool: download historical 1-minute bars and save them safely.

Run from the project root. Dates are UTC days (00:00 to 24:00 UTC). Malaysia time is
UTC+8, so the UTC day 2026-11-20 starts at 08:00 MYT on 2026-11-20.

    # 1. see what WOULD happen (no network, nothing written)
    python -m src.history.download --symbol BTC/USD --start 2026-11-17 --end 2026-11-19 --dry-run

    # 2. really download (read-only market data; saves CSV files)
    python -m src.history.download --symbol BTC/USD ETH/USD --start 2026-11-17 --end 2026-11-19

    # 3. later, compare a fresh copy with what is saved (writes nothing)
    python -m src.history.download --symbol BTC/USD --start 2026-11-17 --end 2026-11-19 --verify-existing

Both --start and --end are included. A day with fewer than 95% of its 1,440 bars is rejected
(change that on purpose with --min-coverage 0.90); missing minutes are never invented. Saved days are never overwritten. Research only:
no orders, no trading. Exit code 0 = everything fine, 1 = some day failed or was rejected,
2 = the command itself was wrong.
"""

import argparse
import sys
import time
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Sequence

from src.history.config import DEFAULT_HISTORY_CONFIG, SUPPORTED_SYMBOLS
from src.history.downloader import DayResult, download_range
from src.history.loader import days_between

BAD_OUTCOMES = {"failed", "rejected", "no_data", "not_attempted", "verified_differs"}


def parse_day(text: str) -> date:
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2026-11-19") from None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Download historical 1-minute crypto bars (read-only) and save them as CSV.")
    p.add_argument("--symbol", nargs="+", required=True, choices=SUPPORTED_SYMBOLS, help="BTC/USD and/or ETH/USD")
    p.add_argument("--start", required=True, type=parse_day, help="first UTC day, e.g. 2026-11-17")
    p.add_argument("--end", required=True, type=parse_day, help="last UTC day (included)")
    p.add_argument("--root", default=str(DEFAULT_HISTORY_CONFIG.root), help="folder for saved data (default data/history)")
    p.add_argument("--dry-run", action="store_true", help="show the plan only; no network, nothing written")
    p.add_argument("--verify-existing", action="store_true",
                   help="re-download already saved days and COMPARE them; never writes")
    p.add_argument("--min-coverage", type=float, default=DEFAULT_HISTORY_CONFIG.min_day_coverage,
                   help="a day with a smaller share of its 1,440 bars is rejected (default 0.95)")
    p.add_argument("--max-days", type=int, default=DEFAULT_HISTORY_CONFIG.max_days_per_run,
                   help="safety limit on days per run (default 14)")
    p.add_argument("--connect-timeout", type=float, default=DEFAULT_HISTORY_CONFIG.connect_timeout_seconds)
    p.add_argument("--read-timeout", type=float, default=DEFAULT_HISTORY_CONFIG.read_timeout_seconds)
    return p


def main(argv: Optional[Sequence[str]] = None, *, fetch_factory: Optional[Callable] = None,
         now: Optional[datetime] = None, sleep: Callable[[float], None] = time.sleep,
         out: Callable[[str], None] = print) -> int:
    args = build_parser().parse_args(argv)
    if args.end < args.start:
        out("The end day is before the start day.")
        return 2
    days = days_between(args.start, args.end)
    if len(days) > args.max_days:
        out(f"That is {len(days)} days; the safety limit is {args.max_days}. "
            "Pick a shorter range, or raise it on purpose with --max-days.")
        return 2
    try:
        cfg = replace(DEFAULT_HISTORY_CONFIG, root=Path(args.root), max_days_per_run=args.max_days,
                      min_day_coverage=args.min_coverage, connect_timeout_seconds=args.connect_timeout, read_timeout_seconds=args.read_timeout)
    except ValueError as error:
        out(f"Bad setting: {error}")
        return 2
    now = now or datetime.now(timezone.utc)

    fetch_once, secrets = None, ()
    if not args.dry_run:
        try:
            if fetch_factory is None:
                from src.history.fetcher import make_sdk_fetch_once as fetch_factory
            fetch_once, authenticated, secrets = fetch_factory(cfg)
        except ImportError:
            out("alpaca-py is not installed here. Run: pip install -r market_data_check/requirements.txt")
            return 2
        except RuntimeError as error:
            out(f"Not starting: {error}")
            return 2
        out(f"authenticated: {'yes' if authenticated else 'no (not required for crypto market data)'}")

    out(f"Symbols {', '.join(args.symbol)} | UTC days {args.start} to {args.end} ({len(days)}) | "
        f"saving under {cfg.root} | now {now:%Y-%m-%d %H:%M} UTC"
        + (" | DRY RUN" if args.dry_run else "") + (" | VERIFY ONLY" if args.verify_existing else ""))
    results = download_range(cfg, args.symbol, days, fetch_once, now=now, sleep=sleep, log=out, secrets=secrets,
                             dry_run=args.dry_run, verify_existing=args.verify_existing)
    out("")
    for r in results:
        out(f"{r.symbol}  {r.day}  {r.outcome:<17} {r.detail}")
    tally = {}
    for r in results:
        tally[r.outcome] = tally.get(r.outcome, 0) + 1
    out("\nSummary: " + ", ".join(f"{k}={v}" for k, v in sorted(tally.items())))
    if any(r.outcome in BAD_OUTCOMES for r in results):
        out("Some days need attention (see above). Nothing bad was saved.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
