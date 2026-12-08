"""
downloader.py -- the workflow: PLAN -> DOWNLOAD -> CLEAN -> CHECK -> STORE, one UTC day at a time.

Why one day at a time?
  * A day is the unit we save, so overlapping requests can never create duplicate rows:
    a day is either already stored (we skip it) or not (we download it).
  * Small requests are easier to retry, and a failure only costs one day.

What happens to each requested day (the "outcome")
    skipped_stored      already saved: left exactly as it is
    skipped_orphan      only half of the file pair exists: reported, never touched
    not_settled         day ended less than the settle margin ago ("recent/provisional"): not saved
    stored              downloaded, cleaned, passed the gate, saved
    rejected            downloaded but NOT trusted (gate FAIL, or too many missing bars): not saved
    no_data             Alpaca returned nothing for that day: not saved
    failed              could not download even after retries: not saved
    not_attempted       the run stopped early after several failed days in a row
    would_download      (dry run only) what would happen; nothing contacted
    verified_same / verified_differs   (--verify-existing) a fresh copy was compared with the
                        saved day; NOTHING is written either way
"""

import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, List, Sequence, Tuple

import numpy as np
import pandas as pd

from src.data.data_quality import DEFAULT_CONFIG, DataQualityError, Status, require_valid_bars
from src.history.config import HistoryConfig
from src.history.fetcher import RAW_COLUMNS, VALUE_FIELDS, FetchError, fetch_with_retries
from src.history.store import (AlreadyStoredError, HistoryError, IntegrityError, day_state, read_day_csv,
                               write_day)


@dataclass
class DayResult:
    symbol: str
    day: date
    outcome: str
    detail: str = ""
    rows: int = 0
    missing: int = 0


def day_bounds(day: date) -> Tuple[datetime, datetime]:
    """[start, end) of a UTC day."""
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def is_day_settled(cfg: HistoryConfig, day: date, now: datetime) -> bool:
    """True only once the whole day ended at least `settle_margin_seconds` ago.

    Bars from a day that is still running, or only just ended, are "recent / provisional":
    they may still be revised, so they are never saved as history.
    """
    _, end = day_bounds(day)
    return now >= end + timedelta(seconds=cfg.settle_margin_seconds)


def clean_day_frame(raw: pd.DataFrame, day: date) -> Tuple[pd.DataFrame, dict]:
    """Tidy a downloaded table WITHOUT inventing anything. Returns (table, notes).

    1. every required column must exist (otherwise ValueError)
    2. timestamps must be timezone-aware (naive = unknown timezone = ValueError)
    3. bars outside the requested UTC day are dropped (and counted)
    4. exact duplicate rows are dropped (and counted); duplicates that DISAGREE are kept,
       so the data-quality gate will reject the day
    5. sorted oldest first
    """
    missing_cols = [c for c in RAW_COLUMNS if c not in raw.columns]
    if missing_cols:
        raise ValueError(f"download is missing column(s): {', '.join(missing_cols)}")
    frame = raw[list(RAW_COLUMNS)].copy()
    stamps = pd.to_datetime(frame["timestamp"])
    if stamps.dt.tz is None:
        raise ValueError("download has timestamps without a timezone; refusing to guess")
    frame["timestamp"] = stamps.dt.tz_convert("UTC")
    start, end = day_bounds(day)
    inside = (frame["timestamp"] >= start) & (frame["timestamp"] < end)
    notes = {"outside_day_dropped": int((~inside).sum())}
    frame = frame[inside]
    before = len(frame)
    frame = frame.drop_duplicates()
    notes["identical_duplicates_dropped"] = before - len(frame)
    frame = frame.sort_values("timestamp", kind="stable").reset_index(drop=True)
    return frame, notes


def plan_days(cfg: HistoryConfig, symbol: str, days: Sequence[date], now: datetime) -> List[Tuple[date, str]]:
    """Decide what to do with each day WITHOUT touching the network."""
    plan = []
    for day in days:
        state = day_state(cfg, symbol, day)
        if state == "orphan":
            plan.append((day, "skipped_orphan"))
        elif state == "stored":
            plan.append((day, "skipped_stored"))
        elif not is_day_settled(cfg, day, now):
            plan.append((day, "not_settled"))
        else:
            plan.append((day, "download"))
    return plan


def _compare_with_saved(cfg, symbol, day, fresh: pd.DataFrame, tolerance: float = 1e-9) -> DayResult:
    saved = read_day_csv(cfg, symbol, day)                       # raises IntegrityError if damaged
    # make both timestamp columns the same type (pandas versions differ in time precision)
    saved["timestamp"] = pd.to_datetime(saved["timestamp"], utc=True).astype("datetime64[ns, UTC]")
    fresh = fresh.assign(timestamp=fresh["timestamp"].astype("datetime64[ns, UTC]"))
    merged = saved.merge(fresh, on="timestamp", how="outer", suffixes=("_saved", "_fresh"), indicator=True)
    only_saved = int((merged["_merge"] == "left_only").sum())
    only_fresh = int((merged["_merge"] == "right_only").sum())
    both = merged[merged["_merge"] == "both"]
    differing = np.zeros(len(both), dtype=bool)
    for name in VALUE_FIELDS:
        differing |= ~np.isclose(both[f"{name}_saved"].astype(float), both[f"{name}_fresh"].astype(float),
                                 rtol=0.0, atol=tolerance)
    changed = int(differing.sum())
    if not (only_saved or only_fresh or changed):
        return DayResult(symbol, day, "verified_same", f"fresh download matches the {len(saved)} saved bars", len(saved))
    return DayResult(symbol, day, "verified_differs",
                     f"{changed} bar(s) have different values, {only_saved} only in saved file, "
                     f"{only_fresh} only in fresh download (saved file left untouched)", len(saved))


def download_range(cfg: HistoryConfig, symbols: Sequence[str], days: Sequence[date],
                   fetch_once: Callable, *, now: datetime,
                   sleep: Callable[[float], None] = time.sleep, log: Callable[[str], None] = print,
                   secrets: Sequence[str] = (), dry_run: bool = False,
                   verify_existing: bool = False) -> List[DayResult]:
    """Run the workflow for every symbol and day. Never raises for ordinary data or network
    problems: each day gets a DayResult explaining what happened."""
    results: List[DayResult] = []
    consecutive_failures = 0
    made_request = False
    expected = cfg.expected_bars_per_day

    for symbol in symbols:
        for day in days:
            state = day_state(cfg, symbol, day)
            if state == "orphan":
                results.append(DayResult(symbol, day, "skipped_orphan",
                                         "only one of the .csv/.meta.json pair exists; not touched (inspect it by hand)"))
                continue
            if state == "stored" and not verify_existing:
                results.append(DayResult(symbol, day, "skipped_stored", "already saved; left exactly as it is"))
                continue
            if not is_day_settled(cfg, day, now):
                results.append(DayResult(symbol, day, "not_settled",
                                         "recent/provisional: day ended less than "
                                         f"{cfg.settle_margin_seconds / 3600:g} h ago (or has not ended); not saved"))
                continue
            if dry_run:
                results.append(DayResult(symbol, day, "would_verify" if state == "stored" else "would_download",
                                         "dry run: nothing contacted"))
                continue
            if consecutive_failures >= cfg.max_consecutive_failed_days:
                results.append(DayResult(symbol, day, "not_attempted",
                                         f"stopped after {consecutive_failures} failed days in a row"))
                continue

            if made_request:
                sleep(cfg.request_pause_seconds)                   # be polite between requests
            made_request = True
            start, end = day_bounds(day)
            log(f"  {symbol} {day}: downloading")
            try:
                raw, attempts = fetch_with_retries(fetch_once, symbol, start, end - timedelta(seconds=1), cfg,
                                                   sleep=sleep, log=log, secrets=secrets)
            except FetchError as error:
                consecutive_failures += 1
                results.append(DayResult(symbol, day, "failed", str(error)))
                continue
            consecutive_failures = 0

            try:
                frame, notes = clean_day_frame(raw, day)
            except ValueError as error:
                results.append(DayResult(symbol, day, "rejected", f"unusable download: {error}"))
                continue
            if frame.empty:
                results.append(DayResult(symbol, day, "no_data", "Alpaca returned no bars for this day"))
                continue

            if state == "stored":                                  # --verify-existing: compare only
                try:
                    results.append(_compare_with_saved(cfg, symbol, day, frame))
                except IntegrityError as error:
                    results.append(DayResult(symbol, day, "verified_differs", f"saved file is damaged: {error}"))
                continue

            rows = len(frame)
            missing = max(expected - rows, 0)
            if rows / expected < cfg.min_day_coverage:
                results.append(DayResult(symbol, day, "rejected",
                                         f"incomplete: {rows} of {expected} bars "
                                         f"({rows / expected:.1%}, minimum {cfg.min_day_coverage:.0%})", rows, missing))
                continue
            gate_input = frame.copy()
            gate_input["symbol"] = symbol
            try:
                validated = require_valid_bars(gate_input, symbol, DEFAULT_CONFIG, now=now,
                                               require_fresh=False, reject_at=Status.FAIL)
            except DataQualityError as error:
                fails = [str(r) for r in error.report.results if r.status >= Status.FAIL][:3]
                results.append(DayResult(symbol, day, "rejected", "data-quality FAIL: " + " | ".join(fails), rows, missing))
                continue
            if validated.provisional_dropped:
                results.append(DayResult(symbol, day, "rejected",
                                         f"{validated.provisional_dropped} bar(s) still provisional", rows, missing))
                continue
            warnings = [str(r) for r in validated.report.results if r.status == Status.WARN]
            try:
                write_day(cfg, symbol, day, frame, now=now, gate_counts=validated.report.counts(),
                          gate_warnings=warnings, notes=notes)
            except AlreadyStoredError as error:
                results.append(DayResult(symbol, day, "skipped_stored", str(error)))
                continue
            except HistoryError as error:
                results.append(DayResult(symbol, day, "rejected", str(error), rows, missing))
                continue
            detail = f"{rows} bars saved, {missing} missing"
            if warnings:
                detail += f"; {len(warnings)} quality warning(s) recorded in the meta file"
            results.append(DayResult(symbol, day, "stored", detail, rows, missing))
    return results
