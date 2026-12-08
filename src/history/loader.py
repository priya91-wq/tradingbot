"""
loader.py -- read saved history back, safely, for research.

load_bars() is the ONLY door research code should use. Before returning anything it:
  1. checks every requested day exists (no silent holes in the date range)
  2. re-computes each file's fingerprint and refuses edited or damaged files
  3. joins the days, then runs the data-quality gate on the whole range
It returns ValidatedBars: the same type strategy code is required to accept.
"""

from datetime import date, datetime, timedelta, timezone
from typing import List, Optional

import pandas as pd

from src.data.data_quality import DEFAULT_CONFIG, ValidatedBars, require_valid_bars
from src.history.config import DEFAULT_HISTORY_CONFIG, HistoryConfig
from src.history.store import HistoryError, day_state, read_day_csv, read_meta


class CoverageError(HistoryError):
    """Some days in the requested range are not saved."""


def days_between(start_day: date, end_day: date) -> List[date]:
    """Every UTC day from start_day to end_day, both included."""
    if end_day < start_day:
        raise ValueError("end day is before start day")
    return [start_day + timedelta(days=i) for i in range((end_day - start_day).days + 1)]


def inventory(cfg: HistoryConfig, symbol: str, start_day: date, end_day: date) -> List[dict]:
    """One line per day in the range: is it stored, and what do its metadata say?"""
    lines = []
    for day in days_between(start_day, end_day):
        state = day_state(cfg, symbol, day)
        line = {"day": day, "state": state, "rows": None, "missing_bars": None, "sha256": None}
        if state == "stored":
            try:
                meta = read_meta(cfg, symbol, day)
                line.update(rows=meta["rows"], missing_bars=meta["missing_bars"], sha256=meta["sha256"][:12])
            except (HistoryError, KeyError):
                line["state"] = "unreadable"
        lines.append(line)
    return lines


def load_bars(symbol: str, start_day: date, end_day: date, cfg: HistoryConfig = DEFAULT_HISTORY_CONFIG, *,
              allow_missing_days: bool = False, now: Optional[datetime] = None) -> ValidatedBars:
    """Load saved 1-minute bars for [start_day, end_day] (UTC days, both included).

    Raises CoverageError if a day is missing (unless allow_missing_days=True, in which case
    the gate's "Missing bars" check will WARN about the hole), IntegrityError for a damaged
    file, and DataQualityError if the joined data fails the gate.
    """
    days = days_between(start_day, end_day)
    states = {day: day_state(cfg, symbol, day) for day in days}
    orphans = [d for d, s in states.items() if s == "orphan"]
    if orphans:
        raise CoverageError(f"{symbol}: half-saved day(s) {', '.join(map(str, orphans))}; inspect by hand")
    absent = [d for d, s in states.items() if s == "missing"]
    if absent and not (allow_missing_days and len(absent) < len(days)):
        raise CoverageError(f"{symbol}: day(s) not saved: {', '.join(map(str, absent))}. "
                            "Download them first with python -m src.history.download")
    frames = [read_day_csv(cfg, symbol, d) for d in days if states[d] == "stored"]
    joined = pd.concat(frames, ignore_index=True)
    judged_as_of = now or datetime.now(timezone.utc)
    return require_valid_bars(joined, symbol, DEFAULT_CONFIG, now=judged_as_of, require_fresh=False)


def list_stored_days(cfg: HistoryConfig, symbol: str) -> List[date]:
    """Every day that has a .meta.json file for this symbol, oldest first (by file name)."""
    from src.history.config import symbol_folder
    folder = cfg.root / symbol_folder(symbol) / cfg.timeframe_folder
    days = []
    for path in sorted(folder.glob("*.meta.json")) if folder.exists() else []:
        try:
            days.append(datetime.strptime(path.name[:10], "%Y-%m-%d").date())
        except ValueError:
            continue
    return days
