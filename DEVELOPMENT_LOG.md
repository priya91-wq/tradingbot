# Development Log

Record implementation changes, decisions, tests and known issues. Do not claim a feature is complete unless it has been implemented and tested.

## Status legend
- Planned: not started
- In progress: implementation underway
- Implemented: code exists
- Tested: relevant tests pass
- Reviewed: behavior and limitations have been examined

## Initial roadmap

| Milestone | Status | Acceptance criteria |
|---|---|---|
| 0. Project setup and Python environment | Planned | Reproducible environment, Git, `.gitignore`, safe config |
| 1. Python and market-data fundamentals | In progress | Beginner can explain script, API response and candle fields |
| 2. Alpaca historical data retrieval | Tested | Fetch a small supported dataset and document data limitations |
| 3. Data validation and storage | Tested | Detect duplicates, gaps, malformed rows and save clean data (historical loader built; first real download of 22-23 Nov 2026 saved and verified) |
| 3c. Research views for no-trade (zero-volume) bars | Tested | In-memory views A/B/C/D, `has_trades` rule, uneven-gap labelling; see `RESEARCH_VIEWS.md` |
| 3b. Bar-revision evidence for the finalization delay | In progress | Several sessions at different times plus rechecks; delay stays 60 s until evidence supports a change |
| 4. First indicator: EMA | Tested | Calculate and test EMA on known sample data (Lesson 1: SMA and EMA done; learner review pending) |
| 5. First strategy: EMA crossover | In progress (spec v0.3 written 2026-12-07; educational lesson and crossover detector built; no backtester or strategy code) | Explicit rules, timestamp-safe signals and tests |
| 6. Basic backtesting | Planned | Simulate trades with costs and realistic signal timing |
| 7. Strategy research | Planned | RSI, MACD, Bollinger and breakout experiments documented |
| 8. Short-term vs swing comparison | Planned | Comparable tests across declared timeframes |
| 9. Risk and performance reporting | Planned | Drawdown, costs, trade count and benchmark included |
| 10. Telegram notification service | Planned | Test alert and mocked tests; notification-only behavior |
| 11. Research scheduler and reports | Planned | Reproducible reports and failure notifications |
| 12. Paper-trading readiness review | Not authorized | Separate review and explicit user approval required |

## Change entry template
### YYYY-MM-DD — Change title
- Status:
- Goal:
- Files changed:
- Why this change is needed:
- Implementation summary:
- Tests run:
- Test results:
- Known limitations:
- Next step:
- Learning notes:

## Change log

### 2026-11-23 — Verify Alpaca crypto data with the official Python SDK
- Status: Tested (live comparison run by the user; offline tests also pass)
- Goal: confirm `alpaca-py` returns the same BTC/USD and ETH/USD data as the Alpaca MCP, using market-data endpoints only.
- Files changed: new `market_data_check/` (`fetch_crypto_data.py`, `validate_crypto_data.py`, `test_market_data_check.py`, `mcp_snapshot.json`, `requirements.txt`, `.env.example`, `.gitignore`).
- Tests run: `pytest` (13 tests); user ran fetch, replay and validate commands.
- Test results: 13 passed. 279 of 280 compared values were identical. One BTC/USD bar (15:46 UTC) had a different close because it was captured at the instant it closed and was revised later; the MCP now returns the same value as the SDK.
- Known limitations: crypto bars contain quote-midpoint prices when no trade occurred, so many bars have zero volume (BTC 25-30%, ETH 70-95% in samples). The newest bar can change after it closes.
- Next step: reusable data-quality module.

### 2026-11-24 — Reusable data-quality module
- Status: Implemented and tested offline; not yet run in a live pipeline.
- Goal: move validation into a reusable module with a gate so malformed or stale data cannot reach future strategy code.
- Files changed: new `src/data/data_quality.py`, `src/data/check_data_quality.py`, `tests/test_data_quality.py`, `tests/fixtures/mcp_snapshot.json`, `pytest.ini`, `DATA_QUALITY.md`. Existing `market_data_check/` files were not modified.
- Why: ARCHITECTURE.md requires validation of ordering, duplicates, gaps, OHLC consistency, UTC and freshness; RISK_MANAGEMENT.md requires failing closed on stale or malformed data.
- Tests run: `pytest -v` from the project root, also on Python 3.9 with pandas 2.3.
- Test results: 58 passed (45 new, 13 existing).
- Known limitations: the 60-second finalization delay is an unmeasured assumption (see DATA_QUALITY.md). Duplicate logic remains in `market_data_check/validate_crypto_data.py` until it is retired.
- Next step: measure bar-revision timing with a read-only experiment.

### 2026-11-24 — Bar-revision experiment tools
- Status: Implemented and tested offline (simulated feeds). Not yet run against live Alpaca data.
- Goal: measure how long after a bar closes its values keep changing, to replace the unmeasured 60-second finalization-delay assumption with evidence.
- Files changed: new `src/research/bar_revision.py`, `experiments/run_bar_revision_experiment.py`, `experiments/analyze_bar_revisions.py`, `experiments/recheck_bar_revisions.py`, `tests/test_bar_revision.py`, `BAR_REVISION_EXPERIMENT.md`, root `.gitignore`. Notes appended to `DATA_QUALITY.md`. No existing code or default was changed.
- Tests run: `pytest -v` from the project root, also on Python 3.9 with pandas 2.3.
- Test results: 81 passed (45 data-quality, 23 bar-revision, 13 original). A simulated feed with a scripted 25 s revision was measured as about 30 s (10 s polling resolution).
- Known limitations: sandbox could not reach Alpaca, so no live data yet; results will depend on the computer clock, polling resolution and time of day; "stopped changing" is not proof of permanent finality.
- Next step: run a 1-minute smoke test, then several 2-hour sessions at different times, analyse, and recheck the next day. Change the default only with documented evidence.

### 2026-11-24 — Experiment tool fixes (timeouts, recheck, time blocks)
- Status: implemented and tested offline. Live runs not yet repeated with the new code.
- Goal: fix three weaknesses found in review before the long experiments: (1) no HTTP timeout on alpaca-py calls, (2) the recheck falsely flagged bars not watched long enough, (3) "at least 2 runs" counted run folders, not independent times.
- Files new: `src/research/http_timeout.py`, `tests/test_bar_revision_fixes.py`.
- Files modified: `src/research/bar_revision.py`, `experiments/run_bar_revision_experiment.py`, `experiments/recheck_bar_revisions.py`, `tests/test_bar_revision.py` (one helper), `BAR_REVISION_EXPERIMENT.md`, `DATA_QUALITY.md`, `DEVELOPMENT_LOG.md`.
- Not touched: `src/data/data_quality.py` (`finalization_delay_seconds` stays 60), `experiments/output/` (existing run data preserved), `.env`.
- Tests run: `pytest` from the project root on Python 3.9 / pandas 2.3: 91 passed in the `tests/` folder (68 earlier + 23 new; one earlier test helper was extended). With the 13 original `market_data_check` tests, `pytest` on your Mac should report 104 passed. New tests include a local server that never replies (real timeout) and a reproduction of the earlier recheck false alarm.
- Sanity check (read only, on copies of the two real runs): the new recheck rule skips the newest ~10 bars per run and would recheck the rest.
- Known limitations: DNS hangs not covered by the timeout; sample size for five 2-hour runs is borderline for "moderate".
- Next step: 15-minute pilot, then the longer sessions at different times.

### 2026-11-24 — Lesson 1: SMA and EMA (educational module)
- Status: implemented and tested. Educational only; not connected to any trading or strategy code.
- Goal: teach moving averages with small hand-checkable numbers and real historical BTC/USD bars.
- Files new: `src/learning/__init__.py`, `src/learning/moving_averages.py`, `src/learning/demo_moving_averages.py`, `tests/test_moving_averages.py`, `data/sample/btcusd_1h_sample.csv` (121 closed 1-hour BTC/USD bars, 2026-11-19 00:00 to 2026-11-24 00:00 UTC, from Alpaca's read-only market-data tool, US crypto feed).
- Files modified (append or status edits only): `DEVELOPMENT_LOG.md`, `LEARNING_LOG.md`, `TRADING_GLOSSARY.md`. No data-quality or bar-revision code was changed.
- Design decisions: hourly bars so 10 and 20 periods are easy to picture; the data loader sends the CSV through the existing `require_valid_bars` gate (imported, not edited; bar size set to 3600 s, finalization delay left at 60 s); the pandas EMA uses `ewm(span=period, adjust=False, min_periods=period)` and a hand-written loop version is tested to match it exactly; the first period-1 values are NaN on purpose; BTC/USD only.
- Tests run: `pytest` in `tests/` on Python 3.9 and a newer Python: 123 passed (91 earlier + 32 new). With the 13 original `market_data_check` tests, your Mac should report 136 passed.
- Data note: the gate gives one WARN on this sample (16 bars moved more than 1% in an hour, largest 4.14%). The 1% threshold was set for 1-minute bars, so the warning is expected; the threshold was not changed. The CSV was copied from the tool's response and checked by the gate (structure, ordering, OHLC consistency), but it was not independently re-downloaded with the SDK.
- Known limitations: moving averages describe the past and lag; no strategy rules, signals or backtests exist yet; one 5-day sample is far too short to say anything about how well any average works.
- Bar-revision status: session 1 (2026-11-23 17:41 to 19:41 UTC) completed with 720 polls and no errors; 4 revised bars per symbol, all first seen about 31 s after close, none after 60 s; evidence level "limited"; next-day recheck and sessions 2 to 5 still to do. `finalization_delay_seconds` remains 60.
- Next step: understanding check on Lesson 1, then the historical data loader (storage) and the EMA crossover rules written as plain English before any code.

### 2026-11-24 — Historical data module (`src/history/`)
- Status: implemented and tested offline. No real download has been run from it yet.
- Goal: download, check, store and reload historical 1-minute BTC/USD and ETH/USD bars, so lessons and backtests reuse the same verified data.
- Files new: `src/history/__init__.py`, `config.py`, `fetcher.py`, `store.py`, `downloader.py`, `loader.py`, `download.py`, `show_history.py`, `example_load.py`; `tests/history_helpers.py`, `tests/test_history_core.py`, `tests/test_history_workflow.py`; `HISTORICAL_DATA.md`.
- Files modified (append or status edits only): `DEVELOPMENT_LOG.md`, `TRADING_GLOSSARY.md`. Existing modules (data quality, bar-revision, lessons) and all experiment output were not touched. `finalization_delay_seconds` remains 60.
- Design: one CSV plus one meta file per symbol per UTC day under `data/history/`; exclusive-create so nothing is overwritten; meta file written last as the commit marker; SHA-256 fingerprint re-checked on load; only days that ended at least 1 hour ago are saved ("recent" days are reported, not stored); days below 95% of 1,440 bars or failing the data-quality gate are rejected; missing minutes are never filled; timeouts, retries with waits of 5/10/20/40 s, stop after 3 failed days in a row.
- Checked against the installed SDK: alpaca-py converts the timezone-aware start/end times we pass to naive UTC and sends them as `+00:00`, so UTC days map to the correct Alpaca time range.
- Tests run: `pytest` on Python 3.9 (alpaca-py 0.43.5, pandas 2.3) and a newer Python: 198 passed in `tests/` (123 earlier + 75 new). With the 13 original `market_data_check` tests your Mac should report 211 passed.
- Known limitations: the 95% coverage rule and 1-hour settle margin are unproven assumptions until real data is downloaded; US crypto feed and 1-minute bars only; CSV only; no "today" or live data.
- Next step: run a small real download (BTC/USD and ETH/USD, 2 settled days), inspect it with `show_history`, then decide the coverage and margin settings from what real data looks like.

### 2026-11-24 — First real historical download and verification
- Status: done and verified. Command: `python -m src.history.download --symbol BTC/USD ETH/USD --start 2026-11-22 --end 2026-11-23` (run by the user; read-only market data, no API keys).
- Result: 4 of 4 symbol-days `stored`, each 1,440 bars, 0 missing, no cleaning drops. Files under `data/history/` (ignored by git via the new `data/history/` line in `.gitignore`, the only change to that file).
- Independent checks (read-only, on copies): all 4 SHA-256 fingerprints match; timestamps unique and exactly 1 minute apart; OHLC and VWAP consistent; the 48 hours of BTC/USD rebuilt from the 1-minute bars equal Alpaca's separately downloaded 1-hour bars exactly (open, high, low, close, trade count; volume to rounding); the 252 bars that experiment session 1 had watched for 5+ minutes are identical in the saved history about 19 hours later (126 per symbol, 0 changed, 0 missing).
- Gate warnings (recorded in the Nov 23 meta files): "big one-bar moves" over 1%: BTC/USD 1 bar (largest 1.24%), ETH/USD 3 bars (largest 1.34%), all at 13:55-13:59 UTC on 2026-11-23, during a sharp rise that also shows in the hourly bars. Thinly traded minutes (for example ETH 13:56: 4 trades, range about 1,658 to 1,769).
- Important finding: zero-volume bars are very common in 1-minute data: BTC/USD 1,695 of 2,880 (59%), ETH/USD 2,480 of 2,880 (86%). They are kept (prices come from quote midpoints, not trades). Research on 1-minute bars must account for this; higher timeframes are less affected.
- Settings review: the 95% coverage rule was not triggered (real coverage 100%); it stays unproven for other dates. The 1-hour settle margin is unchanged. `finalization_delay_seconds` remains 60.
- Known limitations: only two days checked; one sample of the data feed; the saved bars are a snapshot (later Alpaca revisions need `--verify-existing`).
- Next step: decide how to handle zero-volume and midpoint bars in research (flag column or hourly bars), download a longer range in small steps, and verify some days again after 24 hours.

### 2026-11-24 — Research views for no-trade bars (`src/research_views/`)
- Status: built and tested.
- Goal: make it explicit which 1-minute bars had trades, so SMA/EMA research can include, exclude or mark them.
- Files new: `src/research_views/__init__.py`, `bar_views.py`, `compare_averages.py`; `tests/test_research_views.py` (38 tests); `RESEARCH_VIEWS.md`. Files appended: `DEVELOPMENT_LOG.md`, `LEARNING_LOG.md`, `TRADING_GLOSSARY.md`.
- Design (approved by the user): in memory only, no exported files. View C (all bars + `has_trades`) is the default; A (all bars) and B (trade-only, with `minutes_since_previous_row`) kept for comparison; D (hourly, built from minutes) shown separately.
- Rule: `has_trades = trade_count > 0`; `TradeFlagError` if volume and trade_count disagree, or values are empty/negative.
- Safety: B refuses to pose as evenly spaced (`require_regular_spacing`); `window_span_minutes` shows real time covered; `rows_known_at` hides bars that have not ended.
- Not changed: original CSV/meta files, data-quality validator, history downloader/loader, `moving_averages.py` (reused as is), experiment code/output, 60 s delay, credentials, MCP configuration. No trading code, network or file writing (checked by tests).
- Tests: 38 new; 236 passed in `tests/` on Python 3.9 and a newer Python (198 earlier + 38). Your Mac should report 249 with the 13 `market_data_check` tests. Tests also confirm the source DataFrame and CSV files (SHA-256) are unchanged.
- Real-data check (read-only): ETH/USD 20-row SMA as of 14:00 UTC 23 Nov: all minutes 1,734.40; trade-only rows 1,729.21 (covering 128 minutes); hourly 1,723.76. Over both days 20 trade-only ETH rows covered a median of 142 minutes.
- Limitations: two days of data; no judgement yet on which view suits a strategy; hourly bars still contain quote-only minutes.
- Next step: your review; then decide how the EMA-crossover rule should treat no-trade minutes, and download a longer range in small steps.

### 2026-11-24 — Lesson 2: EMA 12 / EMA 26 crossovers on hourly bars (educational)
- Status: built and tested. Educational and read-only; not a backtest and not the strategy.
- Files new: `src/learning/ema_crossover_lesson.py`, `tests/test_ema_crossover_lesson.py`. Files appended: `DEVELOPMENT_LOG.md`, `LEARNING_LOG.md`, `TRADING_GLOSSARY.md`. `TRADING_STRATEGIES.md` was edited earlier (draft v0.1) and not changed in this step.
- What it does: loads saved 1-minute bars through the data-quality gate, builds hourly bars with the existing `hourly_view`, computes EMA 12 and EMA 26 with the existing `exponential_moving_average` (unchanged), and prints close, both EMAs, their gap, trade minutes per hour, the time each bar's close becomes known, and bullish/bearish crossovers (rule exactly as in the draft: previous gap <= 0 and now > 0, or the reverse).
- Safety: no position state, fills, profit or loss; no files written; no network or trading imports (tests check). A missing hour is refused. Every crossover shown would be starred "educational only" until 78 bars exist.
- Real data (BTC/USD and ETH/USD, 22-23 Nov): 48 hourly bars each, EMA 12 from bar 12, EMA 26 from bar 26, 22 bars where a crossover could be detected. Observed crossovers: 0 bullish, 0 bearish in both symbols. The fast EMA stayed above the slow one for the whole visible period; the BTC/USD gap narrowed to +89 and the ETH/USD gap to +1.74 by the end of the data. Two days cannot say anything about the strategy.
- Tests: 21 new; 257 passed in `tests/` on Python 3.9 and a newer Python (236 + 21). Your Mac should report 270 with the 13 `market_data_check` tests.
- Not changed: strategy text, historical data and metadata, data-quality validator, downloader, research views, SMA/EMA functions, experiment code and output, 60 s delay, credentials, MCP configuration.
- Next step: your review. Longer downloads and any strategy implementation need your approval first.

### 2026-11-25 — Robust crossover detector (`src/research/crossover_detection.py`)
- Status: built and tested. Research only; no backtester, no position, no orders.
- Problem: the lesson's rule ("previous gap <= 0 and now > 0") gave false signals when the EMA gap touched exactly zero and bounced back (for example below, zero, below gave BEARISH). Found in review on 2026-11-24/25.
- New rule: a gap of exactly zero is a touch, not a side. The detector remembers the last clear side and signals only when a bar's clear side differs from it. The first clear side only starts the memory (no signal). An empty (NaN) gap forgets the side. Signals therefore always alternate.
- Files new: `src/research/crossover_detection.py` (detector, input checks, and two helpers for the caller: `continuous_segments`, `segment_bar_counts`), `tests/test_crossover_detection.py` (34 tests). Files edited: `src/learning/ema_crossover_lesson.py` (now imports the shared detector; docstring wording; output unchanged), `tests/test_ema_crossover_lesson.py` (the two affected assertions, plus one through-zero assertion), `TRADING_STRATEGIES.md` (draft v0.2: crossover and missing-hour wording only).
- Tests cover: normal crossovers, reversals, exact zeros, consecutive zeros, start-up zeros, NaN and NaN-plus-zero combinations (every sequence up to 6 bars checked against an independent implementation), comparison with a frozen copy of the old rule (every sequence up to 7 bars: new signals are a subset of the old, and everything dropped is a false repeat), warm-up behaviour at table level, input validation (type, length, index, infinity), no look-ahead, and import/write boundaries. Before this change, 8 deliberately broken detector versions were all caught by the draft tests.
- Missing-hour rule: the detector's reset on NaN is only a safety net. The strategy rule must be applied by the CALLER: cut the data at every missing hour, restart the EMAs, the 78-bar warm-up count and the remembered side in each piece. The two helpers and a caller-contract test show this works. The lesson's `crossover_table` still REFUSES data with a missing hour (unchanged). No backtester exists yet; it must use the segmenting.
- Real two-day data: unchanged (0 crossovers in both symbols; no exact-zero gaps).
- Not changed: historical data and metadata, validator, downloader, SMA/EMA functions, experiment code and output, 60 s delay, credentials, trading configuration.

### 2026-11-25 — Fix: `hourly_view` (and the minute views) reported missing bars as regular spacing
- Status: fixed and tested. Kept separate from the detector change.
- Bug (my earlier code): `regular_spacing` was hard-coded True for views A, C and D. With a whole hour missing (the data-quality gate only WARNS about missing bars) or a partial hour dropped from the middle, `hourly_view` still said "regular" and `require_regular_spacing()` passed.
- Fix: `regular_spacing` is now computed from the real timestamps. The `notes` get `missing_hours` (hourly) or `missing_rows` (minute views) only when something is missing, so notes for complete data are unchanged.
- Files edited: `src/research_views/bar_views.py`, `tests/test_research_views.py` (6 regression tests added; no existing test changed), `RESEARCH_VIEWS.md`.
- Known cosmetic limit: `compare_averages` now prints "UNEVEN spacing" for such a view but shows "n/a" for the gap sizes (only the trade-only view has them). Not changed.
- Tests: full suite 297 passed on Python 3.9 and a newer Python (257 + 34 detector + 6 spacing). Your Mac should report 310 with the 13 `market_data_check` tests.

### 2026-12-03 — Bar-revision sessions 2-4, rechecks and combined analysis (documentation only)
- Status: data collected and analysed; documentation updated. No code, default or experiment output was changed.
- Goal: record the live evidence on how long Alpaca's 1-minute crypto bars keep changing after they close.
- What was run (by you, on your Mac; read-only market data): sessions 2 (24 Nov 04:12 UTC), 3 (25 Nov 15:07 UTC) and 4 (2 Dec 15:34 UTC), each 2 hours at 10 s polling; rechecks of sessions 1 and 2 on 25 Nov and of session 3 on 2 Dec (the session 3 recheck file exists twice, byte-identical).
- Result (four sessions combined, 4 time blocks): 443 eligible BTC/USD and 448 ETH/USD bars; 34 and 7 revised (7.7%, 1.6%); latest first-seen age of any revision 35.4 s (BTC/USD) and 35.7 s (ETH/USD); none later than 60 s. Rechecks: 0 changes in 126 bars per symbol for each of sessions 1, 2 and 3. Evidence level "limited".
- Files new: `experiments/output/combined_report_20261203.txt`. Files edited: `BAR_REVISION_EXPERIMENT.md`, `DATA_QUALITY.md`, `DEVELOPMENT_LOG.md`. Not touched: all `experiments/output/<run>/` folders, code, tests, `data/`, `.env`, `finalization_delay_seconds` (still 60).
- Tests run: none (documentation only). The last full run you reported was 310 passed.
- Known limitations: two blocks are both Wednesday US-morning sessions; no weekend session; BTC/USD revision rate differed between sessions (2-3% vs 11-15%) for an unknown reason; 10 s polling resolution; "no change seen" is not proof of permanent finality; the analyzer's "raise to about 100 s" is a heuristic, not a measured failure.
- Next step: session 4 recheck after 17:35 UTC on 2026-12-03; weekend session (Sat 5 or Sun 6 Dec); then see whether 500+ eligible bars change the picture.

### 2026-12-07 — EMA 12/26 strategy specification review and spec v0.3 (documentation only)
- Status: documentation updated. No code, data, test or experiment file was changed. No data was downloaded and Alpaca was not contacted.
- Goal: review the existing implementation, agree the strategy rules in plain English, and record the decisions before any backtesting code.
- Files changed: `TRADING_STRATEGIES.md` (Strategy 1 draft v0.2 to v0.3), `TRADING_GLOSSARY.md` (bullish and bearish crossover definitions corrected to the touch rule), `DEVELOPMENT_LOG.md` (milestone 5 row and this entry). Originals copied first to `_doc_backups_20261207/`. Not touched: all code, `tests/`, `data/`, `experiments/output/`, `.env`, the 60 s finalization delay.
- Verified in the review (on a scratch copy outside the project): 294 tests passed and 3 were skipped (those need `alpaca-py`, which was not installed in the scratch environment; your log reports 297 passed on your Mac). The crossover lesson on the saved data gave 48 hourly bars per symbol and 0 crossovers.
- Decisions approved 2026-12-07: fill at the first 1-minute bar at or after signal time + 60 s; spread paid explicitly and quote-based fills flagged; a predeclared cost grid; simulated cash $10,000 and $1,000 per trade (one position at a time); no stop-loss in the baseline; forced close at gaps and at the end of the data, labelled; holdout kept untouched; six-month data plan (2026-06-07 to 2026-12-06; 110/36/37 days). The download itself is NOT approved.
- Why the fill rule changed: v0.2 filled at the next hourly open at the same instant as the signal, which assumed zero delay and a price already known. Measured on 22-23 Nov, the first minute of the hour had no trades in 26 of 48 hours (BTC/USD) and 34 of 48 (ETH/USD).
- Known limitations: no fee, spread or slippage values are set (fee schedule not yet verified); the Proposed items in the spec are not yet approved; whether Alpaca returns data back to June is unconfirmed; the number of crossovers in six months is unknown.
- Next step: your decision on the Proposed items; then, as separate approvals, a read-only check of Alpaca's official fee documentation and the data download in small runs.
- Learning notes: the eight-topic EMA review was completed in chat (all answers correct). It is not yet recorded in `LEARNING_LOG.md`; that needs your decision.

### 2026-12-07 — Fee check (read-only) and first "do not act" rule (documentation only)
- Status: documentation updated. No code, data or test changed. Alpaca's trading API, account and market data were not contacted; only public documentation pages were read.
- Files changed: `TRADING_STRATEGIES.md` (cost and no-trade bullets, open-items list), `DEVELOPMENT_LOG.md` (this entry). Copy of the files before this edit: `_doc_backups_20261207_after_v03/`.
- Fee baseline approved: 25 bps (0.25%) per side, Tier 1 taker, from Alpaca's public crypto fee documentation (read 2026-12-07). 0 bps is a diagnostic reference only. Tier 1 is a research assumption, not a verified account tier. Not established: paper-trading fees, any spread or markup policy, minimum or maximum fees.
- Spread and slippage: still unknown; no numerical value assigned until measured or verified.
- "Do not act" rule 1 approved: no entry or exit signals during the 78-bar warm-up. Rules 2 to 4 remain Proposed.
- Next step: review "do not act" rules 2 to 4 one at a time.

### 2026-12-07 — "Do not act" rules 1 to 5 and fill reporting approved (documentation only)
- Status: documentation updated. No code, data or test changed; no download; Alpaca not contacted.
- Files changed: `TRADING_STRATEGIES.md` (Strategy 1 v0.3), `DEVELOPMENT_LOG.md` (this entry). Copies before each step are in `_doc_backups_20261207*/` folders.
- Approved: (1) no signals during the 78-bar warm-up; (2) a missing hour is a note under rule 1, not a separate rule; (3) only data that passed the data-quality gate is used, WARNs pass but their counts and kinds are reported, a missing or unusable fill bar skips an entry, `TradeFlagError` stops the run; (4) no signal is acted on before the signal bar has passed `finalization_delay_seconds`, with a testable fill-time requirement and the zero-latency limitation stated; (5) entries are never delayed, exits and forced closes are filled at the first usable minute after the intended one with no delay cap and a `DELAYED` label, and `UNFILLED` positions at the end of the data are marked at the last close and reported separately with their count and last mark.
- Fill reporting (approved, reporting only, not a trading rule): record `has_trades`, `trade_count` and `volume` of the fill minute and `trade_minutes` of the signal bar; compare fills with and without trades as a diagnostic only; never use them to accept or reject a fill or to change a fill price afterwards.
- Proposed variant listed, not approved: latency sensitivity (fill one minute later).
- Still open: spread and slippage values; Proposed items that remain in the spec (benchmark start alignment, Sharpe and Sortino warning, holdout code guard with continuous EMA); the download itself.
- Next step: review the remaining Proposed items; no code is authorized.

### 2026-12-07 — Benchmarks and holdout protection approved (documentation only)
- Status: documentation updated. No code, data or test changed; no download; Alpaca not contacted.
- Files changed: `TRADING_STRATEGIES.md`, `DEVELOPMENT_LOG.md`. Copies before these edits: `_doc_backups_20261207_before_benchmark/` and `_doc_backups_20261207_before_holdout/`.
- Benchmarks approved: stay-in-cash; buy-and-hold from the first legitimate entry bar (primary); buy-and-hold over the strategy's active periods (diagnostic, not a continuous investment); buy-and-hold over the full window (opportunity cost). None is computed for the holdout until unlock.
- Holdout protection approved: the holdout is partially exposed (BTC/USD hourly sample 19-24 Nov; both symbols' 1-minute bars 22-23 Nov; live bars watched by the revision experiment 23 Nov to 2 Dec, analysed for revision timing only), disclosed with its results; initial download limited to 2026-06-07 to 2026-10-30 and not yet approved; holdout download deferred until the design is frozen; tested code guard later; freeze record and a single evaluation; holdout-derived information withheld until unlock.
- Still Proposed: EMAs computed continuously over the whole series; Sharpe and Sortino warning; latency sensitivity variant.
- Still open: spread and slippage values; benchmark exit costing; code guard design for the existing November files; the initial download itself.
- Next step: decide how the code guard treats the November lesson files. No code is authorized.

### 2026-12-08 — Holdout code-guard design approved (documentation only)
- Status: documentation updated. No code, data or test changed; no download; Alpaca not contacted.
- Files changed: `TRADING_STRATEGIES.md`, `DEVELOPMENT_LOG.md`. Copies before this edit: `_doc_backups_20261208_before_guard/`.
- Approved design (Option A): a separate guarded data-access function for backtest and strategy code; refuses data dated 2026-10-31 or later until an explicit, recorded unlock; fails closed if the unlock record is missing, malformed or ambiguous; tests detect direct use of `load_bars` or direct file reads by backtest or strategy code; lesson scripts, the 22-23 Nov exercises and the BTC/USD sample CSV stay lesson-only and are disclosed as exposures.
- Not authorized: implementation of the guard, the 146-day download, any backtest code.
- Next step: decide the remaining Proposed items (EMAs continuous across split boundaries; Sharpe and Sortino warning).

### 2026-12-08 — Indicator continuity and Sharpe/Sortino rules approved (documentation only)
- Status: documentation updated. No code, data or test changed; no download; Alpaca not contacted.
- Files changed: `TRADING_STRATEGIES.md`, `DEVELOPMENT_LOG.md`. Copies before these edits: `_doc_backups_20261208_before_ema_continuity/` and `_doc_backups_20261208_before_sharpe/`.
- Indicator continuity approved: EMA state, warm-up count and remembered side continue across period boundaries and reset only at genuine gaps; strictly chronological; trades attributed to the period of their entry signal; no automatic close at a boundary; open positions at the end of the dataset reported as `UNFILLED`; the initial backtest stops at 2026-10-30 and the November lesson data never enters the EMA calculations.
- Sharpe and Sortino approved as context only: hourly marked-to-market equity returns after costs, risk-free rate 0 (stated), 8,760 hours per year, reported with trade and observation counts, flagged "too few observations" below a threshold declared before the first run, and labelled PROVISIONAL if no threshold has been declared. The threshold is not chosen.
- Still Proposed: the latency sensitivity variant (a future research variant).
- Still open: spread and slippage values; how buy-and-hold's final exit is costed; the Sharpe/Sortino threshold; implementation of the holdout guard and the unlock-record format; the initial 146-day download.
- Next step: decide buy-and-hold exit costing. No code is authorized.

### 2026-12-08 — Benchmark costing approved (documentation only)
- Status: documentation updated. No code, data or test changed; no download; Alpaca not contacted.
- Files changed: `TRADING_STRATEGIES.md`, `DEVELOPMENT_LOG.md`. Copies before this edit: `_doc_backups_20261208_before_bh_costs/`.
- Approved: headline buy-and-hold pays the full cost model on entry and final exit; a reference line marked to market with no exit cost is shown and labelled; the active-period diagnostic is one costed round trip per active stretch, with the number of stretches and their costs reported; stay-in-cash has no costs.
- Strategy rules for Strategy 1 (v0.3) are now fully specified except the open values below. Still open: spread and slippage values; the Sharpe/Sortino threshold; implementation of the holdout guard and the unlock-record format; the initial 146-day download. Still Proposed: the latency sensitivity variant.
- Next step: decide the order of the remaining work. No code is authorized.

## Current known constraints
- Verify current Alpaca documentation for account eligibility, regional availability, supported crypto symbols, historical data access, timeframe limits, data entitlements, fees and API behavior.
- Do not assume all stock API features apply to crypto.
- Do not assume a paper environment perfectly models live fills, spread or liquidity.
- Telegram alerts are informational only and cannot trigger orders.
- No live trading is authorized.
