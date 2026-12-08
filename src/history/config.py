"""
config.py -- all settings for the historical-data module in ONE place.

Why one place? So nothing is hidden inside the code, and so tests can change a setting
without touching anything else. The settings are "frozen": once created they cannot be
changed by accident.

Important: `settle_margin_seconds` below is a STORAGE rule (how old data must be before we
save it). It is NOT the 60-second finalization delay from the data-quality gate. That
setting is untouched and still runs on every bar.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

SUPPORTED_SYMBOLS = ("BTC/USD", "ETH/USD")      # this project only studies these two


def symbol_folder(symbol: str) -> str:
    """'BTC/USD' -> 'BTC-USD' (a slash cannot be used in a folder name)."""
    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError(f"unsupported symbol {symbol!r}; supported: {', '.join(SUPPORTED_SYMBOLS)}")
    return symbol.replace("/", "-")


@dataclass(frozen=True)
class HistoryConfig:
    root: Path = Path("data/history")        # where the files go (add data/history/ to .gitignore)
    timeframe_folder: str = "1Min"
    bar_seconds: int = 60

    # ---- what counts as "settled enough to save"
    settle_margin_seconds: float = 3600.0    # a UTC day is saved only this long after the day ENDED
    min_day_coverage: float = 0.95           # a day with fewer than 95% of its 1,440 bars is rejected

    # ---- being polite to Alpaca
    max_days_per_run: int = 14               # guard against accidentally asking for years of data
    request_pause_seconds: float = 1.0       # wait between requests
    retry_waits_seconds: Tuple[float, ...] = (5.0, 10.0, 20.0, 40.0)   # waits before retry 1, 2, 3, 4
    max_consecutive_failed_days: int = 3     # stop the run after this many failed days in a row
    connect_timeout_seconds: float = 5.0     # give up opening a connection after this long
    read_timeout_seconds: float = 30.0       # give up waiting for data after this long

    def __post_init__(self):
        object.__setattr__(self, "root", Path(self.root))
        if self.bar_seconds <= 0 or 86400 % self.bar_seconds:
            raise ValueError("bar_seconds must divide a day evenly")
        if self.settle_margin_seconds < 0:
            raise ValueError("settle_margin_seconds must not be negative")
        if not 0 < self.min_day_coverage <= 1:
            raise ValueError("min_day_coverage must be above 0 and at most 1")
        if self.max_days_per_run < 1 or self.max_consecutive_failed_days < 1:
            raise ValueError("max_days_per_run and max_consecutive_failed_days must be at least 1")
        if self.request_pause_seconds < 0 or any(w < 0 for w in self.retry_waits_seconds):
            raise ValueError("waits must not be negative")
        if self.connect_timeout_seconds <= 0 or self.read_timeout_seconds <= 0:
            raise ValueError("timeouts must be positive")

    @property
    def expected_bars_per_day(self) -> int:
        return 86400 // self.bar_seconds


DEFAULT_HISTORY_CONFIG = HistoryConfig()
