# Trading Strategies — Research Specification

## Purpose
This document defines strategies as testable hypotheses. No strategy is assumed profitable. Each strategy must have precise rules, realistic cost assumptions, out-of-sample evaluation and documented limitations before it is considered for paper trading.

## Common research rules
- Use only data that would have been available at the decision time.
- Define whether a signal is calculated at candle close and whether an order is simulated at the next candle open or another defensible price.
- Never use the same candle's final close to decide and also assume execution at that already-known close unless the simulation explicitly models a feasible execution.
- Include fees, spread and slippage assumptions.
- Track missing candles, duplicates, timezone, symbol, timeframe and data source.
- Keep a final holdout period untouched until strategy design is complete.
- Compare with buy-and-hold and a no-trade/cash baseline where appropriate.
- Report trade count and uncertainty; a small number of trades is weak evidence.
- Do not optimize dozens of parameters against one historical period.

## Strategy 1 — EMA trend crossover
**Hypothesis:** A faster EMA crossing above a slower EMA may identify upward momentum; crossing below may indicate weakening momentum.

- Inputs: close prices, fast EMA, slow EMA.
- Research signal: fast EMA crosses above slow EMA = potential long entry; crosses below = potential exit.
- Research variants: test a small, predeclared set of parameter pairs and timeframes.
- Risks: lagging signals, whipsaws in sideways markets, late entries/exits.
- Learn: rolling calculations, crossover detection, signal timing.

### Strategy 1 — detailed draft specification (v0.3, 2026-12-07)
**Change from v0.2 (2026-12-07):** (1) the simulated fill is now the first 1-minute bar at or after signal time + 60 seconds, not the next hourly open; (2) quote-based fills and the spread are handled explicitly; (3) the simulation settings, the stop-loss decision, the forced-close rule, the data plan and the holdout rule are recorded; (4) what is still undecided is listed at the end. The crossover rule, the 78-bar warm-up and the missing-hour cutting are unchanged. The v0.2 text is kept in `_doc_backups_20261207/TRADING_STRATEGIES.md`.
**Earlier change (v0.1 to v0.2, 2026-11-25):** exact-zero gap handling and missing-hour cutting.
**Labels used below:** *Approved* = approved by you in the 2026-12-07 review. *Proposed* = suggested, not yet approved. *Open* = not decided, or needs research.

**Status:** DRAFT approved for research only. No strategy code exists yet. This is a hypothesis to test, not a claim that it works or is profitable. Parameters are fixed starting values, not optimized.

**Scope and boundaries**
- Research and backtesting only. No orders, no trading connections, no paper or live trading.
- Long-only, spot-only. No shorting, no leverage, no derivatives.
- Risk controls (position sizing, stop-loss, exposure limits) are a later phase. Until then the backtest assumes one simple, fixed position size, declared before the run.

**Data and timeframe**
- Assets: BTC/USD and ETH/USD, tested separately.
- Source: our saved 1-minute bars (`data/history/`), loaded through the data-quality gate, then turned into hourly bars with the research view `hourly_view` (see `RESEARCH_VIEWS.md`). Only complete hours (all 60 minutes present) are used.
- Timeframe: 1 hour for the first test. A 4-hour version is a later comparison, to see whether slower signals reduce false crossovers.
- **Data plan (Approved 2026-12-07; the download itself is NOT yet approved):** BTC/USD and ETH/USD, 1-minute bars, UTC days 2026-06-07 to 2026-12-06 inclusive (183 days). Chronological split: in-sample 2026-06-07 to 2026-09-24 (110 days), validation 2026-09-25 to 2026-10-30 (36 days), holdout 2026-10-31 to 2026-12-06 (37 days). The days 2026-11-22 and 2026-11-23 are already saved. Whether Alpaca returns data back to June is unconfirmed; the first download run (the oldest 14 days) would test that.
- **Holdout protection (Approved 2026-12-07).** The holdout period (2026-10-31 to 2026-12-06) is a PARTIALLY EXPOSED holdout, not a pristine one. The approved dates and 60/20/20 split are unchanged; only the download sequence changed.
  1. **Exposure disclosure.** Known exposures inside the holdout window: (a) the BTC/USD hourly sample for 2026-11-19 to 2026-11-24 (Lesson 1: moving averages); (b) both symbols' 1-minute bars for 2026-11-22 and 2026-11-23 and their EMA gaps (Lesson 2: 0 crossovers, fast EMA above slow throughout); (c) live bars recorded by the bar-revision experiment between 2026-11-23 and 2026-12-02, analysed for revision timing only. No strategy result, signal count or performance number was derived from any of them. This list is repeated whenever holdout results are presented. The November data must not be treated as untouched merely because the remaining holdout download is deferred.
  2. **Deferred download.** Initially download only 2026-06-07 through 2026-10-30 (146 days, 292 symbol-days). The existing 2026-11-22 and 2026-11-23 files stay on disk, untouched. The holdout period is NOT downloaded until the design is frozen and the download is separately approved. Approval of this protection plan is not approval of the 146-day download, which needs its own go-ahead.
  3. **Code guard, design approved 2026-12-08 (Option A; implementation NOT authorized yet):**
     - Backtest and strategy-research code must read saved history only through a separate guarded data-access function.
     - That function refuses any data dated on or after 2026-10-31 until an explicit, recorded unlock.
     - It fails closed: if the unlock record is missing, malformed or ambiguous, access is refused. Uncertainty is never read as permission.
     - Tests must detect backtest or strategy code that imports `load_bars` directly or reads saved data files directly.
     - The existing lesson scripts, the November exercises (22-23 Nov) and the BTC/USD sample CSV (19-24 Nov) remain lesson-only. They are not changed, are disclosed as exposures, and are never used as untouched backtest input.
     - Implementation needs its own approval. The format of the unlock record is still to be designed.
  4. **Freeze record.** Before unlocking, record the exact specification version and the freeze date. The holdout is evaluated once. Any design change after its results are seen ends its untouched status.
  5. **Holdout-derived information.** Charts, benchmarks, crossover counts and descriptive statistics for the holdout are withheld until unlock.
- **Indicator continuity across periods (Approved 2026-12-08):**
  - The EMA state, the warm-up count and the remembered crossover side continue across the in-sample, validation and holdout boundaries.
  - They reset only at genuine data gaps.
  - Calculations are strictly chronological and use only data available up to that point. No future-period price is used for an earlier indicator value.
  - Each trade is attributed to the period of its entry signal.
  - A position is not closed automatically because a period boundary occurs.
  - A position still open at the end of the available dataset is reported under the fill-minute rule (`UNFILLED`, reported separately).
  - The initial backtest stops at 2026-10-30. The existing November lesson data (22-23 Nov, and the 19-24 Nov BTC/USD sample) never enters the strategy's EMA calculations. When the holdout is separately unlocked, its indicators continue chronologically from the preceding data.
  - Expected effect: a position open on 2026-10-30 is `UNFILLED` in the earlier run but has a real exit in the later holdout run, so the same trade can look different in the two runs.

**Time labels (all UTC)**
- An hourly bar labelled `14:00` covers 14:00:00 up to, but not including, 15:00:00 UTC. Its close is only known at 15:00:00 UTC.
- A signal found on the bar labelled 14:00 is therefore stamped 15:00:00 UTC (the signal time).
- **Fill rule (Approved 2026-12-07; replaces the v0.2 "next hourly open" rule):** the simulated fill is at the OPEN of the first 1-minute bar whose start time is at or after signal time + 60 seconds. Example: signal time 15:00:00, so the fill is the open of the 15:01:00 minute. Both the signal time and the fill time are recorded for every trade.
- Why: in v0.2 the signal time and the fill time were the same instant (15:00:00), and the next hourly open is almost the same number as the close the signal was based on. That assumed zero delay and a price already known. The 60 seconds is the existing settle delay (unchanged). It is a minimum waiting time and is NOT proof that the fill price was executable.
- Quote-based fills: the fill minute may have had no trades, so its open would be a quote midpoint, not a traded price. On 22-23 Nov the first minute of the hour (:00) had no trades in 26 of 48 hours for BTC/USD and 34 of 48 for ETH/USD. The share for the :01 minute has not been measured. Results are described as optimistic. See "Simulated-fill reporting requirements" below.
- **Fill-minute rule (Approved 2026-12-07, "do not act" rule 5; replaces the earlier skip-only wording):**
  - Entries are never delayed: if the intended entry fill minute is missing or unusable, the entry is skipped and recorded as skipped. There is no late entry on a stale signal, and no replacement price is invented.
  - Exits and forced closes are filled at the open of the first usable 1-minute bar at or after the intended fill minute, searched forward in the minute data. The trade is labelled `DELAYED` and its delay in minutes is reported. Normal costs apply. There is no maximum delay cap.
  - A position is never left silently open across a gap.
  - End of available data: if no usable minute exists, the position is marked at the last available close and labelled `UNFILLED`. It is reported separately and is not counted as a realized trade. The report states how many `UNFILLED` positions remain and the last available mark of each, so they cannot disappear from the performance results.
- **Simulated-fill reporting requirements (Approved 2026-12-07; reporting only, NOT a trading rule):**
  - For every simulated fill, record the fill minute's `has_trades`, `trade_count` and `volume`, and the signal bar's `trade_minutes`.
  - Quote-based fills are not rejected.
  - Report all fills together, then separately compare fills with and without trades. These comparisons are diagnostics only and are never used as acceptance filters.
  - The fill minute's `has_trades` is known only after the fact, so it must never be used to accept or reject a fill (that would be look-ahead bias).
  - The fill minute's eventual trade data must not be used to change the simulated fill price afterwards. The price and fill convention stay consistent across the whole backtest.
  - A filter on the signal bar's `trade_minutes` is a separate future research variant and needs its own approval.

**Indicators**
- Price input: hourly close.
- Fast EMA period 12, slow EMA period 26, using the project's existing `exponential_moving_average` (alpha = 2 / (period + 1)). The existing SMA/EMA functions are reused unchanged.
- Warm-up: no signal is allowed until at least 78 completed hourly bars (3 x the slow period) exist, because EMA start-up values are unreliable.

**Rules (evaluated once per completed hourly bar t)**
- State is either flat or long.
- Gap and sides: the gap is fast EMA minus slow EMA. On each bar it is clearly above zero, clearly below zero, or exactly zero. A gap of exactly zero is a touch, not a side: it never creates a signal and does not change the last clear side.
- Crossover: the first bar whose clear side differs from the last clear side. The very first clear side only sets the starting side (no signal), so a trend already running is ignored until a real crossover. Every crossover therefore alternates: bullish, bearish, bullish...
- Entry signal (only when flat): a bullish crossover (the gap moves from clearly below zero to clearly above it).
- Exit signal (only when long): a bearish crossover (the gap moves from clearly above zero to clearly below it).
- If fast is already above slow when warm-up ends, no entry is made until a new crossover occurs.
- If a gap (a missing hour) appears in the data, the series is treated as starting again: warm-up restarts and no signal spans the gap. How: the data is cut into continuous pieces at every missing hour, and each piece restarts the EMAs, the 78-bar warm-up count and the remembered side. (The detector's reset on empty values is only a safety net; the cutting is done by the code that calls the detector.)
- No-trade rule: none in the baseline (see the research variants below). The "do not act" situations are being reviewed one at a time:
  1. **Warm-up (Approved 2026-12-07):** no entry or exit signal is generated until a continuous piece has at least 78 completed hourly bars; the 78th bar is the first that may signal. During warm-up the EMAs and the remembered side are still updated, so a trend already running when warm-up ends is ignored until a new crossover. No position can be open during warm-up, because every gap forces a close and a new run starts flat.
  2. **Right after a missing hour (Approved 2026-12-07, as a note and not a separate rule):** a missing hour breaks the continuous piece, the position is force-closed at the gap, the EMAs and the remembered side restart, and rule 1 (the 78-bar warm-up) applies again. Rule 1 is the operational rule.
  3. **Data-quality gate (Approved 2026-12-07):** the strategy uses only data that passed the data-quality gate. Data that fails the gate (FAIL) is never used for a signal or a simulated fill. A failing day is not stored, so it appears as a gap and the gap rules apply. WARN results do not block, but the report lists which warnings occurred and how many. A missing or unusable fill bar means the simulated fill is skipped and recorded as skipped; no replacement price is invented. A `TradeFlagError` stops the run.
  4. **Signal bar must be settled (Approved 2026-12-07):** no signal is acted on until its signal bar has passed the data-quality gate's finalization delay (`finalization_delay_seconds`, currently 60 seconds and unchanged; the rule follows the setting, it does not hard-code 60). The earliest decision time is the signal time plus that delay. A simulated fill may not occur before the earliest decision time. The fill rule guarantees this, and a test must check it for every trade: fill time is at or after signal time plus the configured delay. Stored history is loaded through the gate, which applies the delay.
     Limitation (kept explicitly): filling at the open of the first minute exactly when the delay expires assumes zero additional processing or execution latency. That is an optimistic simulation assumption, not a proven executable price.
- **Positions (Approved 2026-12-07):** long-only; one position at a time; fixed order size; no stop-loss in the baseline, so a position is closed only by a bearish crossover or by the forced-close rule. A stop-loss would be a separate, predeclared variant.
- **Forced close (Approved):** an open position is force-closed when a missing hour cuts the series or when the data ends. The trade is labelled `FORCED` and pays the same costs. Its fill follows the fill-minute rule above: forward search, `DELAYED` label if late, `UNFILLED` if no usable minute exists at the end of the data.

**Costs and benchmark**
- Fees, spread and slippage are included in every backtest.
- **Fee baseline (Approved 2026-12-07):** 25 bps (0.25%) per side, which is 0.50% for a round trip. Source: Alpaca's public crypto fee documentation (docs.alpaca.markets, "Crypto Spot Trading Fees"; last-modified date 2026-11-24 as shown when read on 2026-12-07), Tier 1 taker rate (30-day crypto volume 0 to $100,000). Our simulated fills behave like market orders, which are taker orders. The fee is applied as a percentage of trade value on each side (an approximation: Alpaca takes the fee from the asset received).
- **Diagnostic reference (Approved):** 0 bps per side is a reference run only, to see the signal before costs. It is NOT a realistic fee assumption and is never used to judge the strategy.
- **Fee tier (research assumption):** Tier 1 is an assumption, not a verified account-specific tier. Check it against the simulated trade count: leaving Tier 1 needs about 50 round trips of $1,000 within 30 days.
- **Not established by the documentation reviewed:** whether paper trading incurs these fees; any Alpaca spread or markup policy; any minimum or maximum fee. The fee table is dated (one Alpaca page marks it effective 2023-03-13) and can change, so it must be re-read before any later review.
- **Spread and slippage (Open):** no numerical value is assigned until it is measured or verified.
- **Spread (Approved):** the spread is paid explicitly on every fill (buy at the ask, sell at the bid). The saved bars contain no bid or ask, so the half-spread must be a declared assumption or a measured value. None is set yet.
- **Cost grid (Approved):** results are reported for a small grid of cost levels declared before the first run, including at least one pessimistic level. The fee axis is set above (25 bps baseline, 0 bps diagnostic only). (Open) The spread and slippage values.
- **Simulation settings (Approved 2026-12-07; bookkeeping only, not a recommendation):** starting cash $10,000; fixed order size $1,000 per trade.
- **Benchmarks (Approved 2026-12-07):** a stay-in-cash baseline, plus three buy-and-hold comparisons of the same asset. They use the same fill convention and cost model as the strategy for the single entry.
  1. **Primary comparison:** buy-and-hold starts at the first bar where the strategy could legitimately enter, after warm-up.
  2. **Active-period comparison (DIAGNOSTIC):** buy-and-hold measured over the strategy's active periods only, to see how the strategy does when it is eligible to participate. It is NOT an independent, continuous buy-and-hold investment: the strategy's active periods may be interrupted by gaps and warm-up periods, and the label must say so wherever the number appears.
  3. **Full-window comparison:** buy-and-hold across the entire test window, to show the opportunity cost of the strategy's time in cash.
  - Holdout: none of these comparisons is computed or shown for the holdout period until the design is frozen, because a holdout benchmark would reveal how the holdout market behaved.
  - **Benchmark costing (Approved 2026-12-08):**
    1. Headline buy-and-hold is costed like a strategy trade: the full cost model is charged on its entry and on its final exit.
    2. A reference line, marked to market at the final close with no exit cost, is also shown, clearly labelled as a reference and not the headline result.
    3. The active-period diagnostic treats each active stretch as one costed round trip, with entry and exit costs, consistent with the strategy's own forced closes at gaps.
    4. The stay-in-cash baseline has no transaction costs.
    5. Reporting detail: show the number of active stretches and their associated transaction costs, so the diagnostic's costs can be reconciled with its result.

**Evaluation plan (to be filled in once the amount of data is known)**
- Periods: see the data plan above. The holdout stays untouched until the design is final.
- Report: total return, maximum drawdown, trade count, win rate, average win and loss, profit factor, exposure, fees paid, and sensitivity to costs. A small number of trades is weak evidence and will be reported as such.
- Data needed: at 12/26 on hourly bars crossovers may happen only a few times a week, so months of data are likely needed. Six months were chosen (see the data plan); how many crossovers they contain is unknown until counted. (Open) Count missing hours and rejected days before any backtest, because each gap restarts the 78-bar warm-up.
- **Sharpe and Sortino ratios (Approved 2026-12-08; context only):**
  - Both are calculated from hourly marked-to-market equity returns after costs.
  - The risk-free rate is 0, stated as a simplifying assumption.
  - They are annualized for a 24/7 market using 8,760 hours per year.
  - Every report shows the number of completed trades and the number of hourly observations next to both ratios.
  - A ratio is flagged "too few observations" when completed trades fall below a threshold declared before the first run.
  - If that threshold has not been declared before the first run, the ratios are labelled PROVISIONAL and are never silently treated as reliable.
  - Neither ratio is ever the basis for choosing a strategy. Net return after costs, drawdown, trade count and cost sensitivity come first.

**Future research variants (NOT part of the v0.3 rule; each needs its own approval and a predeclared test)**
1. Low-trade-minute filter: skip a signal when the signal hour had very few minutes with trades (using `trade_minutes` in the hourly view). The threshold must be declared before testing, not tuned afterwards.
2. 4-hour timeframe comparison.
3. (Proposed, not yet approved) Latency sensitivity: fill one minute later than the standard fill rule, to measure how much the zero-latency assumption matters.

**Known weaknesses (expected, not yet measured)**
- Lag: entries and exits come after a move has started.
- Whipsaws: in sideways markets the lines cross back and forth and costs accumulate.
- Few trades: weak statistical evidence unless the history is long.
- Hourly bars still contain quote-only minutes, so some prices are not executed trades.
- The v0.3 fill rule is still optimistic: it assumes an order at the :01 open with no latency and no order-book effects, and a quote midpoint plus an assumed spread may differ from a real fill.
- 12/26 is a convention, not a proven choice for crypto.

**Decision:** continue research. No results exist yet.

**Still open before any backtest code (as of 2026-12-07):**
1. (Done 2026-12-07) Alpaca's crypto fee schedule read from public documentation; 25 bps per side recorded. Still unknown: whether paper trading incurs fees.
2. The half-spread value, or how it is measured (needs data; none set).
3. The spread and slippage grid values.
4. (Done 2026-12-07) The fill rule for a missing fill minute and the forced-close fill ("do not act" rule 5).
5. Which of the items marked Proposed above are accepted.
6. Approval of the initial 146-day download (not given). The holdout download needs a separate approval after the design is frozen.
7. A count of missing hours and rejected days in the downloaded data.
8. (Done 2026-12-08) How buy-and-hold's final exit and the active-period diagnostic are costed.
9. (Design approved 2026-12-08) Code guard. Still open: implementation approval and the format of the unlock record.
10. The "too few observations" threshold for Sharpe and Sortino. Not chosen: no threshold is set until one can be justified.

## Strategy 2 — RSI mean reversion
**Hypothesis:** Extremely weak or strong recent momentum may sometimes revert, particularly in range-bound conditions.

- Inputs: close prices and RSI.
- Define entry, exit and invalidation rules before testing. Example thresholds are hypotheses, not universal settings.
- Test separately in trending and ranging periods.
- Risks: RSI can remain overbought or oversold during strong trends; catching falling prices.

## Strategy 3 — MACD momentum
**Hypothesis:** Changes in the relationship between moving averages may help identify momentum shifts.

- Inputs: MACD line, signal line and histogram.
- Test crossovers and/or zero-line conditions with explicit rules.
- Risks: lag, false signals and overlap with EMA-based information.

## Strategy 4 — Bollinger Band research
**Hypothesis:** Band touches, re-entry or band-width contraction may describe mean-reversion or volatility-breakout conditions.

- Specify whether testing a reversion or breakout interpretation; do not mix them after seeing results.
- Inputs: moving average, standard deviation, upper/lower bands and band width.
- Risks: price can walk a band in a strong trend; a squeeze does not predict direction.

## Strategy 5 — Range breakout
**Hypothesis:** A close beyond a previously defined range, potentially with volume confirmation, may precede continuation.

- Define the lookback range using only prior candles.
- Define confirmation and retest rules before testing.
- Risks: false breakouts, gaps, low liquidity and poor reward/risk after late entry.

## Strategy 6 — Trend-following with ATR exits
**Hypothesis:** A trend filter combined with volatility-aware exits may help remain in sustained moves while controlling exit distance.

- Use a predeclared trend rule and ATR-based exit/stop model.
- ATR measures range, not direction.
- Risks: whipsaws, stop gaps and parameter sensitivity.

## Strategy 7 — VWAP research
**Hypothesis:** Price relative to a properly defined VWAP may provide context for intraday behavior.

- Confirm the provider's volume definition and the VWAP reset/session convention.
- Do not assume a traditional equity-session VWAP maps directly to a 24/7 crypto market. Define a consistent UTC session or rolling VWAP and document it.
- Risks: arbitrary session boundaries and misleading comparisons.

## Short-term versus swing research
Treat these as separate experiments:
- Short-term candidates: 5m, 15m and 1h candles.
- Swing candidates: 4h and 1d candles.
These are starting research buckets, not recommendations. Include realistic costs because frequent trading can be heavily affected by fees and spread.

## Required strategy specification
For every strategy, document:
1. Hypothesis and market rationale.
2. Asset(s), timeframe and data source.
3. Exact indicator definitions and parameters.
4. Entry, exit and no-trade rules.
5. Position sizing assumption for simulation.
6. Stop/target logic, if any.
7. Fee, spread and slippage assumptions.
8. In-sample, validation and out-of-sample periods.
9. Benchmark.
10. Results: return, drawdown, profit factor, win rate, trade count, exposure and costs.
11. Weaknesses, failure conditions and sensitivity.
12. Decision: reject, revise, continue research or eligible for paper-trading review.

## Comparison protocol
Compare strategies on the same assets, periods, candle conventions and cost assumptions. Include both short-term and swing candidates. Avoid selecting a winner based only on total return. Review drawdown, consistency across regimes, number of trades, cost sensitivity and out-of-sample behavior.

## Initial implementation order
1. EMA crossover (learn signal mechanics).
2. RSI (learn momentum and mean reversion).
3. MACD (compare related momentum information).
4. Bollinger Bands (learn volatility context).
5. Breakout and ATR-based risk experiments.
6. VWAP after defining a suitable crypto convention.
7. Regime filters only after baseline strategies are understood.
