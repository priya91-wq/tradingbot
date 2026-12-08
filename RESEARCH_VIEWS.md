# Research Views: handling no-trade (zero-volume) bars

Status: built and tested (2026-11-24). Research only: no orders, no trading, no network, no files written.

## The problem
A 1-minute bar with `trade_count = 0` (and `volume = 0`) means no trade happened that minute. Alpaca still prints the bar, with prices derived from quotes (we believe the bid/ask midpoint; Alpaca's own wording was not re-checked on 2026-11-24). Those prices are quotes, not executed trades.

Facts from our saved data (22-23 Nov 2026, 2,880 bars per symbol):
- BTC/USD: 1,695 bars (59%) have no trades. ETH/USD: 2,480 (86%).
- Volume is zero exactly when trade_count is zero, in every bar, in both symbols.
- No-trade bars are not flat: none has open = high = low = close. The `vwap` of a no-trade bar is not a trade average.

## The rule
`has_trades = trade_count > 0`. If volume and trade_count ever disagree, or a value is empty or negative, the code raises `TradeFlagError`. (The data-quality gate only warns about a disagreement; research code stops.)

## The views (all built in memory from `ValidatedBars`; the CSV files are never touched)
| View | Function | Rows | Spacing | Use |
|---|---|---|---|---|
| A | `all_bars_view` | every bar as saved | even, 1 min | baseline |
| B | `trade_only_view` | only `has_trades` rows | **uneven**; column `minutes_since_previous_row` | comparison |
| **C** | `marked_view` | every bar plus `has_trades` | even, 1 min | **default research view** |
| D | `hourly_view` | 1-hour bars built from minutes | even, 60 min | separate, labelled comparison |

`make_all_views(validated)` returns all four. Each view is a `BarView` (kind, symbol, bars, bar_minutes, regular_spacing, description). `view.require_regular_spacing()` raises `IrregularSpacingError` for View B, and `window_span_minutes(view, n)` shows how much real time n rows cover.

### How hourly bars are built (View D)
open = open of the first minute; high = highest high; low = lowest low; close = close of the last minute; volume and trade_count = sums; vwap = volume-weighted average of minute vwaps using only minutes that had volume (empty if the hour had none). Only hours with all 60 minutes are kept; partial hours are dropped and counted (`notes["partial_hours_dropped"]`), never filled. Columns `minutes_in_bar` and `trade_minutes` show how much of each hour was trade-backed. For BTC/USD on 22-23 Nov this construction matched Alpaca's own hourly bars exactly.

Why hourly bars have fewer empty bars: an hour is empty only if all 60 minutes had no trades. But an hourly bar can still contain many quote-only minutes: its open, high, low and close may come from quotes. For ETH/USD only about 14% of minutes in the last 20 hours (to 14:00 UTC, 23 Nov) had trades. Hourly bars are a different timeframe, not automatically more reliable.

## Spacing flag (fixed 2026-11-25)
`regular_spacing` is computed from the real timestamps. If minute bars are missing (views A and C) or a whole or partial hour is missing (view D), it is False, `require_regular_spacing()` raises, and `notes` gains `missing_rows` / `missing_hours`. Before this fix the flag was always True for those views. Code that needs evenly spaced bars must also cut the data at gaps (see `continuous_segments` in `src/research/crossover_detection.py`).

## No peeking at the future
`rows_known_at(view, as_of)` returns only rows whose bar had fully ended by `as_of` (an hourly bar labelled 12:00 is hidden until 13:00).

## Commands (read-only)
```
python -m src.research_views.compare_averages --toy
python -m src.research_views.compare_averages --symbol ETH/USD --start 2026-11-22 --end 2026-11-23 [--period 20] [--as-of 2026-11-23T14:00]
```
Pandas use (nothing saved):
```
from datetime import date
from src.history.loader import load_bars
from src.research_views.bar_views import marked_view
bars = marked_view(load_bars("ETH/USD", date(2026, 11, 22), date(2026, 11, 23))).bars
print(bars["has_trades"].mean())
```

## Toy example (invented numbers) and a real one
3-row SMA at minute 8, closes 100,102,...,114, trades only in minutes 1, 5, 8: A = 112.0 (covers 3 minutes), B = 107.33 (covers 8 minutes).
Real, ETH/USD 20-row SMA as of 14:00 UTC 23 Nov: A 1,734.40 (covers 20 min); B 1,729.21 (covers 128 min); D 1,723.76 (covers 20 hours). Over both days B's 20 rows covered a median of 142 minutes, longest 256. A vs B differed by 6.93 on average (0.4% of price), up to 42.12.

## Limits and cautions
- This describes the data. It does not say which view makes a better strategy; that needs backtests.
- Tiny trades (one trade of 0.003 ETH) make a bar "trade-backed" without making it representative.
- Two days of data only. Nothing here is a trading signal.

## Not changed
Original CSV and meta files, the data-quality validator, the downloader and loader, `src/learning/moving_averages.py`, experiment code and output, the 60 s finalization delay.

## Files
`src/research_views/{__init__,bar_views,compare_averages}.py`, `tests/test_research_views.py` (38 tests).
