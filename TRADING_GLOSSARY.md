# Trading Glossary — Beginner Edition

Add terms as they are introduced. Each entry should include a plain-English definition and a small example.

## Market basics
- **Cryptocurrency:** A digital asset that can be transferred and traded on a network.
- **Trading pair:** Two assets quoted against each other, such as BTC/USD. The quote shows how much USD one BTC is worth.
- **Base asset:** The first asset in a pair (BTC in BTC/USD).
- **Quote asset:** The second asset in a pair (USD in BTC/USD).
- **OHLCV candle:** A time-bucket summary containing Open, High, Low, Close and Volume.
- **Timeframe:** The duration represented by one candle, such as 15 minutes, 1 hour or 1 day.
- **Volume:** The amount of an asset traded during a period; check whether the data provider reports base or quote volume.
- **Liquidity:** How easily an asset can be traded without materially moving its price.
- **Bid / ask:** The best displayed buying price and selling price.
- **Spread:** The difference between ask and bid.
- **Slippage:** The difference between an expected execution price and the actual execution price.
- **Volatility:** How much and how quickly prices fluctuate.

## Orders and positions
- **Market order:** An instruction to trade at the best available prices; execution price is not guaranteed.
- **Limit order:** An instruction to trade only at a specified price or better; execution is not guaranteed.
- **Position:** The amount of an asset currently held.
- **Entry:** The point or price at which a position is opened.
- **Exit:** The point or price at which a position is closed.
- **Stop-loss:** A rule intended to limit loss; actual execution can differ, especially in fast markets.
- **Take-profit:** A planned exit after a target is reached.
- **Drawdown:** A decline from a previous portfolio or strategy equity peak.

## Technical analysis
- **SMA:** Simple Moving Average; average price over a selected number of observations.
- **EMA:** Exponential Moving Average; a moving average that gives more weight to recent observations.
- **RSI:** Relative Strength Index; a momentum oscillator commonly displayed from 0 to 100.
- **MACD:** Moving Average Convergence Divergence; a trend/momentum indicator based on moving averages.
- **Bollinger Bands:** A moving average with volatility-based upper and lower bands.
- **ATR:** Average True Range; an estimate of recent price range/volatility, not a direction signal.
- **ADX:** Average Directional Index; an indicator used to estimate trend strength, not direction.
- **VWAP:** Volume Weighted Average Price; average price weighted by volume over a defined session or period.
- **Support / resistance:** Areas where price has previously encountered buying or selling pressure; not guaranteed barriers.
- **Breakout:** Price moving beyond a previously observed range or level.
- **Mean reversion:** The hypothesis that an unusually extended price may move back toward an average.
- **Trend following:** A method that attempts to participate in sustained price movement.

## Research and statistics
- **Backtest:** A simulation of defined rules on historical data.
- **Benchmark:** A reference used to compare performance, such as buy-and-hold.
- **Win rate:** Winning trades divided by total closed trades; it says nothing by itself about average win size or profitability.
- **Profit factor:** Gross profit divided by gross loss, using a clearly stated convention.
- **Expectancy:** Average expected result per trade under the tested assumptions.
- **Sharpe ratio:** A risk-adjusted return measure based on excess return and volatility; interpretation depends on assumptions and frequency.
- **Maximum drawdown:** Largest peak-to-trough decline over the evaluated period.
- **Overfitting:** Tuning a strategy so closely to past data that it performs poorly on new data.
- **Look-ahead bias:** Accidentally using information that would not have been available at the time of a simulated decision.
- **Data leakage:** Information from outside the permitted training/test period influencing model or strategy decisions.
- **Out-of-sample test:** Evaluation on data not used to design or tune the strategy.
- **Walk-forward test:** Repeatedly tune on a past window and evaluate on a later unseen window.
- **Transaction costs:** Fees and other costs incurred when trading.
- **Paper trading:** Simulated trading; it may not reproduce all live execution conditions.

## Bot and software terms
- **API:** A defined way for software systems to communicate.
- **Environment variable:** A configuration value supplied outside source code.
- **Secret:** A credential such as an API key or Telegram bot token.
- **Logging:** Recording events and errors so behavior can be investigated.
- **Unit test:** A test of a small component in isolation.
- **Integration test:** A test that checks multiple components working together.
- **Idempotency:** Designing an operation so repeating it does not accidentally create duplicate effects.
- **Data validation:** Checks that data is complete, correctly typed, ordered and plausible.
- **Signal:** A strategy output such as buy, sell, or no action; it is not an order.
- **Market regime:** A broad market condition, such as trending, ranging or unusually volatile.

## Moving averages (Lesson 1)
- **Close price:** The last price of a bar (for a 1-hour bar, the price at the end of that hour).
- **Moving average:** An average of the most recent prices that slides forward one bar at a time, smoothing out short-term noise.
- **Period:** How many bars the average uses. Period 10 on 1-hour bars means the last 10 hours.
- **SMA (Simple Moving Average):** The plain average of the last `period` prices; every price has equal weight.
- **EMA (Exponential Moving Average):** An average that gives newer prices more weight. EMA(t) = alpha x price(t) + (1 - alpha) x EMA(t-1).
- **Alpha (smoothing factor):** For an EMA, 2 / (period + 1). Larger alpha means a faster, noisier average.
- **Lag:** Moving averages are built from past prices, so they trail behind price changes.
- **Warm-up period:** The first (period - 1) bars, where there are not enough prices for a proper average. Shown as NaN (empty).
- **NaN:** "Not a number"; how pandas marks a missing or not-yet-calculable value.

## Historical data storage
- **Historical data:** Past bars that have been downloaded and saved, as opposed to live data arriving now.
- **Settled bar:** A bar old enough that we trust its values will no longer change. Our storage rule only saves days that ended at least 1 hour ago.
- **Recent / provisional bar:** A bar that may still be revised. It is reported but never saved as history.
- **UTC day:** The 24 hours from 00:00 to 24:00 UTC. Malaysia time (MYT) is UTC+8.
- **Bar timestamp:** The START time of a bar. The bar stamped 12:00 covers 12:00 to 12:01 (for 1-minute bars).
- **Coverage:** The share of a day's expected bars that actually exist (1,440 one-minute bars per day).
- **Gap / missing bar:** A minute with no bar. We record it and never invent a value for it.
- **Fingerprint (SHA-256 hash):** A short code computed from a file's exact contents. If one character changes, the code changes, so edits and damage are detectable.
- **Orphan file:** One half of a saved day (the CSV without its meta file, or the reverse), usually from an interrupted write. It is never trusted.
- **Rate limit (HTTP 429):** The server saying "too many requests, wait". We wait and retry.
- **Backoff:** Waiting longer after each failed attempt (5, 10, 20, 40 seconds).
- **Timeout:** A limit on how long to wait for a reply before giving up.

## Research views (no-trade bars)
- **No-trade (zero-volume) bar:** A bar for a minute in which no trade happened. Alpaca still prints it, with quote-derived prices.
- **Quote midpoint:** The price halfway between the best bid and best ask. No one necessarily traded at it.
- **`has_trades`:** Our True/False marker, equal to `trade_count > 0`.
- **Research view:** A copy of the data, in memory, arranged for a question. The saved CSV files are never changed.
- **Trade-only view:** Only the bars with trades. Its rows are unevenly spaced in time, so N rows is not N minutes.
- **Window span:** The real time covered by the last N rows of an average.
- **Hourly bar (built from minutes):** Open = first minute's open, close = last minute's close, high/low = extremes, volume and trades = sums.

## EMA crossover lesson
- **Fast / slow EMA:** Two EMAs of the same prices with different periods (here 12 and 26). The fast one follows price more closely.
- **Gap:** fast EMA minus slow EMA. Positive means fast is above slow.
- **Bullish crossover:** The gap goes from clearly below zero to clearly above zero (fast moves above slow). A gap of exactly zero is a touch, not a side, so it never creates a crossover. (Corrected 2026-12-07; the earlier wording was "zero-or-below to above zero".)
- **Bearish crossover:** The gap goes from clearly above zero to clearly below zero (fast moves below slow), with the same touch rule. (Corrected 2026-12-07; the earlier wording was "zero-or-above to below zero".)
- **Known at (signal time):** The moment a bar's close becomes known: its start time plus one hour for hourly bars.
- **Warm-up (strategy draft):** No signal is allowed until 78 hourly bars exist (3 x the slow period).
- **Educational only (*):** A crossover found before the warm-up is complete. It is shown to teach, not to act on.

## Crossover detection rules (2026-11-25)
- **Touch (exact-zero gap):** The fast and slow EMA are exactly equal on a bar. It is not a side and never creates a signal.
- **Clear side:** The gap is clearly above zero (fast above slow) or clearly below zero.
- **Remembered side:** The last clear side. A crossover is the first bar whose clear side differs from it.
- **Continuous segment:** A run of bars with no missing bar inside. Missing-hour rule: cut the data between segments and restart EMAs, warm-up count and remembered side in each.

## Learning log
For each new term, record:
- Definition in my own words:
- Example:
- Where it appears in this project:
- What I still find confusing:
