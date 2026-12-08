"""
run_bar_revision_experiment.py -- measure how long Alpaca's 1-minute crypto bars keep changing.

READ-ONLY. It uses only the market-data client (CryptoHistoricalDataClient). There is no
trading client in this file, so it cannot place, change, cancel or close an order.

What it does
    Every N seconds (default 10) it asks Alpaca for the newest ~12 one-minute bars of each
    symbol and appends EVERYTHING it receives to CSV files, stamped with UTC times:
        observations.csv  one row per bar per poll (all seven values)
        polls.csv         one row per request (status, latency, errors)
        run_meta.json     settings and how the run ended
    It decides nothing while running. Analysis happens afterwards, on the saved files.

Run from the PROJECT ROOT (the folder containing src/ and experiments/):
    python -m experiments.run_bar_revision_experiment --duration-minutes 1     # 1-minute smoke test
    caffeinate -i python -m experiments.run_bar_revision_experiment --duration-minutes 120

    (caffeinate keeps your Mac awake. A sleeping Mac makes holes in the data.)
Stop early with Ctrl+C: what was saved so far is kept.

Before a long run: make sure your Mac's clock is set automatically
(System Settings > General > Date & Time). Every "age" below uses THIS computer's clock.
"""

import argparse
import csv
import json
import math
import os
import platform
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Sequence, Tuple

from src.research.bar_revision import FIELDS, OBS_COLUMNS, POLL_COLUMNS
from src.research.http_timeout import DEFAULT_CONNECT_SECONDS, DEFAULT_READ_SECONDS, install_request_timeout

Fetcher = Callable[[str, datetime], List[dict]]   # (symbol, start) -> list of {"bar_time": datetime, "open": ...}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class ExperimentConfig:
    symbols: Tuple[str, ...] = ("BTC/USD", "ETH/USD")
    poll_interval_seconds: float = 10.0
    duration_minutes: float = 60.0
    lookback_bars: int = 12                  # how many recent bars we ask for each poll
    bar_interval_seconds: int = 60
    output_root: str = "experiments/output"
    max_consecutive_failed_polls: int = 60   # abort if EVERY symbol fails this many polls in a row (10 min at 10 s)
    connect_timeout_seconds: float = DEFAULT_CONNECT_SECONDS   # give up opening a connection after this long
    read_timeout_seconds: float = DEFAULT_READ_SECONDS         # give up waiting for data after this long

    def __post_init__(self):
        if self.poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be positive")
        if self.duration_minutes <= 0:
            raise ValueError("duration_minutes must be positive")
        if self.lookback_bars < 2:
            raise ValueError("lookback_bars must be at least 2")
        if not self.symbols:
            raise ValueError("at least one symbol is required")
        if self.connect_timeout_seconds <= 0 or self.read_timeout_seconds <= 0:
            raise ValueError("request timeouts must be positive")


# ------------------------------------------------------------------ talking to Alpaca
def make_alpaca_fetcher(connect_timeout: float = DEFAULT_CONNECT_SECONDS, read_timeout: float = DEFAULT_READ_SECONDS):
    """Build the real fetcher. Returns (fetch_function, is_authenticated, secrets_to_hide).

    A request timeout is installed on the SDK's HTTP session (see src/research/http_timeout.py);
    if that is impossible this raises RuntimeError and the experiment does not start.

    The Alpaca imports live INSIDE this function so that tests (which use a fake fetcher)
    do not need the SDK or any network.
    """
    from alpaca.common.enums import Sort
    from alpaca.data.enums import CryptoFeed
    from alpaca.data.historical import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame

    key, secret = os.environ.get("APCA_API_KEY_ID"), os.environ.get("APCA_API_SECRET_KEY")
    authenticated = bool(key and secret)
    client = CryptoHistoricalDataClient(api_key=key, secret_key=secret) if authenticated else CryptoHistoricalDataClient()
    install_request_timeout(client, connect_timeout, read_timeout)

    def fetch(symbol: str, start: datetime) -> List[dict]:
        request = CryptoBarsRequest(symbol_or_symbols=symbol, timeframe=TimeFrame.Minute,
                                    start=start, sort=Sort.ASC)
        bar_set = client.get_crypto_bars(request, feed=CryptoFeed.US)
        return [{"bar_time": b.timestamp, "open": b.open, "high": b.high, "low": b.low, "close": b.close,
                 "volume": b.volume, "trade_count": b.trade_count, "vwap": b.vwap}
                for b in bar_set.data.get(symbol, [])]

    fetch.client = client          # exposed so tests can confirm the timeout is really installed
    return fetch, authenticated, [s for s in (key, secret) if s]


def redact(text: str, secrets: Sequence[str]) -> str:
    """Remove any secret value from text before it is saved or printed."""
    for s in secrets:
        text = text.replace(s, "[hidden]")
    return text


# ------------------------------------------------------------------ one request
def _clean_bars(raw_bars: List[dict]) -> Tuple[List[dict], int]:
    """Keep well-formed bars only. Returns (good_bars, number_dropped)."""
    good, seen, dropped = [], set(), 0
    for b in raw_bars:
        try:
            t = b["bar_time"]
            values = [float(b[f]) for f in FIELDS]
            if t.tzinfo is None or not all(math.isfinite(v) for v in values) or t in seen:
                raise ValueError
            seen.add(t)
            good.append({"bar_time": t, **dict(zip(FIELDS, values))})
        except (KeyError, TypeError, ValueError, AttributeError):
            dropped += 1
    return good, dropped


def _poll_symbol(cfg, fetcher, symbol, poll_id, scheduled_utc, lag_ms, run_id, secrets,
                 clock, monotonic, obs_writer, poll_writer) -> bool:
    """Make ONE request for ONE symbol and write what happened. Returns True if it worked."""
    sent = clock()
    t0 = monotonic()
    status, err_type, err_msg, bars, dropped = "ok", "", "", [], 0
    try:
        raw = fetcher(symbol, sent - timedelta(seconds=cfg.lookback_bars * cfg.bar_interval_seconds))
        bars, dropped = _clean_bars(list(raw))
        if dropped:
            status, err_type, err_msg = "partial", "malformed_bar", f"dropped {dropped} malformed bar(s)"
    except KeyboardInterrupt:
        raise
    except Exception as exc:                       # network trouble, API errors, anything else
        status, err_type = "error", type(exc).__name__
        err_msg = redact(str(exc).replace("\n", " ")[:200], secrets)
    received = clock()
    latency_ms = (monotonic() - t0) * 1000

    interval = timedelta(seconds=cfg.bar_interval_seconds)
    for b in bars:
        age = (received - (b["bar_time"] + interval)).total_seconds()
        obs_writer.writerow({
            "run_id": run_id, "poll_id": poll_id, "symbol": symbol, "bar_time_utc": iso(b["bar_time"]),
            "request_sent_utc": iso(sent), "response_received_utc": iso(received),
            "latency_ms": round(latency_ms, 1), "age_s": round(age, 3), **{f: b[f] for f in FIELDS}})
    poll_writer.writerow({
        "run_id": run_id, "poll_id": poll_id, "symbol": symbol, "scheduled_utc": iso(scheduled_utc),
        "request_sent_utc": iso(sent), "response_received_utc": iso(received),
        "latency_ms": round(latency_ms, 1), "scheduler_lag_ms": round(lag_ms, 1), "status": status,
        "error_type": err_type, "error_message": err_msg, "bars_returned": len(bars),
        "newest_bar_utc": iso(max(b["bar_time"] for b in bars)) if bars else ""})
    return status == "ok"


# ------------------------------------------------------------------ the experiment loop
def run_experiment(cfg: ExperimentConfig, fetcher: Fetcher, authenticated: bool = False,
                   secrets: Sequence[str] = (), clock=utc_now, sleep=time.sleep,
                   monotonic=time.monotonic, log=print) -> Path:
    """Poll on a fixed schedule until the duration is over. Returns the output folder."""
    start_utc = clock()
    run_id = start_utc.strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(cfg.output_root) / run_id
    out_dir.mkdir(parents=True, exist_ok=False)        # refuses to reuse a folder: nothing is overwritten

    try:
        from importlib.metadata import version
        sdk = version("alpaca-py")
    except Exception:
        sdk = "unknown"
    meta = {"run_id": run_id, "started_utc": iso(start_utc), "config": asdict(cfg),
            "authenticated": authenticated, "python": sys.version.split()[0], "alpaca_py": sdk,
            "platform": platform.platform(),
            "note": "Ages in the analysis use this computer's clock. No orders can be placed by this script."}
    (out_dir / "run_meta.json").write_text(json.dumps(meta, indent=2))

    log(f"Run {run_id}: {', '.join(cfg.symbols)} every {cfg.poll_interval_seconds:g}s for "
        f"{cfg.duration_minutes:g} min | authenticated: {'yes' if authenticated else 'no (not required)'}")
    log(f"Saving to {out_dir}   (Ctrl+C stops early and keeps what was saved)")

    start_mono = monotonic()
    end_mono = start_mono + cfg.duration_minutes * 60
    interval = cfg.poll_interval_seconds
    poll_id = polls_done = skipped = consecutive_failed = 0
    reason = "completed"
    every = max(1, round(60 / interval))               # print about once a minute

    with open(out_dir / "observations.csv", "w", newline="") as fo, open(out_dir / "polls.csv", "w", newline="") as fp:
        obs_w = csv.DictWriter(fo, fieldnames=OBS_COLUMNS)
        poll_w = csv.DictWriter(fp, fieldnames=POLL_COLUMNS)
        obs_w.writeheader()
        poll_w.writeheader()
        try:
            while True:
                scheduled_mono = start_mono + poll_id * interval
                if scheduled_mono >= end_mono:
                    break
                wait = scheduled_mono - monotonic()
                if wait > 0:
                    sleep(wait)
                lag_ms = max(0.0, (monotonic() - scheduled_mono) * 1000)
                scheduled_utc = start_utc + timedelta(seconds=poll_id * interval)

                results = [_poll_symbol(cfg, fetcher, sym, poll_id, scheduled_utc, lag_ms, run_id, secrets,
                                        clock, monotonic, obs_w, poll_w) for sym in cfg.symbols]
                fo.flush()
                fp.flush()
                polls_done += 1
                consecutive_failed = 0 if any(results) else consecutive_failed + 1
                if poll_id % every == 0:
                    log(f"poll {poll_id:>4} | " + " | ".join(f"{s} {'ok' if r else 'PROBLEM'}"
                                                            for s, r in zip(cfg.symbols, results)))
                if consecutive_failed >= cfg.max_consecutive_failed_polls:
                    reason = f"aborted: every symbol failed {consecutive_failed} polls in a row"
                    break
                poll_id += 1
                while start_mono + poll_id * interval < monotonic() - interval / 2:   # far behind: skip, don't burst
                    poll_id += 1
                    skipped += 1
        except KeyboardInterrupt:
            reason = "interrupted by user"

    meta.update({"ended_utc": iso(clock()), "polls_executed": polls_done, "skipped_ticks": skipped,
                 "stopped_reason": reason})
    (out_dir / "run_meta.json").write_text(json.dumps(meta, indent=2))
    log(f"Finished: {reason}. {polls_done} polls, {skipped} skipped ticks.")
    log(f"Next: python -m experiments.analyze_bar_revisions {out_dir}")
    return out_dir


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Read-only bar-revision experiment.")
    p.add_argument("--interval", type=float, default=10.0, help="seconds between polls (default 10)")
    p.add_argument("--duration-minutes", type=float, default=60.0, help="how long to run (default 60)")
    p.add_argument("--lookback-bars", type=int, default=12, help="recent bars requested per poll (default 12)")
    p.add_argument("--symbols", nargs="+", default=["BTC/USD", "ETH/USD"])
    p.add_argument("--output-root", default="experiments/output")
    p.add_argument("--connect-timeout", type=float, default=DEFAULT_CONNECT_SECONDS,
                   help="seconds to wait for a connection (default 5)")
    p.add_argument("--read-timeout", type=float, default=DEFAULT_READ_SECONDS,
                   help="seconds to wait for data (default 15)")
    args = p.parse_args(argv)
    try:
        cfg = ExperimentConfig(tuple(args.symbols), args.interval, args.duration_minutes,
                               args.lookback_bars, output_root=args.output_root,
                               connect_timeout_seconds=args.connect_timeout,
                               read_timeout_seconds=args.read_timeout)
        fetcher, authenticated, secrets = make_alpaca_fetcher(args.connect_timeout, args.read_timeout)
    except ValueError as err:
        print(f"Bad setting: {err}")
        return 2
    except ImportError:
        print("alpaca-py is not installed in this environment. Run: pip install -r market_data_check/requirements.txt")
        return 2
    except RuntimeError as err:                  # no way to enforce the request timeout
        print(f"Not starting: {err}")
        return 2
    run_experiment(cfg, fetcher, authenticated, secrets)
    return 0


if __name__ == "__main__":
    sys.exit(main())
