"""Shared helpers for the history tests. EVERYTHING here is synthetic test data, not market data."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd

UTC = timezone.utc
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)          # "the present" in most tests


def synthetic_day(day, minutes=None, base=100.0, jump_at=None):
    """A valid fake UTC day of 1-minute bars (1,440 unless `minutes` says otherwise).

    Prices drift gently so the data-quality gate raises no warnings. `jump_at` makes one
    bar move 3% (to test that warnings are recorded but do not block saving).
    """
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    rows = []
    for m in (range(1440) if minutes is None else minutes):
        price = base + 0.001 * m
        if jump_at is not None and m >= jump_at:
            price *= 1.03
        rows.append({"timestamp": start + timedelta(minutes=m), "open": price, "high": price + 0.5,
                     "low": price - 0.5, "close": price + 0.1, "volume": 1.0 + (m % 5) * 0.1,
                     "trade_count": 3 + (m % 4), "vwap": price + 0.05})
    return pd.DataFrame(rows)


class FakeHTTPError(Exception):
    """Stands in for an Alpaca API error; carries an HTTP status like the real one."""

    def __init__(self, status_code, message="fake error"):
        super().__init__(message)
        self.status_code = status_code


class FakeAlpaca:
    """A pretend `fetch_once`. Records every call; follows an optional script of behaviours.

    Each script step is an Exception (raised), a DataFrame (returned), or a function
    (symbol, start, end) -> DataFrame. When the script is empty it returns a normal day.
    """

    def __init__(self, script=None, day_builder=None):
        self.calls = []
        self.script = list(script or [])
        self.day_builder = day_builder or (lambda day: synthetic_day(day))

    def __call__(self, symbol, start, end):
        self.calls.append((symbol, start, end))
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, BaseException):
                raise step
            if callable(step):
                return step(symbol, start, end)
            if step is not None:
                return step
        return self.day_builder(start.date())


class Recorder:
    """Collects sleep() and log() calls so tests run instantly and can inspect them."""

    def __init__(self):
        self.sleeps, self.lines = [], []

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def log(self, text):
        self.lines.append(text)


def fake_bar_set(symbol, frame):
    """Shaped like Alpaca's reply: .data[symbol] is a list of bar objects."""
    bars = [SimpleNamespace(timestamp=r.timestamp.to_pydatetime(), open=r.open, high=r.high, low=r.low,
                            close=r.close, volume=r.volume, trade_count=r.trade_count, vwap=r.vwap)
            for r in frame.itertuples()]
    return SimpleNamespace(data={symbol: bars})
