"""
ema_crossover_lesson.py -- LESSON 2: where do a fast and a slow EMA cross? (hourly BTC/USD and ETH/USD)

EDUCATIONAL ONLY, READ-ONLY.
    * It reads saved bars, prints a table and writes nothing. No network, no API keys.
    * It is NOT a backtest. There is no position, no entry price, no fill and no profit or loss.
    * It creates, sends and suggests no orders and is connected to no trading code (a test checks that).
    * Nothing here changes the strategy draft. The fixed 12 / 26 periods are from TRADING_STRATEGIES.md.

    python -m src.learning.ema_crossover_lesson --symbol BTC/USD ETH/USD --start 2026-11-22 --end 2026-11-23
    python -m src.learning.ema_crossover_lesson --toy

The steps (each one reuses code that already exists and is unchanged):
    1. load_bars(...)                        saved 1-minute bars, checked by the data-quality gate
    2. hourly_view(...)                      1-hour bars built from the minutes (complete hours only)
    3. view.closes()                         the hourly close, labelled by the bar's START time (UTC)
    4. exponential_moving_average(close, p)  EMA 12 ("fast") and EMA 26 ("slow")
    5. gap = EMA12 - EMA26                   positive: fast above slow;  negative: fast below slow
    6. a crossover is the gap moving from one CLEAR side of zero to the other (rule in
       src/research/crossover_detection.py, updated 2026-11-25):
         BULLISH  the gap was clearly below zero and is now clearly above it    (fast moves above slow)
         BEARISH  the gap was clearly above zero and is now clearly below it    (fast moves below slow)
       A gap of exactly zero is a touch, not a side: it never signals. The first clear side only starts the
       memory (no signal), so a trend already running is ignored until a real crossover.

TIMING
    A bar labelled 14:00 covers 14:00:00 up to 15:00:00 UTC, so its close (and the crossover found
    on it) is only KNOWN at 15:00:00 UTC. That is the `signal_time` column.

WARM-UP
    The strategy draft allows no signal until 78 completed hourly bars exist (3 x the slow period),
    because the EMA starts from the first price and its early values are unreliable. Two days give 48 bars,
    so every crossover printed here is marked with * = "educational only: warm-up incomplete".

Compatible with Python 3.9+.
"""

import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional, Sequence

import pandas as pd

from src.data.data_quality import DataQualityError
from src.history.config import DEFAULT_HISTORY_CONFIG, SUPPORTED_SYMBOLS, HistoryConfig
from src.history.loader import load_bars
from src.history.store import HistoryError
from src.learning.moving_averages import exponential_moving_average
from src.research.crossover_detection import BEARISH, BULLISH, detect_crossovers
from src.research_views.bar_views import KIND_HOURLY, BarView, TradeFlagError, hourly_view

FAST_PERIOD = 12
SLOW_PERIOD = 26
WARMUP_MULTIPLE = 3                              # warm-up bars = 3 x slow period = 78


def warmup_bars_for(slow_period: int = SLOW_PERIOD) -> int:
    return WARMUP_MULTIPLE * slow_period


# ============================================================ 1. the crossover rule
# The rule lives in src/research/crossover_detection.py (BULLISH, BEARISH, detect_crossovers are imported above).
# Until 2026-11-24 this file had its own "previous <= 0 and now > 0" version; it gave false signals when the gap
# touched exactly zero and bounced back, so it was replaced by the shared, tested detector.


# ============================================================ 2. the lesson table
def crossover_table(view: BarView, fast_period: int = FAST_PERIOD, slow_period: int = SLOW_PERIOD) -> pd.DataFrame:
    """One row per hourly bar: close, both EMAs, their gap, trade minutes, warm-up status and any crossover."""
    if view.kind != KIND_HOURLY:
        raise ValueError("this lesson needs the hourly view (hourly_view); got " + repr(view.kind))
    if fast_period >= slow_period:
        raise ValueError("the fast period must be smaller than the slow period")
    bars = view.bars.reset_index(drop=True)
    starts = pd.to_datetime(bars["timestamp"], utc=True)
    steps = starts.diff().dropna()
    if (steps != pd.Timedelta(minutes=view.bar_minutes)).any():
        raise ValueError("an hour is missing between two bars. EMA values across a gap would be misleading; "
                         "the strategy draft restarts the warm-up after a gap, and this lesson refuses instead.")
    close = view.closes()
    fast = exponential_moving_average(close, fast_period).reset_index(drop=True)
    slow = exponential_moving_average(close, slow_period).reset_index(drop=True)
    warmup = warmup_bars_for(slow_period)
    count = pd.Series(range(1, len(bars) + 1))
    table = pd.DataFrame({
        "bar_start": starts,
        "signal_time": starts + pd.Timedelta(minutes=view.bar_minutes),
        "close": bars["close"].astype(float),
        "ema_fast": fast,
        "ema_slow": slow,
        "gap": fast - slow,
        "trade_minutes": bars["trade_minutes"].astype(int),
        "bars_so_far": count,
        "warmup_complete": count >= warmup,
        "crossover": detect_crossovers(fast, slow),
    })
    return table


def summarize(table: pd.DataFrame, slow_period: int = SLOW_PERIOD) -> dict:
    """Plain numbers about the table, including how many crossovers fall before the warm-up is complete."""
    marked = table[table["crossover"] != ""]
    both = table["gap"].notna() & table["gap"].shift(1).notna()
    return {
        "bars": len(table),
        "warmup_bars_needed": warmup_bars_for(slow_period),
        "warmup_complete_bars": int(table["warmup_complete"].sum()),
        "first_fast_bar": table.loc[table["ema_fast"].notna(), "bar_start"].min(),
        "first_slow_bar": table.loc[table["ema_slow"].notna(), "bar_start"].min(),
        "comparisons_possible": int(both.sum()),
        "bullish": int((marked["crossover"] == BULLISH).sum()),
        "bearish": int((marked["crossover"] == BEARISH).sum()),
        "crossovers_after_warmup": int(marked["warmup_complete"].sum()),
        "crossovers": marked,
    }


# ============================================================ 3. the invented worked example
def worked_example() -> dict:
    """The invented numbers from the lesson (NOT market data): one EMA update that creates a bullish crossover."""
    fast_alpha, slow_alpha = 2.0 / (FAST_PERIOD + 1), 2.0 / (SLOW_PERIOD + 1)
    previous_fast, previous_slow, new_close = 99.90, 100.00, 104.0
    new_fast = fast_alpha * new_close + (1 - fast_alpha) * previous_fast
    new_slow = slow_alpha * new_close + (1 - slow_alpha) * previous_slow
    previous_gap, new_gap = previous_fast - previous_slow, new_fast - new_slow
    return {"fast_alpha": fast_alpha, "slow_alpha": slow_alpha, "previous_fast": previous_fast,
            "previous_slow": previous_slow, "new_close": new_close, "new_fast": new_fast, "new_slow": new_slow,
            "previous_gap": previous_gap, "new_gap": new_gap, "bullish": previous_gap < 0 < new_gap}


def format_worked_example(ex: dict) -> str:
    return "\n".join([
        "WORKED EXAMPLE (invented numbers, not market data)",
        f"  alpha fast = 2/13 = {ex['fast_alpha']:.4f}    alpha slow = 2/27 = {ex['slow_alpha']:.4f}",
        f"  previous bar: fast {ex['previous_fast']:.2f}, slow {ex['previous_slow']:.2f}  -> gap {ex['previous_gap']:+.2f} (fast below slow)",
        f"  new close {ex['new_close']:.2f}",
        f"  new fast = {ex['fast_alpha']:.4f} x {ex['new_close']:.0f} + {1 - ex['fast_alpha']:.4f} x {ex['previous_fast']:.2f} = {ex['new_fast']:.2f}",
        f"  new slow = {ex['slow_alpha']:.4f} x {ex['new_close']:.0f} + {1 - ex['slow_alpha']:.4f} x {ex['previous_slow']:.2f} = {ex['new_slow']:.2f}",
        f"  new gap {ex['new_gap']:+.2f}: the gap was clearly below zero and is now clearly above it -> {BULLISH if ex['bullish'] else 'no crossover'} crossover",
    ])


# ============================================================ 4. printing
def _num(x, fmt) -> str:
    return "-" if pd.isna(x) else format(x, fmt)


def format_lesson(symbol: str, table: pd.DataFrame, gate_counts: dict, show_all: bool = False) -> str:
    info = summarize(table)
    lines = [f"=== {symbol}: EMA {FAST_PERIOD} vs EMA {SLOW_PERIOD} on hourly bars (educational, read-only) ===",
             f"Data-quality gate: " + ", ".join(f"{k}={v}" for k, v in gate_counts.items()),
             f"Hourly bars: {info['bars']}.  Warm-up needs {info['warmup_bars_needed']} bars; "
             f"bars past the warm-up: {info['warmup_complete_bars']}",
             f"First EMA {FAST_PERIOD} value: bar {info['first_fast_bar']:%Y-%m-%d %H:%M}   "
             f"First EMA {SLOW_PERIOD} value: bar {info['first_slow_bar']:%Y-%m-%d %H:%M}   (UTC)", ""]
    shown = table if show_all else table[table["ema_slow"].notna()]
    lines.append(f"{'bar start (UTC)':<17}{'known at':>7}  {'close':>10} {'EMA12':>10} {'EMA26':>10} {'gap':>8} {'trade min':>9}  crossover")
    for _, r in shown.iterrows():
        mark = ""
        if r["crossover"]:
            mark = r["crossover"] + ("" if r["warmup_complete"] else "*")
        lines.append(f"{r['bar_start']:%m-%d %H:%M}        {r['signal_time']:%H:%M}  {_num(r['close'], ',.2f'):>10} "
                     f"{_num(r['ema_fast'], ',.2f'):>10} {_num(r['ema_slow'], ',.2f'):>10} {_num(r['gap'], '+.2f'):>8} "
                     f"{r['trade_minutes']:>5}/60   {mark}")
    if not show_all:
        lines.append(f"(rows before the first EMA {SLOW_PERIOD} value are hidden; use --all-rows to see them)")
    lines += ["", f"Crossovers seen: {info['bullish']} bullish, {info['bearish']} bearish "
                  f"(out of {info['comparisons_possible']} bars where one could be detected)."]
    for _, r in info["crossovers"].iterrows():
        note = "" if r["warmup_complete"] else "   * educational only: warm-up incomplete"
        lines.append(f"  {r['crossover']:<8} on bar {r['bar_start']:%m-%d %H:%M}, known at {r['signal_time']:%m-%d %H:%M} UTC{note}")
    lines.append(f"Crossovers after the warm-up was complete: {info['crossovers_after_warmup']}")
    return "\n".join(lines)


CLOSING_NOTE = "\n".join([
    "IMPORTANT",
    "  * * = educational only. The 78-bar warm-up is not complete, so under the strategy draft none of these would be allowed.",
    "  * Two days (48 hourly bars) are far too little to judge this strategy. A handful of crossovers says nothing about",
    "    whether it works. No backtest was run and no profit or loss was calculated.",
    "  * 'trade min' = minutes in that hour that had trades. Low numbers mean the hour's prices are mostly quote-based.",
    "  * A crossover describes the past. It is not a trading signal.",
])


# ============================================================ 5. command line
def _parse_day(text: str) -> date:
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2026-11-23")


def main(argv: Optional[Sequence[str]] = None, now: Optional[datetime] = None) -> int:
    parser = argparse.ArgumentParser(description="Lesson 2: EMA 12 / EMA 26 crossovers on hourly bars (read-only).")
    parser.add_argument("--symbol", nargs="+", default=["BTC/USD"], choices=SUPPORTED_SYMBOLS)
    parser.add_argument("--start", type=_parse_day, help="first UTC day, e.g. 2026-11-22")
    parser.add_argument("--end", type=_parse_day, help="last UTC day (inclusive)")
    parser.add_argument("--root", default=str(DEFAULT_HISTORY_CONFIG.root))
    parser.add_argument("--all-rows", action="store_true", help="also show the rows before the first EMA 26 value")
    parser.add_argument("--toy", action="store_true", help="print the invented worked example and exit")
    args = parser.parse_args(argv)

    if args.toy:
        print(format_worked_example(worked_example()))
        return 0
    if args.start is None or args.end is None:
        parser.error("--start and --end are required (or use --toy)")
    blocks: List[str] = []
    try:
        for symbol in args.symbol:
            validated = load_bars(symbol, args.start, args.end, HistoryConfig(root=Path(args.root)), now=now)
            table = crossover_table(hourly_view(validated))
            blocks.append(format_lesson(symbol, table, validated.report.counts(), show_all=args.all_rows))
    except (HistoryError, DataQualityError, TradeFlagError, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 2
    print("\n\n".join(blocks))
    print("\n" + CLOSING_NOTE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
