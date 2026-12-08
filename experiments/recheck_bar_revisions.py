"""
recheck_bar_revisions.py -- look for LATE revisions, long after the live experiment ended.

The live experiment can only watch a bar for about ten minutes. This script takes the LAST
values saved for each bar, downloads the same bars again now (hours or days later), and
reports which ones differ. Read-only: market-data endpoint only.

Run from the PROJECT ROOT, some hours or a day after a run:
    python -m experiments.recheck_bar_revisions experiments/output/20261124T150000Z

The result is saved as a NEW file recheck_<UTC time>.csv in the run folder.
"""

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from src.research.bar_revision import FIELDS, load_run, recheck_bars, select_recheck_bars
from src.research.http_timeout import install_request_timeout


def make_range_fetcher():
    from alpaca.common.enums import Sort
    from alpaca.data.enums import CryptoFeed
    from alpaca.data.historical import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame

    key, secret = os.environ.get("APCA_API_KEY_ID"), os.environ.get("APCA_API_SECRET_KEY")
    client = CryptoHistoricalDataClient(api_key=key, secret_key=secret) if (key and secret) else CryptoHistoricalDataClient()
    install_request_timeout(client, 5.0, 60.0)       # range downloads can be larger, so a longer read timeout

    def fetch(symbol, start, end):
        req = CryptoBarsRequest(symbol_or_symbols=symbol, timeframe=TimeFrame.Minute, start=start, end=end, sort=Sort.ASC)
        bar_set = client.get_crypto_bars(req, feed=CryptoFeed.US)      # the SDK follows next_page_token for us
        return pd.DataFrame([{"symbol": symbol, "bar_time_utc": pd.Timestamp(b.timestamp), "open": b.open,
                              "high": b.high, "low": b.low, "close": b.close, "volume": b.volume,
                              "trade_count": b.trade_count, "vwap": b.vwap} for b in bar_set.data.get(symbol, [])])
    return fetch


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Re-download observed bars later and compare (read-only).")
    p.add_argument("run_dir")
    p.add_argument("--min-follow", type=float, default=300.0,
                   help="only recheck bars that were last seen at least this many seconds after their close (default 300)")
    args = p.parse_args(argv)
    run_dir = Path(args.run_dir)
    obs, _, _ = load_run(run_dir)

    sel = select_recheck_bars(obs, args.min_follow)
    ready = sel[sel["checkable"]]
    now = datetime.now(timezone.utc)
    print(f"{len(sel)} bars observed; {len(ready)} were watched at least {args.min_follow:.0f}s after their close and "
          f"will be rechecked; {len(sel) - len(ready)} are skipped (they may simply have been unfinished when last seen).")
    if ready.empty:
        print("Nothing to recheck yet.")
        return 1
    hours = (pd.Timestamp(now) - ready["bar_time_utc"]).dt.total_seconds() / 3600
    print(f"Rechecking bars that closed {hours.min():.1f} to {hours.max():.1f} hours ago.")
    if hours.min() < 0.5:
        print("Note: some bars closed less than 30 minutes ago; this tests late revisions weakly. Wait longer for a stronger test.")

    fetch = make_range_fetcher()
    frames = []
    for sym, g in ready.groupby("symbol"):
        start = g["bar_time_utc"].min().to_pydatetime()
        end = g["bar_time_utc"].max().to_pydatetime() + timedelta(minutes=1)
        frames.append(fetch(sym, start, end))
    fresh = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if fresh.empty:
        print("Alpaca returned no bars for that window.")
        return 1
    fresh["bar_time_utc"] = pd.to_datetime(fresh["bar_time_utc"], utc=True)

    result = recheck_bars(obs, fresh, args.min_follow)
    for sym, g in result.groupby("symbol"):
        counts = g["status"].value_counts().to_dict()
        fields = g.loc[g["status"] == "changed", "changed_fields"].str.split("|").explode().value_counts().to_dict()
        print(f"{sym}: {counts}   fields changed: {fields or 'none'}")
    print("\nIdentical now does NOT prove a bar can never change later; it only means it did not change in this window.")

    target = run_dir / f"recheck_{now.strftime('%Y%m%dT%H%M%SZ')}.csv"
    result.to_csv(target, index=False)
    print(f"Saved {target}  (skipped bars are listed there as not_checked, with the reason)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
