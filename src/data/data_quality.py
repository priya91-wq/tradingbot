"""
data_quality.py -- reusable, READ-ONLY checks for candle (bar) and quote data.

This module never talks to Alpaca and never places orders. It receives data
(a pandas DataFrame of bars, an optional quote) and answers one question:
"Is this data safe to hand to the next module?"

The four result levels
    PASS  the check found nothing unusual
    INFO  worth knowing, not a problem by itself (e.g. zero-volume bars)
    WARN  unusual; a human or a stricter strategy may want to look
    FAIL  malformed, inconsistent or stale; the data must NOT be used

How other modules should use it (the "gate")
    validated = require_valid_bars(df, "BTC/USD")      # raises DataQualityError on FAIL
    validated.bars                                     # only SETTLED bars, safe to use

A strategy module should accept a ValidatedBars object, not a raw DataFrame, so
bad data cannot reach it by accident.

Compatible with Python 3.9+.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import IntEnum
from typing import List, Optional, Tuple

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = ("timestamp", "open", "high", "low", "close", "volume", "trade_count", "vwap")
PRICE_COLUMNS = ("open", "high", "low", "close", "vwap")
_UTC_SUFFIX = re.compile(r"(?:Z|[+-]00:?00)$")


# =============================================================== result types
class Status(IntEnum):
    """Ordered severity. IntEnum lets us compare: Status.FAIL > Status.WARN is True."""
    PASS = 0
    INFO = 1
    WARN = 2
    FAIL = 3


@dataclass(frozen=True)
class CheckResult:
    """One finding from one check. Frozen = cannot be changed after creation."""
    status: Status
    check: str
    message: str

    def __str__(self) -> str:
        return f"[{self.status.name:<4}] {self.check}: {self.message}"


class DataQualityError(Exception):
    """Raised when data is too poor to use. The full report travels inside the exception."""

    def __init__(self, report: "QualityReport"):
        self.report = report
        worst = [str(r) for r in report.results if r.status == report.worst][:3]
        super().__init__(f"{report.symbol}: data rejected ({report.worst.name}). " + " | ".join(worst))


@dataclass
class QualityReport:
    """Everything we learned about one symbol's data."""
    symbol: str
    results: List[CheckResult] = field(default_factory=list)

    @property
    def worst(self) -> Status:
        return max((r.status for r in self.results), default=Status.PASS)

    def counts(self) -> dict:
        return {s.name: sum(r.status == s for r in self.results) for s in Status}

    def ok(self, reject_at: Status = Status.FAIL) -> bool:
        """True when nothing is as bad as `reject_at` (default: no FAIL)."""
        return self.worst < reject_at

    def raise_if_rejected(self, reject_at: Status = Status.FAIL) -> None:
        if not self.ok(reject_at):
            raise DataQualityError(self)

    def format(self) -> str:
        lines = [f"--- Data quality: {self.symbol} ---"]
        lines += [str(r) for r in self.results]
        c = self.counts()
        lines.append("Summary: " + ", ".join(f"{k}={v}" for k, v in c.items()))
        return "\n".join(lines)


# =============================================================== configuration
@dataclass(frozen=True)
class QualityConfig:
    """Every threshold lives here, so nothing is hidden inside the checks.

    finalization_delay_seconds is a STARTING ASSUMPTION, not a guarantee. We saw one
    bar change after it closed; we have not measured how long changes can keep arriving.
    See DATA_QUALITY.md for how to measure it, then set this value from evidence.
    """
    bar_interval_seconds: int = 60
    finalization_delay_seconds: float = 60.0      # how long after a bar closes we still call it provisional
    max_bar_staleness_seconds: float = 180.0      # newest bar closed longer ago than this => stale
    future_tolerance_seconds: float = 5.0         # clock-skew allowance
    max_quote_age_seconds: float = 10.0
    max_spread_pct: float = 0.5
    big_move_pct: float = 1.0                     # close-to-close move that deserves a WARN
    quote_vs_bar_max_gap_pct: float = 1.0
    quote_bar_max_time_gap_seconds: float = 180.0 # compare bar and quote only if close in time
    min_settled_bars: int = 1
    zero_volume_warn_fraction: Optional[float] = None   # None = zero volume is only ever INFO
    float_tolerance: float = 1e-9

    def __post_init__(self):
        if self.bar_interval_seconds <= 0:
            raise ValueError("bar_interval_seconds must be positive")
        for name in ("finalization_delay_seconds", "max_bar_staleness_seconds",
                     "future_tolerance_seconds", "max_quote_age_seconds"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must not be negative")
        if self.min_settled_bars < 1:
            raise ValueError("min_settled_bars must be at least 1")
        if self.zero_volume_warn_fraction is not None and not 0 <= self.zero_volume_warn_fraction <= 1:
            raise ValueError("zero_volume_warn_fraction must be between 0 and 1 (or None)")


DEFAULT_CONFIG = QualityConfig()


@dataclass(frozen=True)
class QuoteSnapshot:
    """A quote in the plain form this module needs (independent of the Alpaca SDK)."""
    symbol: str
    timestamp: datetime            # must be timezone-aware
    bid_price: float
    ask_price: float
    bid_size: Optional[float] = None
    ask_size: Optional[float] = None


# =============================================================== bar checks
def _is_utc_tz(tz) -> bool:
    return tz == timezone.utc or str(tz) in ("UTC", "utc", "Etc/UTC", "UTC+00:00", "+00:00")


def check_timestamps(df: pd.DataFrame, config: QualityConfig = DEFAULT_CONFIG
                     ) -> Tuple[Optional[pd.Series], List[CheckResult]]:
    """Validate the timestamp column. Returns (UTC datetimes or None, results).

    None means the timestamps were unusable, so timestamp-based checks cannot run.
    """
    col = df["timestamp"]
    results: List[CheckResult] = []
    parsed: Optional[pd.Series]

    if isinstance(col.dtype, pd.DatetimeTZDtype):
        if _is_utc_tz(col.dt.tz):
            results.append(CheckResult(Status.PASS, "UTC timestamps", "timestamps are timezone-aware UTC"))
        else:
            results.append(CheckResult(Status.FAIL, "UTC timestamps",
                                       f"timezone is {col.dt.tz}, not UTC (converted for checking only)"))
        parsed = col.dt.tz_convert("UTC")
    elif pd.api.types.is_datetime64_any_dtype(col):
        return None, [CheckResult(Status.FAIL, "UTC timestamps",
                                  "timestamps have no timezone, so UTC cannot be confirmed")]
    else:
        text = col.astype(str)
        parsed = pd.to_datetime(col, utc=True, errors="coerce")
        if parsed.isna().any():
            return None, [CheckResult(Status.FAIL, "UTC timestamps",
                                      f"{int(parsed.isna().sum())} timestamp(s) could not be parsed, "
                                      f"e.g. {text[parsed.isna()].iloc[0]!r}")]
        not_utc = text[~text.str.contains(_UTC_SUFFIX)]
        if len(not_utc):
            results.append(CheckResult(Status.FAIL, "UTC timestamps",
                                       f"{len(not_utc)} timestamp(s) are not marked UTC, e.g. {not_utc.iloc[0]!r}"))
        else:
            results.append(CheckResult(Status.PASS, "UTC timestamps", "every timestamp is explicitly UTC (Z or +00:00)"))

    interval = pd.Timedelta(seconds=config.bar_interval_seconds)
    off_grid = int((parsed != parsed.dt.floor(interval)).sum())
    if off_grid:
        results.append(CheckResult(Status.WARN, "Bar alignment",
                                   f"{off_grid} bar(s) do not start on a {config.bar_interval_seconds}s boundary"))
    else:
        results.append(CheckResult(Status.PASS, "Bar alignment",
                                   f"every bar starts on a {config.bar_interval_seconds}s boundary"))
    return parsed, results


def check_ordering(ts: pd.Series) -> CheckResult:
    if ts.is_monotonic_increasing:
        return CheckResult(Status.PASS, "Ordering", "bars are in chronological order")
    return CheckResult(Status.WARN, "Ordering", "bars arrived out of order; they were sorted oldest-first")


def check_duplicates(ts: pd.Series) -> CheckResult:
    n = int(ts.duplicated(keep=False).sum())
    if n:
        return CheckResult(Status.FAIL, "Duplicate timestamps",
                           f"{ts[ts.duplicated()].nunique()} timestamp(s) appear more than once")
    return CheckResult(Status.PASS, "Duplicate timestamps", "none")


def check_missing_bars(ts: pd.Series, config: QualityConfig = DEFAULT_CONFIG) -> CheckResult:
    """Look for absent intervals between the first and last bar. We never fill them in."""
    interval = pd.Timedelta(seconds=config.bar_interval_seconds)
    expected = pd.date_range(ts.min(), ts.max(), freq=interval)
    missing = expected.difference(pd.DatetimeIndex(ts))
    if len(missing):
        shown = ", ".join(t.strftime("%H:%M:%S") for t in missing[:8])
        more = "" if len(missing) <= 8 else f" (+{len(missing) - 8} more)"
        return CheckResult(Status.WARN, "Missing bars",
                           f"{len(missing)} interval(s) absent between first and last bar: {shown}{more}")
    return CheckResult(Status.PASS, "Missing bars", f"all {len(expected)} intervals present")


def check_numeric_values(df: pd.DataFrame) -> Tuple[pd.DataFrame, List[CheckResult]]:
    """Convert OHLCV columns to numbers; anything unreadable, missing or infinite is a FAIL."""
    out = df.copy()
    problems = []
    for col in PRICE_COLUMNS + ("volume", "trade_count"):
        out[col] = pd.to_numeric(df[col], errors="coerce")
        bad = int((~np.isfinite(out[col])).sum())     # catches NaN, +inf and -inf
        if bad:
            problems.append(f"{col}: {bad}")
    if problems:
        return out, [CheckResult(Status.FAIL, "Numeric values",
                                 "missing, non-numeric or infinite values -> " + ", ".join(problems))]
    return out, [CheckResult(Status.PASS, "Numeric values", "all price, volume and trade-count values are finite numbers")]


def check_price_sanity(df: pd.DataFrame, config: QualityConfig = DEFAULT_CONFIG) -> List[CheckResult]:
    results = []
    nonpos = int((df[list(PRICE_COLUMNS)] <= 0).any(axis=1).sum())
    if nonpos:
        results.append(CheckResult(Status.FAIL, "Price sanity", f"{nonpos} bar(s) contain a price <= 0"))
    else:
        results.append(CheckResult(Status.PASS, "Price sanity", "all prices are positive"))
    moves = df["close"].pct_change().abs() * 100
    big = int((moves > config.big_move_pct).sum())
    if big:
        results.append(CheckResult(Status.WARN, "Big one-bar moves",
                                   f"{big} bar(s) moved more than {config.big_move_pct}% from the previous close "
                                   f"(largest {moves.max():.2f}%). Real or a bad print? Look before trusting."))
    else:
        results.append(CheckResult(Status.PASS, "Big one-bar moves",
                                   f"largest close-to-close move {moves.max() if len(moves.dropna()) else 0:.3f}% "
                                   f"(limit {config.big_move_pct}%)"))
    return results


def check_ohlc_consistency(df: pd.DataFrame, config: QualityConfig = DEFAULT_CONFIG) -> List[CheckResult]:
    tol = df["close"].abs() * config.float_tolerance
    high_bad = df["high"] < df[["open", "close", "low"]].max(axis=1) - tol
    low_bad = df["low"] > df[["open", "close", "high"]].min(axis=1) + tol
    vwap_bad = (df["vwap"] < df["low"] - tol) | (df["vwap"] > df["high"] + tol)
    results = []
    if high_bad.any() or low_bad.any():
        results.append(CheckResult(Status.FAIL, "OHLC consistency",
                                   f"{int(high_bad.sum())} bar(s) with high below open/close/low; "
                                   f"{int(low_bad.sum())} with low above open/close/high"))
    else:
        results.append(CheckResult(Status.PASS, "OHLC consistency",
                                   "high is the highest and low the lowest value in every bar"))
    if vwap_bad.any():
        results.append(CheckResult(Status.WARN, "VWAP in range", f"{int(vwap_bad.sum())} bar(s) have vwap outside low..high"))
    else:
        results.append(CheckResult(Status.PASS, "VWAP in range", "vwap lies between low and high in every bar"))
    return results


def check_volume_trade_consistency(df: pd.DataFrame) -> List[CheckResult]:
    neg_v, neg_n = int((df["volume"] < 0).sum()), int((df["trade_count"] < 0).sum())
    if neg_v or neg_n:
        return [CheckResult(Status.FAIL, "Volume/trade counts",
                            f"negative values: {neg_v} volume, {neg_n} trade_count")]
    mismatch = int(((df["volume"] == 0) != (df["trade_count"] == 0)).sum())
    fractional = int((df["trade_count"] % 1 != 0).sum())
    if mismatch or fractional:
        return [CheckResult(Status.WARN, "Volume/trade counts",
                            f"{mismatch} bar(s) where volume and trade_count disagree about being zero; "
                            f"{fractional} with a fractional trade_count")]
    return [CheckResult(Status.PASS, "Volume/trade counts",
                        "no negatives; volume is zero exactly when trade_count is zero")]


def report_zero_volume(df: pd.DataFrame, config: QualityConfig = DEFAULT_CONFIG) -> CheckResult:
    """Report (never reject) bars with no trades.

    Alpaca fills no-trade bars with quote-midpoint prices, so a zero-volume bar is
    normal data, not damaged data. It is INFO unless you opt into a WARN threshold.
    """
    n = len(df)
    zero = df["volume"] == 0
    count = int(zero.sum())
    runs = (zero != zero.shift()).cumsum()
    longest = int(zero.groupby(runs).sum().max()) if count else 0
    fraction = count / n if n else 0.0
    text = (f"{count} of {n} bars ({fraction:.0%}) have zero volume; longest run {longest}. "
            "They are kept. Their prices come from quote midpoints, not trades.")
    limit = config.zero_volume_warn_fraction
    if limit is not None and fraction > limit:
        return CheckResult(Status.WARN, "Zero-volume bars", text + f" Above your {limit:.0%} warning level.")
    return CheckResult(Status.INFO, "Zero-volume bars", text)


def check_open_vs_previous_close(df: pd.DataFrame) -> Optional[CheckResult]:
    gap = ((df["open"] - df["close"].shift()) / df["close"].shift()).abs().dropna() * 100
    if gap.empty:
        return None
    return CheckResult(Status.INFO, "Open vs previous close",
                       f"average gap {gap.mean():.4f}%, largest {gap.max():.4f}% (opens need not equal the previous close)")


# =============================================================== time-based checks
def check_bar_freshness(ts: pd.Series, now: datetime, config: QualityConfig = DEFAULT_CONFIG) -> CheckResult:
    last = ts.max()
    now_ts = pd.Timestamp(now)
    if last > now_ts + pd.Timedelta(seconds=config.future_tolerance_seconds):
        return CheckResult(Status.FAIL, "Bar freshness",
                           f"newest bar starts at {last:%H:%M:%S}, which is in the future (clock problem?)")
    end = last + pd.Timedelta(seconds=config.bar_interval_seconds)
    age = (now_ts - end).total_seconds()
    if age > config.max_bar_staleness_seconds:
        return CheckResult(Status.FAIL, "Bar freshness",
                           f"STALE: newest bar closed {age:.0f}s ago (limit {config.max_bar_staleness_seconds:.0f}s)")
    if age < 0:
        return CheckResult(Status.PASS, "Bar freshness", "newest bar is still forming")
    return CheckResult(Status.PASS, "Bar freshness", f"newest bar closed {age:.0f}s ago")


def provisional_mask(ts: pd.Series, now: datetime, config: QualityConfig = DEFAULT_CONFIG) -> pd.Series:
    """True for bars that are still forming or closed less than the finalization delay ago.

    A bar is treated as settled only when:  now >= bar_start + interval + delay.
    The delay is a configurable assumption; being settled is NOT a proof of finality.
    """
    settle_at = ts + pd.Timedelta(seconds=config.bar_interval_seconds + config.finalization_delay_seconds)
    return pd.Timestamp(now) < settle_at


def check_provisional_bars(ts: pd.Series, now: datetime, config: QualityConfig = DEFAULT_CONFIG) -> CheckResult:
    mask = provisional_mask(ts, now, config)
    n = int(mask.sum())
    if n == 0:
        return CheckResult(Status.PASS, "Provisional bars",
                           f"none; every bar closed more than {config.finalization_delay_seconds:.0f}s ago")
    times = ", ".join(t.strftime("%H:%M") for t in ts[mask])
    return CheckResult(Status.INFO, "Provisional bars",
                       f"{n} bar(s) ({times}) are still forming or closed under "
                       f"{config.finalization_delay_seconds:.0f}s ago; excluded from the settled bars")


# =============================================================== quote checks
def check_quote_freshness(quote: Optional[QuoteSnapshot], now: datetime,
                          config: QualityConfig = DEFAULT_CONFIG) -> List[CheckResult]:
    if quote is None:
        return [CheckResult(Status.INFO, "Quote", "no quote supplied; quote checks skipped")]
    if quote.timestamp.tzinfo is None:
        return [CheckResult(Status.FAIL, "Quote freshness", "quote timestamp has no timezone")]
    age = (now - quote.timestamp).total_seconds()
    results = []
    if age < -config.future_tolerance_seconds:
        results.append(CheckResult(Status.FAIL, "Quote freshness", f"quote is {-age:.1f}s in the future (clock problem?)"))
    elif age > config.max_quote_age_seconds:
        results.append(CheckResult(Status.FAIL, "Quote freshness",
                                   f"STALE: quote is {age:.1f}s old (limit {config.max_quote_age_seconds:.0f}s)"))
    else:
        results.append(CheckResult(Status.PASS, "Quote freshness", f"quote is {max(age, 0):.1f}s old"))

    bid, ask = quote.bid_price, quote.ask_price
    if not (math.isfinite(bid) and math.isfinite(ask)) or bid <= 0 or ask <= 0:
        results.append(CheckResult(Status.FAIL, "Quote prices", "bid or ask is missing, infinite or not positive"))
    elif bid > ask:
        results.append(CheckResult(Status.FAIL, "Quote prices", f"crossed quote: bid {bid} is above ask {ask}"))
    else:
        spread_pct = (ask - bid) / ((ask + bid) / 2) * 100
        level = Status.WARN if spread_pct > config.max_spread_pct else Status.PASS
        results.append(CheckResult(level, "Quote spread",
                                   f"spread {spread_pct:.3f}% (limit {config.max_spread_pct}%)"))
    return results


def check_bar_vs_quote(df: pd.DataFrame, quote: Optional[QuoteSnapshot],
                       config: QualityConfig = DEFAULT_CONFIG) -> List[CheckResult]:
    if quote is None or quote.timestamp.tzinfo is None or not (quote.bid_price > 0 and quote.ask_price > 0):
        return []
    last = df.iloc[-1]
    gap = (pd.Timestamp(quote.timestamp) - last["timestamp"]).total_seconds()
    if abs(gap) > config.quote_bar_max_time_gap_seconds:
        return [CheckResult(Status.INFO, "Bar vs quote",
                            f"skipped: quote and newest bar are {abs(gap) / 60:.0f} min apart")]
    mid = (quote.bid_price + quote.ask_price) / 2
    diff = abs(last["close"] - mid) / mid * 100
    level = Status.PASS if diff <= config.quote_vs_bar_max_gap_pct else Status.WARN
    return [CheckResult(level, "Bar vs quote", f"newest close {last['close']:,.2f} vs quote midpoint {mid:,.2f} ({diff:.3f}% apart)")]


# =============================================================== orchestration
@dataclass
class _Assessment:
    report: QualityReport
    settled: Optional[pd.DataFrame]        # None when the data was too broken to analyse
    provisional_count: int = 0


def _assess(df, symbol, config, quote, now, require_fresh) -> _Assessment:
    if not isinstance(df, pd.DataFrame):          # a programming mistake, not a data problem -> raise
        raise TypeError(f"bars must be a pandas DataFrame, got {type(df).__name__}")
    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("`now` must be timezone-aware (use datetime.now(timezone.utc))")

    report = QualityReport(symbol)
    add = report.results.append

    # ---- structure: if this fails nothing else can run
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing_cols:
        add(CheckResult(Status.FAIL, "Structure", f"missing required column(s): {', '.join(missing_cols)}"))
        return _Assessment(report, None)
    if len(df) == 0:
        add(CheckResult(Status.FAIL, "Structure", "no bars were supplied"))
        return _Assessment(report, None)
    if "symbol" in df.columns and not (df["symbol"].astype(str) == symbol).all():
        add(CheckResult(Status.FAIL, "Structure", f"rows for other symbols found; expected only {symbol}"))
        return _Assessment(report, None)
    add(CheckResult(Status.PASS, "Structure", f"{len(df)} bars with all required columns"))

    # ---- timestamps
    parsed, ts_results = check_timestamps(df, config)
    report.results.extend(ts_results)
    if parsed is None:
        return _Assessment(report, None)
    work = df.copy()
    work["timestamp"] = parsed

    # ---- numbers
    work, num_results = check_numeric_values(work)
    report.results.extend(num_results)
    if any(r.status == Status.FAIL for r in num_results):
        return _Assessment(report, None)

    # ---- ordering, duplicates, gaps
    add(check_ordering(work["timestamp"]))
    work = work.sort_values("timestamp", kind="stable").reset_index(drop=True)
    add(check_duplicates(work["timestamp"]))
    add(check_missing_bars(work["timestamp"], config))

    # ---- values
    report.results.extend(check_price_sanity(work, config))
    report.results.extend(check_ohlc_consistency(work, config))
    report.results.extend(check_volume_trade_consistency(work))
    add(report_zero_volume(work, config))
    extra = check_open_vs_previous_close(work)
    if extra:
        add(extra)

    # ---- time: freshness and provisional bars
    if require_fresh:
        add(check_bar_freshness(work["timestamp"], now, config))
    else:
        add(CheckResult(Status.INFO, "Bar freshness", "skipped on request (require_fresh=False): historical data"))
    add(check_provisional_bars(work["timestamp"], now, config))
    mask = provisional_mask(work["timestamp"], now, config)
    settled = work[~mask].reset_index(drop=True)
    if len(settled) < config.min_settled_bars:
        add(CheckResult(Status.FAIL, "Settled bars",
                        f"only {len(settled)} settled bar(s); at least {config.min_settled_bars} required"))
    else:
        add(CheckResult(Status.PASS, "Settled bars", f"{len(settled)} settled bar(s) available"))

    # ---- quote
    report.results.extend(check_quote_freshness(quote, now, config))
    report.results.extend(check_bar_vs_quote(work, quote, config))
    return _Assessment(report, settled, int(mask.sum()))


def validate_bars(df: pd.DataFrame, symbol: str, config: QualityConfig = DEFAULT_CONFIG,
                  quote: Optional[QuoteSnapshot] = None, now: Optional[datetime] = None,
                  require_fresh: bool = True) -> QualityReport:
    """Run every check and return a report. Never raises for bad DATA (it reports it).

    now:           the moment the data is judged "as of" (default: the real clock, UTC).
    require_fresh: True for live use. Pass False only for historical data; the report
                   then says openly that freshness was skipped.
    """
    return _assess(df, symbol, config, quote, now, require_fresh).report


# ---------------------------------------------------------------- the gate
_GATE_TOKEN = object()


class ValidatedBars:
    """Bars that passed the gate. Strategy code should accept this type, not raw DataFrames.

    Only require_valid_bars() can build one. Python cannot make this unbreakable (anyone
    can read the module), but it stops accidental use, and tests check that it does.
    """

    def __init__(self, symbol: str, bars: pd.DataFrame, report: QualityReport,
                 provisional_dropped: int, as_of: datetime, *, _token=None):
        if _token is not _GATE_TOKEN:
            raise TypeError("ValidatedBars can only be created by require_valid_bars()")
        self.symbol = symbol
        self.bars = bars                          # settled bars only, oldest first, UTC timestamps
        self.report = report
        self.provisional_dropped = provisional_dropped
        self.as_of = as_of


def require_valid_bars(df: pd.DataFrame, symbol: str, config: QualityConfig = DEFAULT_CONFIG,
                       quote: Optional[QuoteSnapshot] = None, now: Optional[datetime] = None,
                       require_fresh: bool = True, reject_at: Status = Status.FAIL) -> ValidatedBars:
    """The gate. Returns ValidatedBars, or raises DataQualityError ("fail closed").

    reject_at=Status.FAIL (default) lets WARNs through, with the report attached.
    reject_at=Status.WARN is stricter: any WARN also stops the data.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    assessment = _assess(df, symbol, config, quote, now, require_fresh)
    assessment.report.raise_if_rejected(reject_at)
    if assessment.settled is None:                 # defensive: should be impossible without a FAIL
        raise DataQualityError(assessment.report)
    return ValidatedBars(symbol, assessment.settled, assessment.report,
                         assessment.provisional_count, now, _token=_GATE_TOKEN)


def validate_quote(quote: QuoteSnapshot, config: QualityConfig = DEFAULT_CONFIG,
                   now: Optional[datetime] = None) -> QualityReport:
    """Check a quote on its own (freshness, crossed prices, spread)."""
    now = now or datetime.now(timezone.utc)
    return QualityReport(quote.symbol, check_quote_freshness(quote, now, config))
