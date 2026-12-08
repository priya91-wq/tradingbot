"""
store.py -- saving and reading the CSV day files.

Folder layout (one file pair per symbol per UTC day):

    data/history/BTC-USD/1Min/2026-11-19.csv         <- the bars
    data/history/BTC-USD/1Min/2026-11-19.meta.json   <- facts about that file + its fingerprint

Three safety ideas, in plain words
  1. NEVER OVERWRITE. Files are created in "exclusive" mode, which makes the operating
     system refuse if the file already exists. There is no code path that replaces a saved
     day. (To re-save a day you must delete the files yourself, on purpose.)
  2. THE META FILE IS THE "COMMIT MARKER". We write the CSV first and the meta file last.
     A day only counts as stored when BOTH exist. If the program is interrupted half-way,
     we are left with a CSV and no meta file: an "orphan". Orphans are never trusted and
     never overwritten; they are reported so a human can decide.
  3. FINGERPRINT. The meta file holds a SHA-256 hash of the CSV's exact bytes. When we read
     the day back, we recompute the hash. If someone edited the file, or a disk error
     changed it, the hashes differ and we refuse to use it.

Timestamps are saved as explicit UTC text, e.g. 2026-11-19T00:00:00Z ("Z" means UTC).
"""

import hashlib
import io
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Sequence, Tuple

import pandas as pd

from src.history.config import HistoryConfig, symbol_folder
from src.history.fetcher import VALUE_FIELDS, sdk_version

CSV_COLUMNS = ("timestamp", "symbol") + VALUE_FIELDS
SCHEMA_VERSION = 1
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class HistoryError(Exception):
    """Base class for problems with the saved history."""


class AlreadyStoredError(HistoryError):
    """The day is already saved; we refuse to overwrite it."""


class IntegrityError(HistoryError):
    """A saved file does not match its fingerprint, or its pair is missing."""


def day_paths(cfg: HistoryConfig, symbol: str, day: date) -> Tuple[Path, Path]:
    folder = cfg.root / symbol_folder(symbol) / cfg.timeframe_folder
    return folder / f"{day:%Y-%m-%d}.csv", folder / f"{day:%Y-%m-%d}.meta.json"


def day_state(cfg: HistoryConfig, symbol: str, day: date) -> str:
    """'stored' (both files), 'missing' (neither) or 'orphan' (only one of the two)."""
    csv_path, meta_path = day_paths(cfg, symbol, day)
    have = csv_path.exists(), meta_path.exists()
    if all(have):
        return "stored"
    if not any(have):
        return "missing"
    return "orphan"


def frame_to_csv_bytes(frame: pd.DataFrame, symbol: str) -> bytes:
    """Render a table of bars as the exact bytes that will be saved.

    Fixed column order, explicit UTC timestamps, whole-number trade counts, Unix newlines,
    so the same data always produces the same bytes (and therefore the same fingerprint).
    """
    out = pd.DataFrame({"timestamp": pd.to_datetime(frame["timestamp"], utc=True).dt.strftime(TIME_FORMAT),
                        "symbol": symbol})
    for name in VALUE_FIELDS:
        out[name] = frame[name].to_numpy()
    out["trade_count"] = out["trade_count"].astype("int64")
    return out[list(CSV_COLUMNS)].to_csv(index=False, lineterminator="\n").encode("utf-8")


def _create_new_file(path: Path, data: bytes) -> None:
    """Create `path` only if it does not exist yet ("xb" = exclusive binary write)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        raise AlreadyStoredError(f"{path} already exists; refusing to overwrite") from None


def write_day(cfg: HistoryConfig, symbol: str, day: date, frame: pd.DataFrame, *, now: datetime,
              gate_counts: Dict[str, int], gate_warnings: Sequence[str],
              notes: Dict[str, int] = None) -> dict:
    """Save one settled, already-checked day. Returns the metadata that was written.

    Refuses (AlreadyStoredError) if either file already exists. The caller must have run
    the data-quality gate first; this function only stores.
    """
    csv_path, meta_path = day_paths(cfg, symbol, day)
    if csv_path.exists() or meta_path.exists():
        raise AlreadyStoredError(f"{csv_path.name}: day already has files; refusing to overwrite")
    day_start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    stamps = pd.to_datetime(frame["timestamp"], utc=True)
    if stamps.empty or stamps.min() < day_start or stamps.max() >= day_start + timedelta(days=1):
        raise HistoryError("frame contains bars outside the requested UTC day; refusing to store")
    data = frame_to_csv_bytes(frame, symbol)
    rows, expected = len(frame), cfg.expected_bars_per_day
    meta = {
        "schema_version": SCHEMA_VERSION, "symbol": symbol, "day_utc": f"{day:%Y-%m-%d}",
        "timeframe": cfg.timeframe_folder, "feed": "us (Alpaca crypto, US)",
        "rows": rows, "expected_rows": expected, "missing_bars": max(expected - rows, 0),
        "coverage": round(rows / expected, 6),
        "first_bar_utc": stamps.min().strftime(TIME_FORMAT), "last_bar_utc": stamps.max().strftime(TIME_FORMAT),
        "sha256": hashlib.sha256(data).hexdigest(),
        "written_utc": now.astimezone(timezone.utc).strftime(TIME_FORMAT),
        "settle_margin_seconds": cfg.settle_margin_seconds,
        "quality_gate_counts": dict(gate_counts), "quality_gate_warnings": list(gate_warnings),
        "cleaning_notes": dict(notes or {}), "alpaca_py_version": sdk_version(),
    }
    _create_new_file(csv_path, data)                                    # 1) the data
    _create_new_file(meta_path, json.dumps(meta, indent=2, sort_keys=True).encode("utf-8") + b"\n")   # 2) commit marker
    return meta


def read_meta(cfg: HistoryConfig, symbol: str, day: date) -> dict:
    _, meta_path = day_paths(cfg, symbol, day)
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise IntegrityError(f"cannot read {meta_path}: {error}") from None


def read_day_csv(cfg: HistoryConfig, symbol: str, day: date) -> pd.DataFrame:
    """Read one saved day AFTER checking its fingerprint. Timestamps stay as text on purpose
    so the data-quality gate can confirm they are explicitly UTC."""
    state = day_state(cfg, symbol, day)
    if state != "stored":
        raise IntegrityError(f"{symbol} {day}: day is {state}, not stored")
    csv_path, _ = day_paths(cfg, symbol, day)
    meta = read_meta(cfg, symbol, day)
    data = csv_path.read_bytes()
    if hashlib.sha256(data).hexdigest() != meta.get("sha256"):
        raise IntegrityError(f"{csv_path.name}: file does not match its saved fingerprint "
                             "(edited or damaged since it was written); refusing to use it")
    frame = pd.read_csv(io.BytesIO(data))
    if len(frame) != meta.get("rows") or list(frame.columns) != list(CSV_COLUMNS):
        raise IntegrityError(f"{csv_path.name}: rows or columns differ from the metadata")
    if not (frame["symbol"] == symbol).all():
        raise IntegrityError(f"{csv_path.name}: contains rows for another symbol")
    return frame
