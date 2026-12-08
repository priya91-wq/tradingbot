"""
Tests for the pieces of src/history: settings, fetching (retries), storing and reloading.

No internet, no keys. All prices are synthetic test data.
"""

import hashlib
import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest
import requests

from history_helpers import NOW, UTC, FakeAlpaca, FakeHTTPError, Recorder, fake_bar_set, synthetic_day
from src.data.data_quality import DEFAULT_CONFIG, DataQualityError, ValidatedBars
from src.history.config import HistoryConfig, symbol_folder
from src.history.fetcher import (FetchError, bars_to_frame, fetch_with_retries, is_retryable,
                                 make_sdk_fetch_once, redact)
from src.history.loader import CoverageError, days_between, inventory, list_stored_days, load_bars
from src.history.store import (CSV_COLUMNS, AlreadyStoredError, HistoryError, IntegrityError, day_paths,
                               day_state, frame_to_csv_bytes, read_day_csv, read_meta, write_day)

DAY = date(2026, 11, 18)


@pytest.fixture
def cfg(tmp_path):
    return HistoryConfig(root=tmp_path / "hist")


def save(cfg, day=DAY, symbol="BTC/USD", frame=None):
    frame = synthetic_day(day) if frame is None else frame
    return write_day(cfg, symbol, day, frame, now=NOW, gate_counts={"FAIL": 0}, gate_warnings=[])


# ============================================================ settings
def test_symbol_folder_names_and_unsupported_symbols():
    assert symbol_folder("BTC/USD") == "BTC-USD" and symbol_folder("ETH/USD") == "ETH-USD"
    with pytest.raises(ValueError):
        symbol_folder("DOGE/USD")


@pytest.mark.parametrize("bad", [dict(bar_seconds=7), dict(min_day_coverage=0), dict(min_day_coverage=1.5),
                                 dict(settle_margin_seconds=-1), dict(read_timeout_seconds=0),
                                 dict(max_days_per_run=0), dict(retry_waits_seconds=(-1.0,))])
def test_bad_settings_are_rejected(bad):
    with pytest.raises(ValueError):
        HistoryConfig(**bad)


def test_a_full_day_is_1440_bars_and_the_gate_delay_is_untouched():
    assert HistoryConfig().expected_bars_per_day == 1440
    assert DEFAULT_CONFIG.finalization_delay_seconds == 60.0


# ============================================================ fetching and retrying
def test_bars_to_frame_gives_utc_timestamps_and_all_seven_fields():
    day = synthetic_day(DAY, minutes=range(3))
    frame = bars_to_frame(fake_bar_set("BTC/USD", day), "BTC/USD")
    assert list(frame.columns) == ["timestamp", "open", "high", "low", "close", "volume", "trade_count", "vwap"]
    assert str(frame["timestamp"].dt.tz) == "UTC" and len(frame) == 3


def test_bars_to_frame_with_no_bars_is_an_empty_table_not_a_crash():
    frame = bars_to_frame(SimpleNamespace(data={}), "BTC/USD")
    assert frame.empty and "timestamp" in frame.columns


def test_temporary_errors_are_retried_with_growing_waits(cfg):
    fake, rec = FakeAlpaca([FakeHTTPError(429), requests.exceptions.ReadTimeout("slow")]), Recorder()
    frame, attempts = fetch_with_retries(fake, "BTC/USD", NOW, NOW, cfg, sleep=rec.sleep, log=rec.log)
    assert attempts == 3 and len(fake.calls) == 3 and rec.sleeps == [5.0, 10.0] and len(frame) == 1440


def test_giving_up_after_the_last_attempt_uses_every_wait(cfg):
    fake, rec = FakeAlpaca([FakeHTTPError(503)] * 5), Recorder()
    with pytest.raises(FetchError) as caught:
        fetch_with_retries(fake, "BTC/USD", NOW, NOW, cfg, sleep=rec.sleep, log=rec.log)
    assert caught.value.attempts == 5 and caught.value.retryable and rec.sleeps == [5.0, 10.0, 20.0, 40.0]


def test_permanent_errors_stop_immediately(cfg):
    fake, rec = FakeAlpaca([FakeHTTPError(403, "forbidden")]), Recorder()
    with pytest.raises(FetchError) as caught:
        fetch_with_retries(fake, "BTC/USD", NOW, NOW, cfg, sleep=rec.sleep, log=rec.log)
    assert caught.value.attempts == 1 and not caught.value.retryable and rec.sleeps == []
    assert len(fake.calls) == 1


def test_which_errors_count_as_temporary():
    assert is_retryable(FakeHTTPError(429)) and is_retryable(FakeHTTPError(500))
    assert not is_retryable(FakeHTTPError(400)) and not is_retryable(FakeHTTPError(404))
    assert is_retryable(requests.exceptions.ConnectTimeout()) and is_retryable(ConnectionError())
    assert is_retryable(TimeoutError()) and not is_retryable(ValueError("bad"))


def test_the_real_alpaca_error_class_is_understood():
    exceptions = pytest.importorskip("alpaca.common.exceptions")
    rate_limited = exceptions.APIError('{"message": "too many requests."}',
                                       SimpleNamespace(response=SimpleNamespace(status_code=429)))
    forbidden = exceptions.APIError('{"message": "forbidden"}',
                                    SimpleNamespace(response=SimpleNamespace(status_code=403)))
    assert is_retryable(rate_limited) and not is_retryable(forbidden)


def test_secrets_never_appear_in_logs_or_errors(cfg):
    fake, rec = FakeAlpaca([ConnectionError("failed for key=SECRET123")] * 5), Recorder()
    with pytest.raises(FetchError) as caught:
        fetch_with_retries(fake, "BTC/USD", NOW, NOW, cfg, sleep=rec.sleep, log=rec.log, secrets=["SECRET123"])
    assert "SECRET123" not in str(caught.value) and not any("SECRET123" in line for line in rec.lines)
    assert redact("abc SECRET123", ["SECRET123", ""]) == "abc [hidden]"


def test_sdk_fetcher_installs_the_timeout_and_asks_for_one_minute_bars(cfg, monkeypatch):
    pytest.importorskip("alpaca")
    monkeypatch.delenv("APCA_API_KEY_ID", raising=False)
    monkeypatch.delenv("APCA_API_SECRET_KEY", raising=False)
    config = replace(cfg, connect_timeout_seconds=2.0, read_timeout_seconds=7.0)
    fetch_once, authenticated, secrets = make_sdk_fetch_once(config)
    assert not authenticated and secrets == []
    adapter = fetch_once.client._session.get_adapter("https://data.alpaca.markets/v1beta3/crypto/us/bars")
    assert adapter.timeout == (2.0, 7.0)

    seen = {}

    def fake_get(request, feed=None):
        # The SDK stores times as naive UTC and sends them labelled "+00:00"; check what would be sent.
        seen.update(symbol=request.symbol_or_symbols, start=request.start, sent_start=request.to_request_fields()["start"],
                    unit=str(request.timeframe), feed=str(feed))
        return fake_bar_set("BTC/USD", synthetic_day(DAY, minutes=range(2)))

    monkeypatch.setattr(fetch_once.client, "get_crypto_bars", fake_get)
    start = datetime(2026, 11, 18, tzinfo=UTC)
    frame = fetch_once("BTC/USD", start, start + timedelta(days=1))
    assert len(frame) == 2 and seen["symbol"] == "BTC/USD"
    assert seen["start"] == start.replace(tzinfo=None) and seen["sent_start"].endswith("+00:00")
    assert "1Min" in seen["unit"] and "US" in seen["feed"].upper()


# ============================================================ storing
def test_saved_day_has_the_right_columns_utc_text_and_whole_trade_counts(cfg):
    save(cfg)
    csv_path, meta_path = day_paths(cfg, "BTC/USD", DAY)
    lines = csv_path.read_text().splitlines()
    assert lines[0] == ",".join(CSV_COLUMNS)
    assert lines[1].startswith("2026-11-18T00:00:00Z,BTC/USD,")
    assert len(lines) == 1441
    last = lines[-1].split(",")
    assert last[0] == "2026-11-18T23:59:00Z" and "." not in last[CSV_COLUMNS.index("trade_count")]
    assert meta_path.exists() and day_state(cfg, "BTC/USD", DAY) == "stored"


def test_metadata_records_the_fingerprint_and_the_facts(cfg):
    meta = save(cfg)
    csv_path, _ = day_paths(cfg, "BTC/USD", DAY)
    assert meta["sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    assert (meta["rows"], meta["expected_rows"], meta["missing_bars"]) == (1440, 1440, 0)
    assert meta["first_bar_utc"] == "2026-11-18T00:00:00Z" and meta["last_bar_utc"] == "2026-11-18T23:59:00Z"
    assert json.loads(day_paths(cfg, "BTC/USD", DAY)[1].read_text()) == meta


def test_saving_the_same_data_twice_gives_identical_bytes():
    frame = synthetic_day(DAY)
    assert frame_to_csv_bytes(frame, "BTC/USD") == frame_to_csv_bytes(frame.copy(), "BTC/USD")


def test_a_saved_day_can_never_be_overwritten(cfg):
    save(cfg)
    csv_path, meta_path = day_paths(cfg, "BTC/USD", DAY)
    before = (csv_path.read_bytes(), meta_path.read_bytes())
    with pytest.raises(AlreadyStoredError):
        save(cfg, frame=synthetic_day(DAY, base=500.0))                  # different prices, same day
    assert (csv_path.read_bytes(), meta_path.read_bytes()) == before


def test_exactly_two_files_are_written_and_no_temporary_leftovers(cfg):
    save(cfg)
    names = sorted(p.name for p in day_paths(cfg, "BTC/USD", DAY)[0].parent.iterdir())
    assert names == ["2026-11-18.csv", "2026-11-18.meta.json"]


def test_bars_from_another_day_are_refused(cfg):
    with pytest.raises(HistoryError):
        save(cfg, frame=synthetic_day(date(2026, 11, 19), minutes=range(5)))


def test_roundtrip_returns_what_was_saved(cfg):
    original = synthetic_day(DAY)
    save(cfg, frame=original)
    loaded = read_day_csv(cfg, "BTC/USD", DAY)
    assert len(loaded) == 1440 and (loaded["symbol"] == "BTC/USD").all()
    assert loaded["close"].tolist() == pytest.approx(original["close"].tolist(), abs=1e-12)


def test_an_edited_file_is_refused_because_its_fingerprint_changed(cfg):
    save(cfg)
    csv_path, _ = day_paths(cfg, "BTC/USD", DAY)
    csv_path.write_bytes(csv_path.read_bytes().replace(b"100.0,", b"101.0,", 1))
    with pytest.raises(IntegrityError, match="fingerprint"):
        read_day_csv(cfg, "BTC/USD", DAY)


def test_half_saved_days_are_orphans_and_are_not_trusted(cfg):
    save(cfg)
    day_paths(cfg, "BTC/USD", DAY)[1].unlink()                           # lose the commit marker
    assert day_state(cfg, "BTC/USD", DAY) == "orphan"
    with pytest.raises(IntegrityError):
        read_day_csv(cfg, "BTC/USD", DAY)
    with pytest.raises(AlreadyStoredError):                              # and cannot be written over either
        save(cfg)


def test_each_symbol_has_its_own_folder(cfg):
    save(cfg, symbol="BTC/USD")
    assert day_state(cfg, "ETH/USD", DAY) == "missing"
    save(cfg, symbol="ETH/USD")
    assert day_paths(cfg, "ETH/USD", DAY)[0].parent.parent.name == "ETH-USD"


# ============================================================ loading
def test_loading_two_days_returns_validated_continuous_bars(cfg):
    for d in (date(2026, 11, 17), DAY):
        save(cfg, day=d)
    loaded = load_bars("BTC/USD", date(2026, 11, 17), DAY, cfg, now=NOW)
    assert isinstance(loaded, ValidatedBars) and len(loaded.bars) == 2880
    stamps = loaded.bars["timestamp"]
    assert str(stamps.dt.tz) == "UTC" and stamps.is_monotonic_increasing and stamps.is_unique
    assert (stamps.diff().dropna() == pd.Timedelta(minutes=1)).all()
    assert loaded.report.counts()["FAIL"] == 0


def test_a_missing_day_stops_the_load_with_a_clear_message(cfg):
    save(cfg, day=date(2026, 11, 17))
    with pytest.raises(CoverageError, match="2026-11-18"):
        load_bars("BTC/USD", date(2026, 11, 17), DAY, cfg, now=NOW)


def test_missing_days_can_be_allowed_but_the_gate_still_warns_about_the_hole(cfg):
    save(cfg, day=date(2026, 11, 17))
    save(cfg, day=date(2026, 11, 19))
    loaded = load_bars("BTC/USD", date(2026, 11, 17), date(2026, 11, 19), cfg, allow_missing_days=True, now=NOW)
    assert len(loaded.bars) == 2880
    assert any(r.check == "Missing bars" and r.status.name == "WARN" for r in loaded.report.results)


def test_loading_nothing_at_all_is_an_error_even_when_missing_days_are_allowed(cfg):
    with pytest.raises(CoverageError):
        load_bars("BTC/USD", DAY, DAY, cfg, allow_missing_days=True, now=NOW)


def test_loading_refuses_damaged_and_half_saved_days(cfg):
    save(cfg)
    day_paths(cfg, "BTC/USD", DAY)[0].write_bytes(b"timestamp\n")
    with pytest.raises(IntegrityError):
        load_bars("BTC/USD", DAY, DAY, cfg, now=NOW)
    save(cfg, day=date(2026, 11, 19))
    day_paths(cfg, "BTC/USD", date(2026, 11, 19))[1].unlink()
    with pytest.raises(CoverageError, match="half-saved"):
        load_bars("BTC/USD", date(2026, 11, 19), date(2026, 11, 19), cfg, now=NOW)


def test_the_gate_still_runs_when_loading(cfg):
    """Saved data that is internally inconsistent must not get through the loader."""
    bad = synthetic_day(DAY)
    bad.loc[10, "high"] = bad.loc[10, "low"] - 1.0                       # high below low
    save(cfg, frame=bad)                                                  # (store itself only stores)
    with pytest.raises(DataQualityError):
        load_bars("BTC/USD", DAY, DAY, cfg, now=NOW)


def test_inventory_and_listing(cfg):
    save(cfg, day=date(2026, 11, 19))
    save(cfg, day=DAY)
    assert list_stored_days(cfg, "BTC/USD") == [DAY, date(2026, 11, 19)]
    assert list_stored_days(cfg, "ETH/USD") == []
    lines = inventory(cfg, "BTC/USD", date(2026, 11, 17), date(2026, 11, 19))
    assert [(l["day"].day, l["state"]) for l in lines] == [(17, "missing"), (18, "stored"), (19, "stored")]
    assert lines[1]["rows"] == 1440 and len(lines[1]["sha256"]) == 12
    assert read_meta(cfg, "BTC/USD", DAY)["symbol"] == "BTC/USD"


def test_days_between_is_inclusive_and_rejects_backwards_ranges():
    assert len(days_between(date(2026, 11, 17), date(2026, 11, 19))) == 3
    with pytest.raises(ValueError):
        days_between(date(2026, 11, 19), date(2026, 11, 17))
