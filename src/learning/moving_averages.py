"""
moving_averages.py -- LESSON 1: Simple (SMA) and Exponential (EMA) Moving Averages.

EDUCATIONAL ONLY.
    * It reads a saved CSV of historical BTC/USD bars. No internet, no API keys.
    * It never creates, sends or suggests orders. Nothing here is a trade signal.
    * It is not connected to any trading code, and a test checks that.

What is a moving average?
    Prices jump around from bar to bar. A moving average smooths them by replacing
    each price with an average of the most recent prices. The "window" slides forward
    one bar at a time, which is why it is called "moving".

    Example, closing prices 10, 12, 14, 16, 18 and a period of 3:
        average of (10, 12, 14) = 12      <- first value we can compute
        average of (12, 14, 16) = 14
        average of (14, 16, 18) = 16

    The first (period - 1) bars have no value, because there are not yet enough
    prices to average. We show them as NaN ("not a number" = empty) on purpose.

The two kinds we learn here
    SMA  gives every price in the window the SAME weight.
    EMA  gives RECENT prices MORE weight; old prices fade away gradually.

A very important rule: NO PEEKING AT THE FUTURE (look-ahead bias)
    The value on any bar may only use that bar and earlier bars. Everything in this file
    follows that rule, and a test proves it by changing the last price and checking that
    no earlier value moves.

Compatible with Python 3.9+.
"""

import math
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Iterable, Tuple

import pandas as pd

from src.data.data_quality import DEFAULT_CONFIG, ValidatedBars, require_valid_bars

# This lesson is deliberately limited to ONE symbol and ONE bar size.
LESSON_SYMBOL = "BTC/USD"
LESSON_BAR_SECONDS = 3600                      # 1-hour bars: 10 bars = 10 hours
DEFAULT_SAMPLE_PATH = Path("data/sample/btcusd_1h_sample.csv")


# ============================================================ 1. loading (through the safety gate)
def load_historical_btc_bars(csv_path=DEFAULT_SAMPLE_PATH, symbol: str = LESSON_SYMBOL) -> ValidatedBars:
    """Read saved BTC/USD hourly bars and pass them through our data-quality gate.

    Why the gate? Our project rule: market data must be checked BEFORE anything uses it.
    If the file is broken (duplicates, wrong order, bad prices, no UTC) the gate raises
    DataQualityError and we stop, instead of quietly calculating on bad numbers.

    "Judged as of": for historical data we pretend it is one hour after the last bar
    closed, so every bar counts as long finished. The freshness check is skipped
    (require_fresh=False) because old data is supposed to be old. The report says so.

    We use the gate's default settings, including the unchanged 60 s finalization delay;
    only the bar size (3600 s) is told to match hourly bars.
    """
    if symbol != LESSON_SYMBOL:
        raise ValueError(f"this lesson only uses {LESSON_SYMBOL}; got {symbol!r}")
    bars = pd.read_csv(csv_path)
    if bars.empty:
        raise ValueError(f"{csv_path} contains no rows")
    last_start = pd.to_datetime(bars["timestamp"], utc=True).max()
    judged_as_of = (last_start + timedelta(seconds=2 * LESSON_BAR_SECONDS)).to_pydatetime()
    config = replace(DEFAULT_CONFIG, bar_interval_seconds=LESSON_BAR_SECONDS)
    return require_valid_bars(bars, symbol, config, now=judged_as_of, require_fresh=False)


def closing_prices(validated: ValidatedBars) -> pd.Series:
    """Pull out the CLOSE price of each bar, labelled by the bar's start time (UTC).

    We use the close because it is the last price of each hour, and that is the usual
    input for moving averages.
    """
    bars = validated.bars
    return pd.Series(bars["close"].to_numpy(dtype=float),
                     index=pd.DatetimeIndex(bars["timestamp"]), name="close")


# ============================================================ 2. the two averages
def _check_inputs(prices: pd.Series, period: int) -> None:
    if not isinstance(prices, pd.Series):
        raise TypeError("prices must be a pandas Series")
    if isinstance(period, bool) or not isinstance(period, int) or period < 1:
        raise ValueError("period must be a whole number of 1 or more")
    if prices.isna().any():
        raise ValueError("prices contain missing values; an average would silently be wrong")
    if not all(math.isfinite(float(v)) for v in prices):
        raise ValueError("prices must all be finite numbers")


def simple_moving_average(prices: pd.Series, period: int) -> pd.Series:
    """SMA: the plain average of the last `period` prices.

        SMA(t) = (price[t] + price[t-1] + ... + price[t-period+1]) / period

    pandas does the sliding for us with rolling(period).mean(). It looks only backwards,
    so there is no peeking at the future. The first (period - 1) values are NaN.
    """
    _check_inputs(prices, period)
    return prices.rolling(window=period, min_periods=period).mean().rename(f"sma_{period}")


def exponential_moving_average(prices: pd.Series, period: int) -> pd.Series:
    """EMA: an average that gives newer prices more weight.

        alpha  = 2 / (period + 1)                  <- "how much the newest price counts"
        EMA(t) = alpha * price[t] + (1 - alpha) * EMA(t-1)

    Reading the formula: today's EMA is a blend of today's price and yesterday's EMA.
    For period 10, alpha is 2/11 (about 0.18): each new price takes about 18% of the weight and
    the older history keeps 82%. A shorter period means a bigger alpha and a faster average.

    The first EMA has no previous EMA, so (like many charting programs) we start it from
    the first price. That makes the early values unreliable. The first (period - 1)
    values are hidden as NaN as a warning, and even after that the start-up effect
    fades only gradually. Treat the first few EMA values with extra suspicion.
    """
    _check_inputs(prices, period)
    return prices.ewm(span=period, adjust=False, min_periods=period).mean().rename(f"ema_{period}")


def exponential_moving_average_by_hand(prices: pd.Series, period: int) -> pd.Series:
    """The SAME EMA written as a plain loop, so you can see exactly what pandas does.

    Tests check that this and the pandas version agree. Read this one to learn;
    use the pandas one for real work.
    """
    _check_inputs(prices, period)
    alpha = 2.0 / (period + 1)
    values = []
    previous = None
    for position, price in enumerate(prices.to_numpy(dtype=float)):
        previous = price if previous is None else alpha * price + (1.0 - alpha) * previous
        values.append(previous if position + 1 >= period else float("nan"))
    return pd.Series(values, index=prices.index, name=f"ema_{period}")


# ============================================================ 3. a table for reading
def build_average_table(prices: pd.Series, periods: Iterable[int] = (10, 20)) -> pd.DataFrame:
    """One table: the close, then SMA and EMA for each period.

    Extra columns `close_vs_sma_<n>_pct` show how far the close is above (+) or below (-)
    the average, in percent. They DESCRIBE the past. They are not signals.
    """
    table = pd.DataFrame({"close": prices.astype(float)})
    for period in periods:
        table[f"sma_{period}"] = simple_moving_average(prices, period)
        table[f"ema_{period}"] = exponential_moving_average(prices, period)
        table[f"close_vs_sma_{period}_pct"] = (table["close"] / table[f"sma_{period}"] - 1.0) * 100.0
    return table


def describe_position(close: float, average: float) -> str:
    """Plain-English description of where the close sits relative to an average."""
    if math.isnan(average):
        return "not enough history yet"
    if close > average:
        return "above"
    if close < average:
        return "below"
    return "equal to"
