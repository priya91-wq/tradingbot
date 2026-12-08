# Learning Log

Use this file as a learning journal. Claude should update it after meaningful lessons, but ask me to confirm my understanding rather than claiming I learned something automatically.

## Learning profile
Beginner in Python, crypto trading, technical analysis and quantitative research.

## Learning entries
For each session, use this template:

### YYYY-MM-DD — Topic
**What I learned**
- 

**New terms**
- 

**Example I understand**
- 

**What we built**
- 

**What confused me**
- 

**Questions to revisit**
- 

**Practice exercise**
- 

**My explanation in my own words**
- 

**Confidence (1–5)**
- 

### 2026-11-24 — Moving averages: SMA and EMA (Lesson 1)
**What I learned** (written by Claude; please confirm in your own words below)
- A moving average replaces each price with an average of the most recent prices, which smooths the noise.
- SMA weights every price in the window equally. EMA weights recent prices more, using alpha = 2 / (period + 1).
- A period of 10 on 1-hour bars means the last 10 hours; the first (period - 1) bars have no value.
- Both averages lag behind price. EMA reacts faster, which also means it reacts faster to noise.
- A value may only use the current and earlier bars (no look-ahead).

**New terms**
- Moving average, SMA, EMA, period, alpha, lag, warm-up, NaN (see TRADING_GLOSSARY.md)

**Example I understand**
- Prices 10, 12, 14 with period 3: SMA = 12. (Please try 12, 14, 16 yourself.)

**What we built**
- `src/learning/moving_averages.py`, `src/learning/demo_moving_averages.py`, `tests/test_moving_averages.py`, `data/sample/btcusd_1h_sample.csv`

**What confused me**
- (to be filled in by you)

**Questions to revisit**
- Why does the EMA's start-up effect fade only slowly?
- Why can an average that fits last week well fail next week?

**Practice exercise**
- Run `python -m src.learning.demo_moving_averages --rows 24` and write down, for three different hours, whether the close is above or below the 20-bar SMA. Then explain in one sentence why that is a description and not a prediction.

**My explanation in my own words**
- (to be filled in by you)

**Confidence (1–5)**
- (to be filled in by you)

### 2026-11-24 — No-trade (zero-volume) bars and research views
**What I learned** (written by Claude; please confirm in your own words below)
- A bar with zero volume and zero trades is a quote-based price, not an executed trade price. In our data 59% of BTC/USD and 86% of ETH/USD minutes are like this.
- An SMA or EMA over all minutes mixes the two kinds of price. Dropping no-trade minutes uses only trade prices, but N remaining rows then span much more than N minutes.
- Hourly bars have fewer completely empty bars, but their prices can still come from quote-only minutes. They are not automatically more reliable.

**Example I understand**
- You answered the checks correctly: trade-only SMA reacts slowly because its latest rows span a longer time; a zero-volume bar does not mean wrong data, but its prices are not executed trades.

**What we built**
- `src/research_views/bar_views.py`, `compare_averages.py`, `tests/test_research_views.py`, `RESEARCH_VIEWS.md`

**Questions to revisit**
- Which view should an EMA-crossover rule use, and how would we test that fairly?
- Is a bar with one tiny trade "trade-backed" in a meaningful way?

**Practice exercise**
- Run `python -m src.research_views.compare_averages --toy`, then the ETH/USD command in `RESEARCH_VIEWS.md`, and explain in two sentences why the "window covers" column differs between views.

**My explanation in my own words**
- (to be filled in by you)

**Confidence (1–5)**
- (to be filled in by you)

### 2026-11-24 — Lesson 2: EMA crossovers on hourly bars
**What I learned** (written by Claude; please confirm in your own words below)
- A crossover is the fast-minus-slow gap changing sign between two consecutive bars.
- The crossover on a bar is only known when that bar ends, so a backtest must fill at the next bar's open.
- The slow EMA (26) has no value for the first 25 bars, and a crossover needs two bars in a row, so the earliest one is bar 27.
- The strategy draft needs 78 bars before any signal. Two days (48 bars) cannot complete that, so any crossover would be educational only.
- In our two days neither BTC/USD nor ETH/USD had a crossover: the fast line stayed above the slow line.

**New terms**
- Fast EMA, slow EMA, gap, bullish/bearish crossover, known-at time, warm-up (see TRADING_GLOSSARY.md)

**Example I understand**
- Invented example: fast 99.90 vs slow 100.00, new close 104 -> fast 100.53, slow 100.30: a bullish crossover.

**What we built**
- `src/learning/ema_crossover_lesson.py`, `tests/test_ema_crossover_lesson.py`

**Questions to revisit**
- Why does a fast line react sooner, and why does that also give more false crossovers? (open check question)
- Why can zero crossovers in two days tell us nothing about the strategy?

**Practice exercise**
- Run `python -m src.learning.ema_crossover_lesson --symbol BTC/USD ETH/USD --start 2026-11-22 --end 2026-11-23 --all-rows` and find the hour with the largest jump in close. Explain why both EMAs move less than the close did.

**My explanation in my own words**
- (to be filled in by you)

**Confidence (1–5)**
- (to be filled in by you)

## Suggested learning path
1. Python basics: variables, types, conditions, loops, functions, lists, dictionaries, modules and exceptions.
2. Working with files, virtual environments, packages and Git.
3. APIs, JSON, HTTP status codes and environment variables.
4. Market basics: pairs, candles, volume, spread, liquidity, fees and slippage.
5. pandas and time-series data.
6. Indicators: EMA, RSI, MACD, Bollinger Bands and ATR.
7. Strategy rules and signal timing.
8. Backtesting, benchmarks and performance metrics.
9. Bias, overfitting and out-of-sample evaluation.
10. Risk controls and operational reliability.
11. Telegram notifications.
12. Paper trading concepts and review gates.

## Understanding checks
Claude should occasionally ask a small number of questions, such as:
- What does one candle represent?
- Why can a market order have slippage?
- Why can an RSI reading stay high during a strong uptrend?
- Why must a backtest avoid using future data?
- Why is win rate alone not enough to judge a strategy?

Do not move quickly through a topic if I cannot explain the basic idea.
