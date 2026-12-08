# Alpaca Crypto Learning & Quantitative Research Lab

## Mission
Build an educational cryptocurrency research and trading-bot project using Python and Alpaca. The first objective is to learn, collect and inspect market data, formulate testable strategies, and evaluate them honestly. This is a research project first—not an income-generation system.

## Current project status
- Experience: beginner in Python and trading
- Trading styles to research: short-term and swing trading
- Initial mode: historical research and backtesting only
- Broker/data platform: Alpaca, subject to current product, account, region, pair and API availability
- Notifications: Telegram alerts
- Live trading: out of scope until separately reviewed and explicitly approved

## Guiding principles
1. Teach every important concept before or while implementing it.
2. Never present a hypothetical signal, backtest, or example as a real result.
3. Include fees, spread and realistic slippage assumptions in performance tests.
4. Avoid look-ahead bias, data leakage and overfitting.
5. Keep strategy logic separate from risk controls and order execution.
6. Prefer simple, testable components over unnecessary complexity.
7. Never place API keys, Telegram bot tokens, chat IDs, or other secrets in source code or Git.
8. A signal is not a recommendation or a promise of profit.

## Initial scope
- Start with BTC/USD and ETH/USD only if the required Alpaca data is available for the account and region.
- Research multiple timeframes: for example 5m/15m/1h for short-term experiments and 4h/1d for swing experiments.
- Treat timeframe choices as hypotheses to test, not universal best settings.
- Begin with historical OHLCV data (open, high, low, close, volume).
- Build indicators and strategies as independent modules.
- Compare strategies with a simple buy-and-hold benchmark.
- Send Telegram notifications for research events and system health; notifications must not place orders.

## Suggested repository layout
```text
alpaca-crypto-lab/
├── README.md
├── MY_TRADING_PROFILE.md
├── TRADING_GLOSSARY.md
├── TRADING_STRATEGIES.md
├── RISK_MANAGEMENT.md
├── ARCHITECTURE.md
├── LEARNING_LOG.md
├── DEVELOPMENT_LOG.md
├── .env.example
├── .gitignore
├── requirements.txt
├── config/
├── data/
│   ├── raw/
│   └── processed/
├── notebooks/
├── src/
│   ├── data/
│   ├── indicators/
│   ├── strategies/
│   ├── backtesting/
│   ├── risk/
│   ├── reporting/
│   └── notifications/
└── tests/
```

## Definition of a successful first milestone
A reproducible Python script can retrieve a small historical crypto dataset from an approved Alpaca endpoint, validate and save it, calculate one indicator (such as an EMA), and explain the output. No orders are submitted.

## How Claude should work
Act as a patient teacher and senior engineering guide. For each task:
- Explain the concept in plain English.
- State the goal and acceptance criteria.
- Identify files to create or change.
- Explain code and important functions.
- Include tests and run commands.
- Explain expected output and common errors.
- Update this README and DEVELOPMENT_LOG when project status changes.

Check current official Alpaca documentation before relying on API endpoints, supported symbols, data plans, order capabilities, regional availability, or account restrictions.
