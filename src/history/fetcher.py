"""
fetcher.py -- the ONLY file in this package that talks to Alpaca.

Read-only: it requests historical price bars and nothing else. It contains no trading
client and no order functions (a test checks this).

Two ideas to learn here
  1. Dependency injection. The real network call lives in make_sdk_fetch_once(). Everything
     else receives a plain function `fetch_once(symbol, start, end) -> table`. Tests hand in
     a pretend function, so they never touch the internet.
  2. Safe retrying. Some failures are temporary (a timeout, "too many requests", a server
     hiccup): waiting and trying again is sensible. Others are permanent (wrong credentials,
     bad request): retrying would only make noise, so we stop immediately.
"""

import os
import time
from datetime import datetime
from typing import Callable, Optional, Sequence, Tuple

import pandas as pd
import requests

from src.history.config import HistoryConfig
from src.research.http_timeout import install_request_timeout

VALUE_FIELDS = ("open", "high", "low", "close", "volume", "trade_count", "vwap")
RAW_COLUMNS = ("timestamp",) + VALUE_FIELDS
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})     # temporary problems


class FetchError(Exception):
    """Raised when a download failed for good (after retries, or a non-retryable error)."""

    def __init__(self, message: str, attempts: int, retryable: bool):
        super().__init__(message)
        self.attempts = attempts
        self.retryable = retryable


def redact(text: str, secrets: Sequence[str]) -> str:
    """Remove any secret value from text before it is printed or saved."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[hidden]")
    return text


def is_retryable(error: BaseException) -> bool:
    """True if waiting and trying again could help."""
    status = getattr(error, "status_code", None)       # Alpaca's APIError carries the HTTP status
    if status is not None:
        return status in RETRYABLE_STATUS
    return isinstance(error, (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                              TimeoutError, ConnectionError))


def fetch_with_retries(fetch_once: Callable[[str, datetime, datetime], pd.DataFrame], symbol: str,
                       start: datetime, end: datetime, cfg: HistoryConfig, *,
                       sleep: Callable[[float], None] = time.sleep,
                       log: Callable[[str], None] = print,
                       secrets: Sequence[str] = ()) -> Tuple[pd.DataFrame, int]:
    """Call fetch_once, retrying temporary failures with growing waits.

    Returns (table, attempts_used). Raises FetchError when giving up. Note that the Alpaca
    library itself already retries HTTP 429 a few times; this is a second, slower safety net.
    """
    waits = list(cfg.retry_waits_seconds)
    max_attempts = len(waits) + 1
    for attempt in range(1, max_attempts + 1):
        try:
            return fetch_once(symbol, start, end), attempt
        except Exception as error:                      # any failure is judged below
            message = redact(f"{type(error).__name__}: {error}", secrets)[:300]
            if not is_retryable(error):
                raise FetchError(f"not retrying: {message}", attempt, retryable=False) from None
            if attempt == max_attempts:
                raise FetchError(f"gave up after {attempt} attempts: {message}", attempt, retryable=True) from None
            wait = waits[attempt - 1]
            log(f"    temporary problem ({message}); attempt {attempt} of {max_attempts}, waiting {wait:g}s")
            sleep(wait)
    raise AssertionError("unreachable")                 # pragma: no cover


def bars_to_frame(bar_set, symbol: str) -> pd.DataFrame:
    """Turn Alpaca's reply into a plain table with our column names and UTC timestamps.

    `bar_set.data[symbol]` is a list of bar objects. We copy out the seven values and the
    start time of each bar. Pure conversion, no network, easy to test.
    """
    rows = [{"timestamp": b.timestamp, "open": b.open, "high": b.high, "low": b.low, "close": b.close,
             "volume": b.volume, "trade_count": b.trade_count, "vwap": b.vwap}
            for b in bar_set.data.get(symbol, [])]
    frame = pd.DataFrame(rows, columns=list(RAW_COLUMNS))
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)      # always timezone-aware UTC
    return frame


def make_sdk_fetch_once(cfg: HistoryConfig):
    """Build the real download function. Returns (fetch_once, is_authenticated, secrets_to_hide).

    The Alpaca imports live INSIDE this function so tests do not need the library or network.
    Crypto market data needs no keys. If both APCA_API_KEY_ID and APCA_API_SECRET_KEY are set
    in your environment they are used (never printed). A request timeout is always installed;
    if that is impossible this raises RuntimeError and nothing runs.
    """
    from alpaca.common.enums import Sort
    from alpaca.data.enums import CryptoFeed
    from alpaca.data.historical import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame

    key, secret = os.environ.get("APCA_API_KEY_ID"), os.environ.get("APCA_API_SECRET_KEY")
    authenticated = bool(key and secret)
    client = CryptoHistoricalDataClient(api_key=key, secret_key=secret) if authenticated else CryptoHistoricalDataClient()
    install_request_timeout(client, cfg.connect_timeout_seconds, cfg.read_timeout_seconds)

    def fetch_once(symbol: str, start: datetime, end: datetime) -> pd.DataFrame:
        request = CryptoBarsRequest(symbol_or_symbols=symbol, timeframe=TimeFrame.Minute,
                                    start=start, end=end, sort=Sort.ASC)
        bar_set = client.get_crypto_bars(request, feed=CryptoFeed.US)      # the same US feed as before
        return bars_to_frame(bar_set, symbol)

    fetch_once.client = client            # exposed so a test can confirm the timeout is installed
    return fetch_once, authenticated, [s for s in (key, secret) if s]


def sdk_version() -> Optional[str]:
    """Version of the alpaca-py library, saved in each day's metadata (None if not installed)."""
    try:
        from importlib.metadata import version
        return version("alpaca-py")
    except Exception:
        return None
