# Risk Management and Research Safety

## Current operating mode
Historical research only. No broker orders are permitted in the initial phase. Strategy signals and simulated trades must be clearly labeled as research/backtest outputs.

## Core principles
- Capital preservation and learning come before returns.
- A strategy signal does not override safety checks.
- Never assume a stop-loss guarantees the maximum loss; gaps, volatility, liquidity and execution can cause worse outcomes.
- No leverage or derivatives in the initial scope.
- Do not move to live trading because of a short profitable backtest.

## Backtest controls
- Include trading fees, spread and slippage.
- Test more than one market regime.
- Use chronological train/validation/test splits.
- Keep the final test period untouched during tuning.
- Prevent look-ahead bias and data leakage.
- Validate candle timestamps, duplicates, gaps and OHLC consistency.
- Model order timing realistically.
- Report drawdown and trade count, not only return.
- Run sensitivity tests with worse cost assumptions.

## Future paper-trading review gates
Before paper trading is considered:
1. Strategy rules are documented and reproducible.
2. Unit and integration tests pass.
3. Out-of-sample results are reviewed, including poor periods.
4. Costs and execution assumptions are documented.
5. Position sizing and exposure limits are specified.
6. Duplicate-order prevention and error handling are tested.
7. Kill switch and monitoring are implemented.
8. Paper environment and credentials are isolated from any live environment.
9. User explicitly approves the paper-trading milestone.

## Future live-trading gates
Live trading is out of scope unless separately and explicitly approved. It would require a fresh review of account and regional eligibility, Alpaca crypto support, order behavior, fees, security, monitoring, operational recovery, tax and regulatory considerations, and the user's ability to absorb losses. No automatic transition is allowed.

## Credential safety
- Never commit Alpaca keys or Telegram tokens.
- Use environment variables or a secure secrets manager.
- Keep `.env` out of Git.
- Use least-privilege credentials where available.
- Redact secrets from logs and exception messages.
- Rotate any credential that is accidentally exposed.
- Do not include private account information in Telegram messages.

## Telegram safety
Telegram is notification-only in this project:
- No command handler that places, cancels or modifies orders.
- Do not treat a Telegram message as authorization to trade.
- Send concise alerts with timestamp, symbol, timeframe, strategy, signal and reason.
- Label simulated signals and backtest results clearly.
- Avoid sending credentials, balances or sensitive account details.
- Handle network failures without stopping the research process.

## Operational safeguards for later phases
- Validate data freshness before computing signals.
- Fail closed when data is stale, malformed or incomplete.
- Prevent duplicate actions on repeated runs.
- Log decisions and errors with timestamps.
- Provide a manual stop mechanism.
- Set maximum simulated exposure and loss limits.
- Reconcile internal state with broker state before any future execution feature.
