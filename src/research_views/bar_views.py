"""
bar_views.py -- RESEARCH VIEWS of historical bars: "which minutes actually had trades?"

RESEARCH ONLY.
    * Read-only and in memory. It never writes a file, never touches the network, never
      talks to Alpaca, and never creates, sends or suggests orders.
    * The saved CSV files stay the single source of truth. Every view below is a COPY made
      from bars that already passed the data-quality gate (ValidatedBars).

THE PROBLEM THIS SOLVES
    A 1-minute bar with zero volume means: no trade happened in that minute. Alpaca still
    prints a bar for it, with prices taken from quotes (the middle between the bid and the
    ask). In our saved data 59% of BTC/USD and 86% of ETH/USD minutes are like that. A
    moving average treats every bar as an equally real price, so we need a way to SEE and
    SEPARATE the two kinds of minute.

THE VIEWS
    A  all_bars_view     every bar exactly as saved. Evenly spaced (1 minute).
    B  trade_only_view   only bars with trades. NOT evenly spaced: see `minutes_since_previous_row`.
    C  marked_view       view A plus a True/False column `has_trades`.  <- the DEFAULT research view
    D  hourly_view       1-hour bars built from the 1-minute bars. A separate, labelled view.

THE ONE RULE (kept on purpose, and never guessed)
    has_trades  =  trade_count > 0
    If volume and trade_count ever DISAGREE (volume zero but trades counted, or the reverse),
    we raise TradeFlagError. The data-quality gate only warns about that; research code
    must not guess, so here it is a hard stop.

NO PEEKING AT THE FUTURE
    Use rows_known_at(view, as_of). A bar labelled 12:00 on 1-hour bars is only fully known
    at 13:00, so it is hidden until then.

Compatible with Python 3.9+.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict

import numpy as np
import pandas as pd

from src.data.data_quality import ValidatedBars

REQUIRED_COLUMNS = ("timestamp", "open", "high", "low", "close", "volume", "trade_count", "vwap")

KIND_ALL = "all_bars"            # View A
KIND_TRADE_ONLY = "trade_only"   # View B
KIND_MARKED = "marked_bars"      # View C (default)
KIND_HOURLY = "hourly"           # View D
HOURLY_MINUTES = 60


class TradeFlagError(ValueError):
    """Volume and trade_count disagree, or a value is missing/negative, so has_trades cannot be trusted."""


class IrregularSpacingError(ValueError):
    """Code that needs evenly spaced bars was given a view whose rows are not evenly spaced."""


@dataclass(frozen=True, eq=False)
class BarView:
    """A table of bars plus a label saying WHAT it is and how its rows are spaced."""
    kind: str
    symbol: str
    bars: pd.DataFrame
    bar_minutes: int              # how long ONE row lasts (1 for minute bars, 60 for hourly bars)
    regular_spacing: bool         # True only if consecutive rows are exactly bar_minutes apart
    description: str
    notes: Dict[str, int] = field(default_factory=dict)

    def require_regular_spacing(self) -> None:
        """Call this before code that assumes 'N rows = N bars of time'."""
        if not self.regular_spacing:
            raise IrregularSpacingError(
                f"the {self.kind!r} view has uneven gaps between rows, so N rows is NOT N x {self.bar_minutes} "
                "minutes. Use window_span_minutes() to see how much time N rows really cover.")

    def closes(self) -> pd.Series:
        """The close of every row as a Series labelled by each bar's START time (UTC)."""
        stamps = pd.DatetimeIndex(pd.to_datetime(self.bars["timestamp"], utc=True))
        return pd.Series(self.bars["close"].to_numpy(dtype=float), index=stamps, name="close")


# ====================================================================== the one rule
def mark_trades(bars: pd.DataFrame) -> pd.DataFrame:
    """Return a COPY of `bars` with a new True/False column `has_trades` (= trade_count > 0).

    Raises TradeFlagError if a needed column is missing, a value is empty or negative, or
    volume and trade_count disagree about whether the minute had trades. The input table is
    never changed.
    """
    missing = [c for c in REQUIRED_COLUMNS if c not in bars.columns]
    if missing:
        raise TradeFlagError(f"bars are missing column(s): {', '.join(missing)}")
    if len(bars) == 0:
        raise TradeFlagError("there are no bars to mark")
    volume = pd.to_numeric(bars["volume"], errors="coerce").astype(float)
    trades = pd.to_numeric(bars["trade_count"], errors="coerce").astype(float)
    if volume.isna().any() or trades.isna().any():
        raise TradeFlagError("volume or trade_count has empty / non-numeric values; cannot tell which bars had trades")
    if (volume < 0).any() or (trades < 0).any():
        raise TradeFlagError("volume or trade_count has negative values")
    disagree = (volume > 0) != (trades > 0)
    if disagree.any():
        examples = ", ".join(str(t) for t in bars.loc[disagree, "timestamp"].head(3))
        raise TradeFlagError(
            f"{int(disagree.sum())} bar(s) where volume and trade_count disagree about having trades "
            f"(first: {examples}). Refusing to guess which one is right.")
    marked = bars.copy()
    marked["has_trades"] = (trades > 0).to_numpy()
    return marked


def _spacing_check(frame: pd.DataFrame, bar_minutes: int):
    """(is_regular, missing_rows): are consecutive rows EXACTLY bar_minutes apart, and how many rows are missing?

    The flag is computed from the real timestamps. (Until 2026-11-25 it was simply set to True, so a missing
    hour was reported as regular spacing.)
    """
    stamps = pd.to_datetime(frame["timestamp"], utc=True)
    steps = stamps.diff().dropna()
    expected = pd.Timedelta(minutes=bar_minutes)
    regular = bool((steps == expected).all())
    missing = int(np.maximum((steps / expected).round().to_numpy() - 1, 0).sum()) if len(steps) else 0
    return regular, missing


def _require_validated(validated: ValidatedBars) -> None:
    if not isinstance(validated, ValidatedBars):
        raise TypeError("research views are built from ValidatedBars (data that passed the quality gate), "
                        "not from a raw table")


def _check_time_order(frame: pd.DataFrame) -> pd.Series:
    stamps = pd.to_datetime(frame["timestamp"], utc=True)
    if not (stamps.is_monotonic_increasing and stamps.is_unique):
        raise ValueError("timestamps must be strictly increasing with no duplicates")
    return stamps


# ====================================================================== the four views (frame level)
def _trade_only_frame(bars: pd.DataFrame) -> pd.DataFrame:
    marked = mark_trades(bars)
    _check_time_order(marked)
    traded = marked[marked["has_trades"]].copy().reset_index(drop=True)
    if traded.empty:
        raise ValueError("no bar in this range has any trades, so a trade-only view would be empty")
    stamps = pd.to_datetime(traded["timestamp"], utc=True)
    traded["minutes_since_previous_row"] = (stamps.diff().dt.total_seconds() / 60.0).to_numpy()
    return traded


def _hourly_frame(bars: pd.DataFrame):
    """Build 1-hour bars from 1-minute bars. Returns (table, number_of_partial_hours_dropped).

    How each hour is built (the standard way):
        open  = open of the FIRST minute      high = highest high      low = lowest low
        close = close of the LAST minute      volume, trade_count = sums
        vwap  = volume-weighted average of the minute vwaps, using only minutes WITH volume
                (empty if the whole hour had no volume)
    An hour is kept only if all 60 of its minutes are present. Partial hours are dropped
    and counted, never filled in.
    """
    marked = mark_trades(bars)
    stamps = _check_time_order(marked)
    work = marked.copy()
    work["hour"] = stamps.dt.floor("60min")
    work["price_x_volume"] = work["vwap"].astype(float) * work["volume"].astype(float)
    grouped = work.groupby("hour", sort=True)
    out = pd.DataFrame({
        "open": grouped["open"].first(), "high": grouped["high"].max(),
        "low": grouped["low"].min(), "close": grouped["close"].last(),
        "volume": grouped["volume"].sum(), "trade_count": grouped["trade_count"].sum(),
        "minutes_in_bar": grouped.size(), "trade_minutes": grouped["has_trades"].sum(),
    })
    weighted = grouped["price_x_volume"].sum()
    out["vwap"] = np.where(out["volume"] > 0, weighted / out["volume"].where(out["volume"] > 0), np.nan)
    complete = out["minutes_in_bar"] == HOURLY_MINUTES
    dropped = int((~complete).sum())
    out = out[complete]
    if out.empty:
        raise ValueError("no complete hour (all 60 minutes present) in this range")
    out = out.reset_index().rename(columns={"hour": "timestamp"})
    out["trade_minutes"] = out["trade_minutes"].astype(int)
    out["has_trades"] = out["trade_count"] > 0
    if "symbol" in marked.columns:
        out.insert(1, "symbol", marked["symbol"].iloc[0])
    return out, dropped


# ====================================================================== the four views (public)
def all_bars_view(validated: ValidatedBars) -> BarView:
    """View A: every bar exactly as saved (no extra column). The has_trades rule is still checked."""
    _require_validated(validated)
    mark_trades(validated.bars)                       # raises if volume/trade_count disagree
    regular, missing = _spacing_check(validated.bars, 1)
    return BarView(KIND_ALL, validated.symbol, validated.bars.copy(), 1, regular,
                   "every 1-minute bar as saved; no-trade bars included",
                   notes={"missing_rows": missing} if missing else {})


def marked_view(validated: ValidatedBars) -> BarView:
    """View C (the DEFAULT research view): every bar plus `has_trades` (trade_count > 0)."""
    _require_validated(validated)
    marked = mark_trades(validated.bars)
    regular, missing = _spacing_check(marked, 1)
    return BarView(KIND_MARKED, validated.symbol, marked, 1, regular,
                   "every 1-minute bar plus has_trades; no minute is dropped",
                   notes={"missing_rows": missing} if missing else {})


def trade_only_view(validated: ValidatedBars) -> BarView:
    """View B: only minutes that had trades. Rows are NOT evenly spaced in time."""
    _require_validated(validated)
    return BarView(KIND_TRADE_ONLY, validated.symbol, _trade_only_frame(validated.bars), 1, False,
                   "only 1-minute bars with trades; uneven gaps (see minutes_since_previous_row)")


def hourly_view(validated: ValidatedBars) -> BarView:
    """View D: 1-hour bars built from the 1-minute bars (a different timeframe, labelled as such)."""
    _require_validated(validated)
    frame, dropped = _hourly_frame(validated.bars)
    regular, missing = _spacing_check(frame, HOURLY_MINUTES)       # a dropped partial hour leaves a hole too
    notes = {"partial_hours_dropped": dropped}
    if missing:
        notes["missing_hours"] = missing
    return BarView(KIND_HOURLY, validated.symbol, frame, HOURLY_MINUTES, regular,
                   "1-hour bars built from 1-minute bars; complete hours only" +
                   ("" if regular else "; WARNING: hours are missing, so the bars are not evenly spaced"),
                   notes=notes)


def make_all_views(validated: ValidatedBars) -> Dict[str, BarView]:
    """All four views in one dictionary, keyed by kind."""
    views = (marked_view(validated), all_bars_view(validated), trade_only_view(validated), hourly_view(validated))
    return {v.kind: v for v in views}


# ====================================================================== looking at time honestly
def rows_known_at(view: BarView, as_of: datetime) -> pd.DataFrame:
    """The rows whose bar had FULLY ENDED by `as_of` (a timezone-aware time). No peeking ahead.

    A row labelled t covers t .. t + bar_minutes, so it is known only when t + bar_minutes <= as_of.
    """
    stamp = pd.Timestamp(as_of)
    if stamp.tzinfo is None:
        raise ValueError("as_of must be timezone-aware (UTC)")
    ends = pd.to_datetime(view.bars["timestamp"], utc=True) + pd.Timedelta(minutes=view.bar_minutes)
    return view.bars[(ends <= stamp).to_numpy()]


def window_span_minutes(view: BarView, window: int) -> pd.Series:
    """How much real time the last `window` rows cover, per row (NaN until there are `window` rows).

    From the START of the oldest row in the window to the END of the newest. For evenly spaced
    1-minute bars this is simply `window`. For the trade-only view it is usually far more:
    20 trade-only rows are NOT 20 minutes.
    """
    if isinstance(window, bool) or not isinstance(window, int) or window < 1:
        raise ValueError("window must be a whole number of 1 or more")
    stamps = pd.Series(pd.to_datetime(view.bars["timestamp"], utc=True).to_numpy())
    oldest = stamps.shift(window - 1)
    span = ((stamps + pd.Timedelta(minutes=view.bar_minutes)) - oldest).dt.total_seconds() / 60.0
    return pd.Series(span.to_numpy(), index=pd.DatetimeIndex(stamps), name=f"span_minutes_{window}")


def view_summary(view: BarView) -> dict:
    """Plain numbers describing a view (for printing and tests)."""
    bars = view.bars
    flags = bars["has_trades"] if "has_trades" in bars.columns else mark_trades(bars)["has_trades"]
    rows = len(bars)
    without = int((~flags).sum())
    summary = {"kind": view.kind, "symbol": view.symbol, "rows": rows, "bar_minutes": view.bar_minutes,
               "regular_spacing": view.regular_spacing, "rows_with_trades": rows - without,
               "rows_without_trades": without, "share_without_trades": without / rows if rows else 0.0,
               "first_bar": bars["timestamp"].iloc[0], "last_bar": bars["timestamp"].iloc[-1]}
    if "minutes_since_previous_row" in bars.columns:
        gaps = bars["minutes_since_previous_row"].dropna()
        summary["median_gap_minutes"] = float(gaps.median()) if len(gaps) else float("nan")
        summary["max_gap_minutes"] = float(gaps.max()) if len(gaps) else float("nan")
    if "trade_minutes" in bars.columns:
        summary["avg_trade_minutes_per_bar"] = float(bars["trade_minutes"].mean())
    summary.update(view.notes)
    return summary
