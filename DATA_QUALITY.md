# Data Quality Module

Code: `src/data/data_quality.py` · Command line: `src/data/check_data_quality.py` · Tests: `tests/test_data_quality.py`

The module checks bar (candle) and quote data and decides whether it may be passed to the next module. It never connects to Alpaca and has no trading functionality.

## What each status means

| Status | Meaning | What the gate does | What you should do |
|---|---|---|---|
| PASS | The check found nothing unusual. | Lets data through. | Nothing. |
| INFO | Worth knowing, not a defect (zero-volume bars, opens that differ from the previous close, a skipped check). | Lets data through. | Read it once; understand it. |
| WARN | Unusual: a missing bar, a big one-minute move, volume and trades disagreeing, bars out of order. | Lets data through by default (`reject_at=Status.FAIL`). Rejects if you choose `reject_at=Status.WARN`. | Look at the data. Decide whether the warning matters for the strategy using it. |
| FAIL | Malformed, internally impossible, stale, or from the future. | Raises `DataQualityError`. No `ValidatedBars` object is created. | Do not use the data. Find the cause. |

## Checks

| Function | Detects | Worst status |
|---|---|---|
| `check_timestamps` | Unparseable, naive (no timezone) or non-UTC timestamps; bars off the interval grid | FAIL / WARN |
| `check_ordering` | Bars not oldest-first (sorted for you) | WARN |
| `check_duplicates` | Same timestamp twice | FAIL |
| `check_missing_bars` | Absent intervals between first and last bar (never filled in) | WARN |
| `check_numeric_values` | Missing, non-numeric or infinite values | FAIL |
| `check_price_sanity` | Prices <= 0; moves above `big_move_pct` | FAIL / WARN |
| `check_ohlc_consistency` | High below open/close/low, low above them, VWAP outside the range | FAIL / WARN |
| `check_volume_trade_consistency` | Negative volume or trades; volume and trade count disagreeing | FAIL / WARN |
| `report_zero_volume` | Counts zero-volume bars and the longest run | INFO (WARN only if you set `zero_volume_warn_fraction`) |
| `check_bar_freshness` | Newest bar too old, or in the future | FAIL |
| `check_provisional_bars` / `provisional_mask` | Bars still forming or closed less than the delay ago | INFO (they are excluded) |
| `check_quote_freshness` | Old, future-dated, crossed or invalid quotes; wide spread | FAIL / WARN |
| `check_bar_vs_quote` | Newest close far from the quote midpoint | WARN |

## Zero-volume bars

Alpaca fills a bar that had no trades with quote-midpoint prices (stated in its historical crypto data documentation). A zero-volume bar is therefore normal data. The module counts and reports them and never removes or rejects them. Whether a *strategy* can use such bars is a separate decision made later; volume-based indicators in particular will be distorted by them. In our saved sample, 25% of BTC/USD bars and 70% of ETH/USD bars had zero volume.

## The gate: how bad data is kept out of strategies

```python
from src.data.data_quality import require_valid_bars, DataQualityError

try:
    validated = require_valid_bars(df, "BTC/USD")      # live use: freshness is enforced
except DataQualityError as err:
    print(err)                 # why it was rejected
    print(err.report.format()) # every check
else:
    my_strategy(validated)     # future modules accept ValidatedBars, not raw DataFrames
```

- `ValidatedBars.bars` contains **settled bars only**, sorted, numeric, with UTC timestamps.
- Provisional bars are held back (counted in `provisional_dropped`), never silently mixed in.
- `require_fresh=False` exists for historical data. Using it is visible: the report says "skipped on request".
- Python cannot make `ValidatedBars` impossible to forge, but it cannot be built by accident, and a test checks this.

## The finalization delay is an assumption, not a fact

`QualityConfig.finalization_delay_seconds` (default 60) says how long after a bar closes we keep treating it as provisional. **No delay is guaranteed to give finality.**

What we have actually observed (one session, two symbols):
- One BTC/USD bar captured at the instant it closed changed its close afterwards. Open, high, low, volume, trades and VWAP did not change.
- The ETH/USD bar captured at the same instant did not change.
- Bars captured 60 seconds or more after closing, 38 of them, still matched when fetched again about 19 minutes later.

That is a small sample. It says 0 seconds is not enough and gives no proof that 60 seconds is.

### How to measure it (suggested next experiment)

1. Every 10 seconds for at least 10 minutes after each minute closes, fetch the newest ~5 bars for each symbol (read-only) and store `bar_time`, `fetched_at` and all seven values.
2. For each bar, find the last moment any value changed. `settling time = last change time - bar close time`.
3. Collect hundreds of bars, at quiet and busy times and on weekdays and weekends, for both symbols.
4. Look at the whole distribution, especially the largest value, not the average. Choose a delay comfortably above the largest settling time seen, and write down the sample size.
5. Separately, re-fetch yesterday's bars today and compare them with what you stored, to look for late revisions that the short experiment cannot see.
6. Repeat the test now and then. Alpaca can change its data pipeline without notice.

Until then, treat the default as a cautious placeholder and keep `reject_at=Status.WARN` available for stricter runs.

## Configuration

All thresholds are in the frozen dataclass `QualityConfig`; the checks contain no hidden numbers. Create a variant with `dataclasses.replace(DEFAULT_CONFIG, finalization_delay_seconds=120)`. Invalid settings raise `ValueError` immediately.

## Run

```bash
cd "AI trading Bot"            # the project root
source .venv/bin/activate
pytest -v                      # all tests (new and old)
python -m src.data.check_data_quality --historical     # check market_data_check/data/*.csv
```

## Known limitations
- The checks look at the data you pass in. They cannot know whether Alpaca's numbers match the real market.
- A one-minute move above `big_move_pct` may be real; a human should look before concluding it is a bad print.
- Missing-bar detection only looks between the first and last bar supplied.
- The module has been tested on offline data (real bars from the MCP test plus deliberately broken variations). Live end-to-end use with fresh data from the SDK has not yet been run.

---

## Update 2026-11-24: bar-revision experiment tools built (default NOT changed)

Tools to measure the settling time described above now exist: see `BAR_REVISION_EXPERIMENT.md`
(`experiments/run_bar_revision_experiment.py`, `analyze_bar_revisions.py`, `recheck_bar_revisions.py`).

- **Status:** built and tested offline with simulated feeds. No live measurement has been run yet, so there is still **no new evidence** about Alpaca's real behaviour. *(Superseded on 2026-12-03: see "Update 2026-12-03" at the end of this file.)*
- **`finalization_delay_seconds` stays at 60.** Nothing in the code or configuration was changed. The experiment's report only *suggests*; any change to the default must be made deliberately, with the evidence and sample size written down here.
- **Same definition:** the experiment measures age from the bar's *close*, which is the same quantity the delay uses (`now >= bar_start + interval + delay`), so its results can be compared with the setting directly.
- **When to revisit:** after about 500 eligible bars per symbol across at least two sessions at different times, plus a next-day recheck.


### Update — three experiment-tool fixes (no change to this module)
- `finalization_delay_seconds` is **still 60**. No live evidence has been collected that justifies a different value (the first live runs were 1 minute and about 10 minutes, with insufficient evidence).
- Fixed in the experiment tools only: request timeouts on Alpaca calls, recheck ignores bars not watched at least 300 s after close, and "independent sessions" are now time blocks rather than run folders. Details are in `BAR_REVISION_EXPERIMENT.md`.

### Update 2026-12-03: first live evidence on settling time (default NOT changed)
- Four 2-hour live sessions (23 Nov to 2 Dec 2026) give 443 eligible BTC/USD and 448 ETH/USD bars in 4 time blocks. Details: `BAR_REVISION_EXPERIMENT.md` ("Results so far") and `experiments/output/combined_report_20261203.txt`.
- Observed: 34 BTC/USD and 7 ETH/USD bars changed after closing (7.7% and 1.6%). All were first seen in their final form 30-36 s after close. None changed later than 36 s, and none after the 60 s delay. Rechecks of sessions 1-3 (43 h to 6.9 days later) found 0 changes in 126 bars per symbol each.
- The 60 s delay is about 24 s above the slowest revision seen. That is a margin from four sessions, not a guarantee.
- Evidence level is "limited" (500 eligible bars on the thinner symbol are needed for "moderate"). No weekend session yet.
- `finalization_delay_seconds` stays at **60**. The analyzer suggests "consider raising to about 100 s"; that is heuristic advice, and any change must be a deliberate decision recorded here with the sample size.
- When to revisit: after a weekend session, the session 4 recheck, and at least 500 eligible bars per symbol.
