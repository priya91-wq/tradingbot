# Historical Data Module (`src/history/`)

Research and data only. This module downloads historical 1-minute BTC/USD and ETH/USD bars from Alpaca (read-only market data), checks them, saves them as CSV files, and loads them back safely. It contains no trading code, no order functions and no signals.

## Why it exists
Backtests and lessons need the same data every time. Downloading once, checking once and saving locally means: results can be repeated, we do not hammer Alpaca, and bad data is stopped at the door instead of discovered after a strategy "worked".

## Architecture

```
Alpaca (read-only)  ->  fetcher.py      one UTC day at a time; timeouts; retries; backoff
                    ->  downloader.py   clean -> existing data-quality gate -> decide
                    ->  store.py        CSV + meta.json per day; never overwrites
                    ->  loader.py       fingerprint check + gate again -> ValidatedBars
```

| File | Purpose |
|---|---|
| `config.py` | All settings in one frozen object (folders, limits, timeouts, coverage rule). |
| `fetcher.py` | The only code that talks to Alpaca. Retries temporary errors, stops on permanent ones. |
| `store.py` | Writes and reads day files. Exclusive-create (never overwrite), fingerprints, orphan detection. |
| `downloader.py` | The workflow and the outcome of every requested day. |
| `loader.py` | `load_bars()`: the door research code should use. |
| `download.py` | Command-line tool to download. |
| `show_history.py` | Command-line tool to list and inspect saved data. |
| `example_load.py` | Small example of loading a saved day with pandas. |

## Where files go
```
data/history/BTC-USD/1Min/2026-11-19.csv
data/history/BTC-USD/1Min/2026-11-19.meta.json
```
Add `data/history/` to `.gitignore` (the downloaded data can be large and can be re-created). Columns: `timestamp, symbol, open, high, low, close, volume, trade_count, vwap`.

## How the key problems are handled

**Timestamps.** Every timestamp is saved as explicit UTC text such as `2026-11-19T00:00:00Z`. A timestamp is the START of its one-minute bar. A "day" is a UTC day (00:00 to 24:00 UTC). Malaysia time is UTC+8, so the UTC day 2026-11-20 begins at 08:00 MYT on 2026-11-20. Downloads with timestamps that have no timezone are refused rather than guessed.

**Duplicates.** One file per symbol per UTC day. A day that is already saved is skipped, so overlapping requests cannot create duplicates. Within a download, bars outside the requested day are dropped and counted, exact duplicate rows are dropped and counted, and duplicates that disagree are kept so that the data-quality gate rejects the day.

**Missing bars.** Never invented or filled. A day with at least 95% of its 1,440 bars is saved and its missing count is written in the meta file (and the gate's warning is recorded). A day below that is rejected and not saved. Change the threshold deliberately with `--min-coverage`.

**Settled vs recent bars.** Only whole UTC days that ended at least 1 hour ago are saved. Newer days are reported as `not_settled` (recent/provisional) and are never stored. This storage rule is separate from the gate's 60-second `finalization_delay_seconds`, which is unchanged and still runs on every load. We chose 1 hour because the revision experiment has only watched bars for about 10 minutes; the rechecks and further sessions will tell us whether that margin is sensible.

**Corrupted or incomplete data.** Four layers: (1) incomplete or failing days are not saved; (2) the CSV is written first and its meta file last, so a half-written day has no meta file and is an "orphan" that is never trusted; (3) each file has a SHA-256 fingerprint that is re-checked on every load, so an edited or damaged file is refused; (4) `load_bars()` runs the data-quality gate again on the joined range and returns `ValidatedBars`.

**Never silently overwrite.** Data files are created in exclusive mode, which makes the operating system refuse if the file exists. There is no delete, rename or replace anywhere in the module (a test scans for this). To re-save a day you must delete its two files yourself, on purpose. `--verify-existing` re-downloads and compares but never writes.

**API errors, rate limits, timeouts.** The SDK session gets a connect timeout (5 s) and read timeout (30 s). Temporary failures (timeouts, connection errors, HTTP 429, 500, 502, 503, 504) are retried up to 4 more times, waiting 5, 10, 20, then 40 seconds. Permanent errors (for example 403) stop at once. The Alpaca library also retries 429 itself a few times, so one of our attempts can take about 10 s. After 3 failed days in a row the run stops. A pause of 1 s separates requests. No secret is ever printed; messages are redacted.

## Commands (run from the project root, with the virtual environment active)

```bash
# 1. plan only: no network, nothing written
python -m src.history.download --symbol BTC/USD ETH/USD --start 2026-11-22 --end 2026-11-23 --dry-run

# 2. download (read-only market data)
python -m src.history.download --symbol BTC/USD ETH/USD --start 2026-11-22 --end 2026-11-23

# 3. list what is saved
python -m src.history.show_history --symbol BTC/USD

# 4. load a range through the safety checks
python -m src.history.show_history --symbol BTC/USD --start 2026-11-22 --end 2026-11-23

# 5. example of loading with pandas
python -m src.history.example_load --symbol BTC/USD --day 2026-11-22

# 6. later: compare a fresh copy with what is saved (writes nothing)
python -m src.history.download --symbol BTC/USD --start 2026-11-22 --end 2026-11-23 --verify-existing
```
Both `--start` and `--end` are included. Exit code 0 means fine, 1 means some day failed or was rejected, 2 means the command was wrong.

## Loading in your own code
```python
from datetime import date
from src.history.loader import load_bars

validated = load_bars("BTC/USD", date(2026, 11, 22), date(2026, 11, 23))   # raises if anything is wrong
bars = validated.bars.set_index("timestamp")                                # a normal pandas table
print(bars["close"].resample("1h").last().head())
```
Plain `pd.read_csv(path, parse_dates=["timestamp"])` also works for one file, but it skips every safety check.

## Outcomes you may see
`stored`, `skipped_stored`, `skipped_orphan`, `not_settled`, `rejected`, `no_data`, `failed`, `not_attempted`, `would_download` (dry run), `verified_same`, `verified_differs`.

## First real download (2026-11-24)
- All 4 symbol-days stored, 1,440 bars each, 0 missing; fingerprints verified independently.
- BTC/USD hourly bars rebuilt from the saved 1-minute bars matched Alpaca's separately downloaded hourly bars exactly for all 48 hours.
- Bars that the revision experiment watched live (session 1) were identical in the saved history about 19 hours later (252 bars, 0 changed).
- **Many 1-minute bars have zero volume**: BTC/USD 59%, ETH/USD 86% of bars on these two days. They are kept and are not errors, but their prices come from quote midpoints rather than trades. Treat 1-minute indicators and any strategy built on them with this in mind.
- The only warnings were "big one-bar moves" (over 1%) at 13:55-13:59 UTC on 23 Nov, during a sharp rise. They are recorded in the meta files, not hidden.

## Known limitations
- Unit tests use fake Alpaca replies and synthetic prices. The first real download (22-23 Nov 2026, both symbols) saved all 4 days with 1,440 bars each, but two days is a small sample: the 95% coverage rule and 1-hour settle margin are still unproven for other dates.
- Only the US crypto feed, 1-minute bars, BTC/USD and ETH/USD.
- The 1-hour settle margin is a cautious assumption, not a measured value.
- Stored days are a snapshot of what Alpaca returned at download time. If Alpaca later revises old bars, `--verify-existing` can show it, but nothing updates automatically (by design).
- CSV is simple but slow and large for many months of data; a database (SQLite) is a later option.
- The module does not yet download "today" or build a live feed; it is for settled history only.
