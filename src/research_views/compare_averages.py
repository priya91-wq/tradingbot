"""
compare_averages.py -- the SAME moving average on different research views. Read-only.

    python -m src.research_views.compare_averages --symbol ETH/USD --start 2026-11-22 --end 2026-11-23
    python -m src.research_views.compare_averages --toy        # tiny made-up example, no files needed

RESEARCH ONLY: no network, no API keys, no orders, nothing is written. The averages come from
the existing, unchanged functions in src/learning/moving_averages.py.

WHAT YOU SEE
    A  all minutes          "20" means 20 minutes (some are quote-only minutes)
    B  trade-only rows      "20" means 20 rows that had trades -- possibly hours apart
    D  hourly bars          "20" means 20 hours (a different timeframe, listed separately)
    (View C has the same prices as A; it only adds the has_trades marker, so it is not repeated.)

The averages are printed AS OF one moment. Only bars that had fully ended by then are used.
Neither view is "the right one". They answer slightly different questions.

Using the default research view in your own pandas code (in memory, nothing saved):

    from datetime import date
    from src.history.loader import load_bars
    from src.research_views.bar_views import marked_view
    view = marked_view(load_bars("ETH/USD", date(2026, 11, 22), date(2026, 11, 23)))
    bars = view.bars                                  # has the extra column `has_trades`
    print(bars["has_trades"].mean())                  # share of minutes that had trades
"""

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional, Sequence

import pandas as pd

from src.data.data_quality import DataQualityError
from src.history.config import DEFAULT_HISTORY_CONFIG, SUPPORTED_SYMBOLS, HistoryConfig
from src.history.loader import load_bars
from src.history.store import HistoryError
from src.learning.moving_averages import exponential_moving_average, simple_moving_average
from src.research_views.bar_views import (BarView, TradeFlagError, _hourly_frame, _trade_only_frame,
                                          hourly_view, marked_view, make_all_views, mark_trades,
                                          rows_known_at, trade_only_view, view_summary,
                                          window_span_minutes, KIND_ALL, KIND_HOURLY, KIND_TRADE_ONLY)

LABELS = {KIND_ALL: "A  all minutes", KIND_TRADE_ONLY: "B  trade-only rows", KIND_HOURLY: "D  hourly bars"}
UNITS = {KIND_ALL: "minutes", KIND_TRADE_ONLY: "trade rows", KIND_HOURLY: "hours"}


# ====================================================================== the numbers
def _row_stats(view: BarView, period: int, as_of: datetime) -> dict:
    """SMA and EMA of the newest `period` rows known at `as_of`, and what those rows really cover."""
    known = rows_known_at(view, as_of)
    row = {"kind": view.kind, "rows_known": len(known), "period": period}
    if len(known) < period:
        row.update(enough_history=False, sma=float("nan"), ema=float("nan"), last_bar=None,
                   window_minutes=float("nan"), trade_backed_share=float("nan"))
        return row
    prices = BarView(view.kind, view.symbol, known, view.bar_minutes, view.regular_spacing, "").closes()
    sma = float(simple_moving_average(prices, period).iloc[-1])
    ema = float(exponential_moving_average(prices, period).iloc[-1])
    sub = BarView(view.kind, view.symbol, known.reset_index(drop=True), view.bar_minutes, view.regular_spacing, "")
    span = float(window_span_minutes(sub, period).iloc[-1])
    if "trade_minutes" in known.columns:           # hourly bars: share of the MINUTES inside the hours that had trades
        share = float(known["trade_minutes"].iloc[-period:].sum() / (period * view.bar_minutes))
    else:                                          # minute rows: share of rows that had trades
        flags = known["has_trades"] if "has_trades" in known.columns else mark_trades(known)["has_trades"]
        share = float(flags.iloc[-period:].mean())
    row.update(enough_history=True, sma=sma, ema=ema, last_bar=known["timestamp"].iloc[-1],
               window_minutes=span, trade_backed_share=share)
    return row


def build_comparison(all_view: BarView, trade_view: BarView, hourly: BarView, period: int, as_of: datetime) -> dict:
    """Everything the report prints, as plain numbers (so tests can check them)."""
    snapshot = [_row_stats(v, period, as_of) for v in (all_view, trade_view, hourly)]
    return {"as_of": as_of, "period": period, "snapshot": snapshot,
            "range_difference": difference_over_range(all_view, trade_view, period),
            "trade_window_span": _span_stats(trade_view, period)}


def difference_over_range(all_view: BarView, trade_view: BarView, period: int) -> dict:
    """At every moment that has trades, how far apart are the A-based and B-based averages?

    Each value uses only rows up to that moment (no look-ahead). Compared on the same timestamps.
    """
    prices_all, prices_trade = all_view.closes(), trade_view.closes()
    result = {}
    for name, fn in (("sma", simple_moving_average), ("ema", exponential_moving_average)):
        gap = (fn(prices_all, period).reindex(prices_trade.index) - fn(prices_trade, period)).dropna()
        pct = (gap.abs() / prices_trade.reindex(gap.index) * 100.0) if len(gap) else gap
        result[name] = {"points": int(len(gap)),
                        "mean_abs_gap": float(gap.abs().mean()) if len(gap) else float("nan"),
                        "max_abs_gap": float(gap.abs().max()) if len(gap) else float("nan"),
                        "mean_abs_gap_pct": float(pct.mean()) if len(gap) else float("nan")}
    return result


def _span_stats(trade_view: BarView, period: int) -> dict:
    span = window_span_minutes(trade_view, period).dropna()
    return {"median": float(span.median()) if len(span) else float("nan"),
            "max": float(span.max()) if len(span) else float("nan")}


# ====================================================================== the tiny made-up example
def toy_example() -> dict:
    """The small example from the lesson (invented prices, NOT market data). 3-row averages at minute 8."""
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    closes = [100, 102, 104, 106, 108, 110, 112, 114]
    traded = {1, 5, 8}                                   # minutes that had trades
    rows = []
    for minute, close in enumerate(closes, start=1):
        has = minute in traded
        rows.append({"timestamp": start + timedelta(minutes=minute - 1), "open": close, "high": close, "low": close,
                     "close": float(close), "volume": 1.0 if has else 0.0, "trade_count": 1 if has else 0,
                     "vwap": float(close)})
    frame = pd.DataFrame(rows)
    all_view = BarView(KIND_ALL, "TOY", mark_trades(frame), 1, True, "toy")
    trade_view = BarView(KIND_TRADE_ONLY, "TOY", _trade_only_frame(frame), 1, False, "toy")
    return {"closes": closes, "traded_minutes": sorted(traded),
            "sma3_all": float(simple_moving_average(all_view.closes(), 3).iloc[-1]),
            "sma3_trade_only": float(simple_moving_average(trade_view.closes(), 3).iloc[-1]),
            "span_all_minutes": float(window_span_minutes(all_view, 3).iloc[-1]),
            "span_trade_only_minutes": float(window_span_minutes(trade_view, 3).iloc[-1])}


# ====================================================================== printing
def _n(x, digits=2) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{x:,.{digits}f}"


def format_toy(toy: dict) -> str:
    return "\n".join([
        "TOY EXAMPLE (invented numbers, not market data): 3-row SMA at minute 8",
        f"  closes by minute: {toy['closes']}",
        f"  minutes that had trades: {toy['traded_minutes']} (the others are quote-only)",
        f"  A all rows : SMA3 = {_n(toy['sma3_all'], 3)}  covers {_n(toy['span_all_minutes'], 0)} minutes",
        f"  B trade-only: SMA3 = {_n(toy['sma3_trade_only'], 3)}  covers {_n(toy['span_trade_only_minutes'], 0)} minutes",
    ])


def format_report(symbol: str, summaries: Dict[str, dict], comparison: dict) -> str:
    lines = [f"{symbol}  -- research views compared (read-only, in memory)", "", "VIEWS"]
    for kind in (KIND_ALL, KIND_TRADE_ONLY, KIND_HOURLY):
        s = summaries[kind]
        spacing = "even spacing" if s["regular_spacing"] else (
            f"UNEVEN spacing (median gap {_n(s.get('median_gap_minutes'), 0)} min, longest {_n(s.get('max_gap_minutes'), 0)} min)")
        extra = f", partial hours dropped: {s['partial_hours_dropped']}" if "partial_hours_dropped" in s else ""
        lines.append(f"  {LABELS[kind]:<20} {s['rows']:>5} rows, {s['rows_without_trades']} without trades "
                     f"({s['share_without_trades']:.0%}); {spacing}{extra}")
    period = comparison["period"]
    lines += ["", f"AVERAGES with period {period}, as of {comparison['as_of']:%Y-%m-%d %H:%M} UTC (only bars that had ended by then)"]
    lines.append(f"  {'view':<20} {'SMA':>11} {'EMA':>11}  {'window covers':>18}  {'minutes with trades':>20}")
    for row in comparison["snapshot"]:
        label = LABELS[row["kind"]]
        if not row["enough_history"]:
            lines.append(f"  {label:<20} not enough history ({row['rows_known']} rows known, need {period})")
            continue
        cover = f"{_n(row['window_minutes'], 0)} min"
        lines.append(f"  {label:<20} {_n(row['sma']):>11} {_n(row['ema']):>11}  {cover:>18}  {row['trade_backed_share']:>19.0%}")
    span = comparison["trade_window_span"]
    lines += ["", f"B: {period} trade-only rows are NOT {period} minutes. They covered a median of {_n(span['median'], 0)} "
                  f"minutes (longest {_n(span['max'], 0)}) over this range.",
              "", f"A vs B over the whole range, at every moment that had trades (period {period}):"]
    for name in ("sma", "ema"):
        d = comparison["range_difference"][name]
        lines.append(f"  {name.upper()}: {d['points']} moments, average gap {_n(d['mean_abs_gap'])} "
                     f"({_n(d['mean_abs_gap_pct'], 3)}% of price), largest gap {_n(d['max_abs_gap'])}")
    lines += ["", "Reading this: neither view is 'correct'. A is evenly timed but partly built from quote prices;",
              "B is trade prices only but irregular in time; D is a different timeframe whose hours can",
              "still contain many quote-only minutes (see 'minutes with trades'). None of this is a trading signal."]
    return "\n".join(lines)


# ====================================================================== command line
def _parse_day(text: str) -> date:
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2026-11-23")


def _parse_as_of(text: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a time like 2026-11-23T13:59")
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def main(argv: Optional[Sequence[str]] = None, now: Optional[datetime] = None) -> int:
    parser = argparse.ArgumentParser(description="Compare moving averages on research views of saved bars (read-only).")
    parser.add_argument("--symbol", default="BTC/USD", choices=SUPPORTED_SYMBOLS)
    parser.add_argument("--start", type=_parse_day, help="first UTC day, e.g. 2026-11-22")
    parser.add_argument("--end", type=_parse_day, help="last UTC day (inclusive)")
    parser.add_argument("--period", type=int, default=20, help="average period in ROWS of each view (default 20)")
    parser.add_argument("--as-of", type=_parse_as_of, help="UTC time to compute at, e.g. 2026-11-23T13:59 (default: end of data)")
    parser.add_argument("--root", default=str(DEFAULT_HISTORY_CONFIG.root))
    parser.add_argument("--toy", action="store_true", help="print the tiny made-up example and exit")
    args = parser.parse_args(argv)

    if args.toy:
        print(format_toy(toy_example()))
        return 0
    if args.start is None or args.end is None:
        parser.error("--start and --end are required (or use --toy)")
    if args.period < 2:
        parser.error("--period must be 2 or more")
    try:
        validated = load_bars(args.symbol, args.start, args.end, HistoryConfig(root=Path(args.root)), now=now)
        views = make_all_views(validated)
        all_view, trade_view, hourly = views[KIND_ALL], views[KIND_TRADE_ONLY], views[KIND_HOURLY]
        end_of_data = (pd.to_datetime(all_view.bars["timestamp"], utc=True).max() + pd.Timedelta(minutes=1)).to_pydatetime()
        as_of = args.as_of or end_of_data
        comparison = build_comparison(all_view, trade_view, hourly, args.period, as_of)
    except (HistoryError, DataQualityError, TradeFlagError, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 2
    summaries = {kind: view_summary(view) for kind, view in views.items()}
    print(format_report(args.symbol, summaries, comparison))
    return 0


if __name__ == "__main__":
    sys.exit(main())
