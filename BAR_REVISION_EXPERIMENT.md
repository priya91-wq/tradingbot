# Bar-Revision Experiment

**Question:** after a one-minute crypto bar closes, how long do its values keep changing in Alpaca's historical data?
**Why:** `QualityConfig.finalization_delay_seconds` (default 60) is an unverified assumption. This experiment collects evidence for it.
**Status:** tools built and tested. Four live 2-hour sessions were collected (2026-11-23 to 2026-12-02) and analysed; see "Results so far" below. Evidence level is still "limited". The 60 s default has not been changed.

Everything here is read-only. Only the market-data client is used. There is no trading client in these files, and a test checks the source for trading calls.

## Files

| File | Role |
|---|---|
| `experiments/run_bar_revision_experiment.py` | Collector. Polls Alpaca and appends everything it receives to CSV files. Decides nothing. |
| `experiments/analyze_bar_revisions.py` | Reads saved runs, prints the summary, saves `bar_summary.csv` and `analysis_report.txt`. No network. |
| `experiments/recheck_bar_revisions.py` | Hours or days later, re-downloads the bars and compares them with the last values we saw. Looks for late revisions. |
| `src/research/bar_revision.py` | The analysis functions (change detection, statistics, recommendation). |
| `tests/test_bar_revision.py` | Offline tests with a fake clock and fake Alpaca feed. |

## How to run

From the project root, with the virtual environment active:

```bash
# 1. smoke test: 1 minute, confirms the files are written
python -m experiments.run_bar_revision_experiment --duration-minutes 1

# 2. real sessions: keep the Mac awake
caffeinate -i python -m experiments.run_bar_revision_experiment --duration-minutes 120

# 3. look at the results
python -m experiments.analyze_bar_revisions experiments/output/<run_id>
python -m experiments.analyze_bar_revisions experiments/output/<run_a> experiments/output/<run_b>   # combine runs

# 4. the next day: any late revisions?
python -m experiments.recheck_bar_revisions experiments/output/<run_id>
```

Options: `--interval` (seconds between polls, default 10), `--duration-minutes` (default 60), `--lookback-bars` (default 12), `--symbols`, `--output-root`, `--connect-timeout` (default 5 s), `--read-timeout` (default 15 s). Stop early with Ctrl+C; data saved so far is kept. Each run creates its own new folder and never reuses or overwrites one.

Before a long run: make sure macOS sets the time automatically. **All ages are computed with your computer's clock.**

## How much data is enough?

A 2-hour run gives roughly 100 usable bars per symbol (the first 12 bars already existed when you started, and the newest ones were not watched long enough). The analyzer labels the evidence:

| Eligible bars on the thinner symbol | Label | Meaning |
|---|---|---|
| under 100 | insufficient | Pilot only. Do not change any default. |
| 100 to 499 | limited | Can suggest raising the delay. Not enough to lower it. |
| 500 or more | moderate | Reasonable, but see the note about runs below. |

**Sample-size arithmetic (checked against the first live runs).** A 120-minute run sees about 120 bars per symbol. Roughly 12 were already closed when the run started and are ineligible (first seen too long after close), and the newest ~5 were not watched for the required 300 s. That leaves about 100 eligible bars per 2-hour run. Five 2-hour runs would therefore land at about 500: right on the "moderate" line, with no margin. Any dropped bar, interrupted run or error-heavy period pushes it below. Plan for a sixth session or make some sessions longer, and treat the label as the minimum, not a target.

**Independent time blocks.** Aim for sessions at different times: a weekday afternoon (US hours), a weekday overnight (US time), and a weekend. Revisions may depend on market activity. Back-to-back runs share the same market conditions, so they do **not** count as separate tests. The analyzer groups runs that are within `session_block_hours` (default 6 h) of each other into one **time block** and reports "N independent time block(s)". Lowering the delay is only ever suggested when the label is "moderate" **and** at least two time blocks are present. Five runs in one afternoon = one block = no lowering suggestion.

## Output files (inside `experiments/output/<run_id>/`)

**`observations.csv`**: one row per bar per poll

| Column | Meaning |
|---|---|
| `run_id`, `poll_id`, `symbol` | Which run, which poll (0, 1, 2, ...), which pair |
| `bar_time_utc` | The bar's start time (UTC). The bar closes 60 s later. |
| `request_sent_utc`, `response_received_utc` | When we asked and when the answer arrived (UTC, from your clock) |
| `latency_ms` | Response time. Slow answers make timing less certain. |
| `age_s` | `response_received − bar close`, in seconds. Negative = bar still forming. |
| `open, high, low, close, volume, trade_count, vwap` | The seven values exactly as received |

**`polls.csv`**: one row per request, including failures

`scheduled_utc`, `scheduler_lag_ms` (how late the poll started), `status` (`ok`, `partial` = some malformed bars dropped, `error`), `error_type`, `error_message` (short, with any key value removed), `bars_returned`, `newest_bar_utc`.

**`run_meta.json`**: settings, Python and alpaca-py versions, start and end time, why the run stopped, skipped ticks.

## Definitions

- **Age** = observation time − bar close. Age 30 means 30 seconds after the bar closed.
- **Change** = two consecutive observations of the same bar that differ in any of the seven values (tolerance 1e-9).
- Three kinds of change:
  - *formation*: the newer observation is still before the close. Normal; ignored.
  - *boundary*: older observation before the close, newer after it. The bar may simply have finished forming, so we cannot call this a revision.
  - *post-close*: both observations after the close. A true revision of a closed bar.
- **Last change age** = age of the observation that first showed the final values (boundary and post-close changes). It is an *upper bound* on when the change happened: it happened sometime between the previous poll and this one. This is the number to compare with the 60-second delay.
- **Eligible bar**: first seen no later than 30 s after its close, watched for at least 300 s after the close, and with no gap longer than 3 poll intervals in that window. Bars that fail this are listed with a reason, never silently dropped.

## Guarding against false conclusions

| Risk | What the tools do |
|---|---|
| A slow reply looks like a revision | Times use when the reply was *received*, not when the poll was scheduled. A slow reply carrying the same values creates no change. If a change involves a reply slower than 3 s, it is flagged `latency_suspect`. |
| A stale reply looks like a revision | If values go back to an earlier value, the bar is flagged `reverted` instead of being treated as a clean revision. |
| Missing observations | Failed polls are recorded in `polls.csv`. A bar with an observation gap is not eligible. A bar missing from a poll between two appearances is counted. |
| Bar appears late | Reported separately (`first observed N s after close`). It is evidence about availability, not about revisions. |
| "It stopped changing, so it is final" | Never claimed. The report says so, and the recheck step looks for revisions hours later. |
| Clock error | Cannot be detected by the tools. Keep the Mac clock synchronised. |

## Statistics used

- **Rate with a confidence interval.** If k of n eligible bars changed, the rate is k/n. We show a 95% Wilson interval, which stays sensible for small n and for k = 0. With 0 changes in 100 bars, the true rate could still be about 3.7%. The "rule of three" says roughly 3/n.
- **Median, 90th and 95th percentile, maximum** of last change age. With fewer than about 100 revised bars, percentiles are rough, and the **maximum** matters most because a delay must cover the worst case, not the typical one.
- **Resolution.** Polling every 10 s means a change is only located to within about 10 s plus the reply latency.
- **Candidate delay** = (largest last change age, or if nothing changed, the age at which bars were first seen stable) + poll interval + p95 latency, multiplied by a safety factor of 2 and rounded up to 10 s. The safety factor is a judgement, not a statistical result. If a change was seen after the current 60 s, the report says RAISE. It never suggests lowering without moderate evidence from at least two independent time blocks (not run folders).

## Results so far (updated 2026-12-03)

Four live 2-hour sessions, polling every 10 s, BTC/USD and ETH/USD, market data only.
Full combined analysis: `experiments/output/combined_report_20261203.txt`.

| Session folder | Start (UTC) | Eligible (BTC / ETH) | Revised (BTC / ETH) | Latest first-seen age (BTC / ETH) |
|---|---|---|---|---|
| 20261123T174110Z | Mon 23 Nov 17:41 | 116 / 116 | 4 / 4 | 30.9 s / 31.2 s |
| 20261124T041230Z | Tue 24 Nov 04:12 | 107 / 107 | 2 / 0 | 30.5 s / none |
| 20261125T150734Z | Wed 25 Nov 15:07 | 110 / 115 | 16 / 2 | 35.4 s / 35.7 s |
| 20261202T153430Z | Wed 2 Dec 15:34 | 110 / 110 | 12 / 1 | 33.8 s / 31.6 s |
| **Combined (4 time blocks)** | | **443 / 448** | **34 / 7** | **35.4 s / 35.7 s** |

- **Observed:** no revision was first seen later than 36 s after close, and none after 60 s. Every revised bar changed its `close`. Evidence level is "limited" (443 eligible bars on the thinner symbol; "moderate" needs 500).
- **Yield:** 107-116 eligible bars per symbol per 2-hour session, as predicted above.
- **Rechecks:** sessions 1, 2 and 3, rechecked about 43 h, 33 h and 6.9 days after they ended, showed 0 changes in 126 bars per symbol each. Session 4 recheck is pending.
- **Limits:** two of the four blocks are Wednesday US-morning sessions a week apart; no weekend session yet. BTC/USD revision rates differed (2-3% in sessions 1-2, 11-15% in sessions 3-4); the reason is unknown (hypothesis: time of day or market activity). "No change seen" is not proof of permanent finality.
- **Decision:** `finalization_delay_seconds` stays at 60. The analyzer's "consider raising to about 100 s" is advisory (2x safety factor over the worst case seen, 36 s).
- **Combined reports:** the analyzer writes its report into the FIRST folder given and never overwrites, so a combined analysis is not saved by default. To save one, pipe it into a new file, for example `python -m experiments.analyze_bar_revisions A B C D | tee experiments/output/combined_report_<date>.txt`. The saved text will also include the analyzer's "already exists; not overwritten" lines.

## Limits

- The live experiment follows each bar for about 10 to 11 minutes (the lookback window of 12 bars). Later revisions need `recheck_bar_revisions`.
- **No forming bar was seen in the first live runs.** Alpaca returned only closed bars (bars first appeared 0.2 to 7.9 s after close), so "formation changes" could not be measured. This is an observation from two short runs, not a guarantee.
- **Request timeouts.** Every Alpaca request now has a connect timeout (5 s) and a read timeout (15 s), installed on the SDK's HTTP session by `src/research/http_timeout.py`. A timeout is recorded as an error row and the run continues; if the timeout cannot be installed the run refuses to start. Not covered: a hang inside the operating system's DNS lookup. alpaca-py also retries HTTP 429/504 itself (3 attempts), which is counted as one slow poll.
- **Recheck eligibility.** `recheck_bar_revisions` only compares bars whose last observation was at least 300 s after close (`--min-follow`). Newer bars may simply have been unfinished when last seen, and comparing them produced false alarms. Skipped bars stay in the saved `recheck_<UTC>.csv` with status `not_checked` and the reason. A result of "identical" does not prove a bar can never change later.
- **Suggested first step:** a 15-minute pilot with the new code before the long sessions, to confirm timeouts and files behave on your Mac. Done on 2026-11-23: run 20261123T172027Z (15 minutes, 83 polls, completed; 5 eligible bars).
- Results describe Alpaca's data pipeline today; it can change without notice.
- Bars are built from quote midpoints when no trades occur, so behaviour may differ between quiet and busy periods. That is why sessions at different times matter.
- Polling the same endpoint repeatedly does not guarantee we see every intermediate state.
