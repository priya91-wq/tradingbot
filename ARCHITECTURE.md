# System Architecture

## Architecture goal
Build a modular research application that can later support paper trading without mixing research logic, risk checks and broker execution. Initial implementation does not submit orders.

## High-level flow
```text
Alpaca historical market data
          |
          v
Data ingestion -> Validation -> Local storage
                                  |
                                  v
                         Indicator calculations
                                  |
                                  v
                           Strategy signals
                                  |
                                  v
                         Backtesting engine
                                  |
                                  v
                     Metrics and research reports
                                  |
                    +-------------+-------------+
                    |                           |
                    v                           v
             Learning/report output       Telegram alerts
```

## Proposed modules
- `src/data/`: Alpaca data client, downloads, normalization and validation.
- `src/indicators/`: EMA, RSI, MACD, Bollinger Bands, ATR and later indicators.
- `src/strategies/`: strategy rules that return signals, not broker orders.
- `src/backtesting/`: simulation, execution timing, costs, portfolio curve and metrics.
- `src/risk/`: research position sizing and future safety checks.
- `src/reporting/`: tables, charts and plain-English explanations.
- `src/notifications/`: Telegram sender and message formatting.
- `config/`: non-secret configuration such as symbols and timeframes.
- `tests/`: unit, integration and regression tests.
- `notebooks/`: exploratory learning; reusable logic should move into `src/`.

## Important boundaries
- Data module retrieves data; it does not decide trades.
- Indicator module calculates values; it does not submit orders.
- Strategy module creates timestamped signals; it does not connect to Alpaca trading endpoints.
- Backtesting module simulates trades with explicit assumptions.
- Risk module can reject a simulated trade.
- Notification module sends alerts only; it cannot execute trades.
- Broker execution is not implemented in the initial phase.

## Data contract
Each candle should have:
- symbol
- timeframe
- timestamp with timezone (normalize consistently, preferably UTC)
- open, high, low, close
- volume
- source/provider metadata where useful

Validation should check:
- chronological ordering
- duplicate timestamps
- missing intervals
- numeric and non-null values
- high >= max(open, close)
- low <= min(open, close)
- high >= low
- nonnegative volume
- expected symbol and timeframe

Do not silently fill missing data without documenting the method.

## Telegram integration
Use a dedicated notification service:
1. Build a structured event (for example `BACKTEST_COMPLETED`, `DATA_WARNING`, `RESEARCH_SIGNAL`).
2. Format a concise message.
3. Send via Telegram Bot API using a token from environment configuration.
4. Log success/failure without logging the token.
5. If Telegram is unavailable, preserve the research result and report notification failure separately.

Create the bot using Telegram's official bot setup process. Keep the bot token private. Configure the destination chat securely. Test with a harmless “test alert” before enabling research notifications.

## Configuration and environments
Use separate configuration for:
- local development
- historical research
- future paper trading (not enabled initially)

Keep secrets in environment variables or a secrets manager. Provide `.env.example` with placeholder names only, never real values.

## Initial dependencies
Start with a small set: Python, pandas, numpy, requests or an appropriate Alpaca SDK, python-dotenv for local development, matplotlib for charts, pytest for tests. Select a backtesting framework only after understanding the first simple custom simulation. Pin and document dependency versions.

## Testing strategy
- Unit tests for indicators and strategy rules using small known datasets.
- Data validation tests for missing, duplicate and malformed candles.
- Backtest tests for signal timing, costs and position accounting.
- Notification tests using a mocked HTTP client; do not send real Telegram messages in automated tests.
- Integration test for market data retrieval only when credentials and network access are deliberately configured.
