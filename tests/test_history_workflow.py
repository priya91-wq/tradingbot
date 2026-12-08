"""
Tests for the download workflow and the command-line tools. No internet; fake Alpaca; synthetic data.
"""

import hashlib
from dataclasses import replace
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from history_helpers import NOW, UTC, FakeAlpaca, FakeHTTPError, Recorder, synthetic_day
from src.history import download, example_load, show_history
from src.history.config import HistoryConfig
from src.history.downloader import clean_day_frame, download_range, is_day_settled, plan_days
from src.history.loader import load_bars
from src.history.store import day_paths, day_state, read_meta

D17, D18, D19 = date(2026, 11, 17), date(2026, 11, 18), date(2026, 11, 19)


@pytest.fixture
def cfg(tmp_path):
    return HistoryConfig(root=tmp_path / "hist")


def run(cfg, days, fake=None, symbols=("BTC/USD",), now=NOW, **kwargs):
    fake = fake or FakeAlpaca()
    rec = Recorder()
    results = download_range(cfg, list(symbols), list(days), fake, now=now, sleep=rec.sleep, log=rec.log, **kwargs)
    return results, fake, rec


def outcomes(results):
    return [r.outcome for r in results]


def digest(cfg, symbol, day):
    csv_path, meta_path = day_paths(cfg, symbol, day)
    return hashlib.sha256(csv_path.read_bytes() + meta_path.read_bytes()).hexdigest()


# ============================================================ settled vs recent
def test_a_day_is_settled_only_one_hour_after_it_ends():
    cfg = HistoryConfig()
    day = date(2026, 11, 23)                                     # ends 2026-11-24 00:00 UTC
    assert not is_day_settled(cfg, day, datetime(2026, 11, 24, 0, 59, 59, tzinfo=UTC))
    assert is_day_settled(cfg, day, datetime(2026, 11, 24, 1, 0, 0, tzinfo=UTC))
    assert not is_day_settled(cfg, date(2026, 11, 24), NOW)      # today is still running


def test_recent_days_are_reported_but_never_downloaded_or_saved(cfg):
    results, fake, _ = run(cfg, [date(2026, 11, 23), date(2026, 11, 24)],
                           now=datetime(2026, 11, 24, 12, 0, tzinfo=UTC))
    assert outcomes(results) == ["stored", "not_settled"]
    assert len(fake.calls) == 1 and day_state(cfg, "BTC/USD", date(2026, 11, 24)) == "missing"
    assert "recent/provisional" in results[1].detail


def test_the_settle_margin_is_a_setting_not_the_60_second_gate_delay(cfg):
    strict = replace(cfg, settle_margin_seconds=0)
    assert is_day_settled(strict, date(2026, 11, 23), datetime(2026, 11, 24, 0, 0, 1, tzinfo=UTC))


# ============================================================ happy path and overlaps
def test_two_symbols_two_days_are_stored_with_correct_requests(cfg):
    results, fake, rec = run(cfg, [D17, D18], symbols=("BTC/USD", "ETH/USD"))
    assert outcomes(results) == ["stored"] * 4 and all(r.rows == 1440 for r in results)
    symbol, start, end = fake.calls[0]
    assert (symbol, start, end) == ("BTC/USD", datetime(2026, 11, 17, tzinfo=UTC),
                                    datetime(2026, 11, 17, 23, 59, 59, tzinfo=UTC))
    assert rec.sleeps == [1.0, 1.0, 1.0]                          # a polite pause between requests only
    assert read_meta(cfg, "ETH/USD", D18)["symbol"] == "ETH/USD"


def test_overlapping_downloads_create_no_duplicates_and_change_nothing(cfg):
    run(cfg, [D17, D18])
    before = {d: digest(cfg, "BTC/USD", d) for d in (D17, D18)}
    results, fake, _ = run(cfg, [D18, D19])                       # overlaps on the 18th
    assert outcomes(results) == ["skipped_stored", "stored"] and len(fake.calls) == 1
    assert {d: digest(cfg, "BTC/USD", d) for d in (D17, D18)} == before
    loaded = load_bars("BTC/USD", D17, D19, cfg, now=NOW)
    assert len(loaded.bars) == 3 * 1440 and loaded.bars["timestamp"].is_unique


def test_rerunning_the_identical_command_does_nothing_and_asks_alpaca_nothing(cfg):
    run(cfg, [D17, D18])
    results, fake, _ = run(cfg, [D17, D18])
    assert outcomes(results) == ["skipped_stored"] * 2 and fake.calls == []


def test_dry_run_contacts_nobody_and_writes_nothing(cfg):
    results = download_range(cfg, ["BTC/USD"], [D17, D18], None, now=NOW, dry_run=True, log=lambda *_: None)
    assert outcomes(results) == ["would_download"] * 2 and not cfg.root.exists()


def test_plan_days_shows_the_decision_per_day_without_the_network(cfg):
    run(cfg, [D17])
    plan = plan_days(cfg, "BTC/USD", [D17, D18, date(2026, 11, 24)], NOW)
    assert plan == [(D17, "skipped_stored"), (D18, "download"), (date(2026, 11, 24), "not_settled")]


# ============================================================ timestamps, duplicates, gaps
def test_cleaning_drops_bars_outside_the_day_and_identical_duplicates():
    day = synthetic_day(D18, minutes=range(5))
    outside = synthetic_day(D19, minutes=range(1))                # 00:00 of the NEXT day
    messy = pd.concat([day, day.iloc[[2]], outside], ignore_index=True).sample(frac=1, random_state=1)
    clean, notes = clean_day_frame(messy, D18)
    assert len(clean) == 5 and clean["timestamp"].is_monotonic_increasing
    assert notes == {"outside_day_dropped": 1, "identical_duplicates_dropped": 1}


def test_conflicting_duplicates_are_kept_so_the_gate_rejects_the_day(cfg):
    def conflicting(day):
        frame = synthetic_day(day)
        twin = frame.iloc[[100]].copy()
        twin["close"] += 1.0                                       # same minute, different price
        return pd.concat([frame, twin], ignore_index=True)
    results, _, _ = run(cfg, [D18], FakeAlpaca(day_builder=conflicting))
    assert outcomes(results) == ["rejected"] and "Duplicate" in results[0].detail
    assert day_state(cfg, "BTC/USD", D18) == "missing"


def test_naive_timestamps_are_refused_not_guessed():
    naive = synthetic_day(D18, minutes=range(3))
    naive["timestamp"] = naive["timestamp"].dt.tz_localize(None)
    with pytest.raises(ValueError, match="timezone"):
        clean_day_frame(naive, D18)
    with pytest.raises(ValueError, match="missing column"):
        clean_day_frame(naive.drop(columns=["vwap"]), D18)


def test_a_day_with_a_few_missing_minutes_is_saved_and_the_gap_is_recorded(cfg):
    results, _, _ = run(cfg, [D18], FakeAlpaca(day_builder=lambda d: synthetic_day(d, minutes=[m for m in range(1440) if not 600 <= m < 640])))
    assert outcomes(results) == ["stored"] and results[0].missing == 40
    meta = read_meta(cfg, "BTC/USD", D18)
    assert meta["missing_bars"] == 40 and meta["rows"] == 1400
    assert any("Missing bars" in w for w in meta["quality_gate_warnings"])      # the hole is documented, not hidden


def test_a_mostly_empty_day_is_rejected_as_incomplete(cfg):
    results, _, _ = run(cfg, [D18], FakeAlpaca(day_builder=lambda d: synthetic_day(d, minutes=range(1000))))
    assert outcomes(results) == ["rejected"] and "incomplete" in results[0].detail and results[0].missing == 440
    assert day_state(cfg, "BTC/USD", D18) == "missing"


def test_bad_prices_are_rejected_by_the_existing_data_quality_gate(cfg):
    def broken(day):
        frame = synthetic_day(day)
        frame.loc[50, "high"] = frame.loc[50, "low"] - 5
        return frame
    results, _, _ = run(cfg, [D18], FakeAlpaca(day_builder=broken))
    assert outcomes(results) == ["rejected"] and "FAIL" in results[0].detail and day_state(cfg, "BTC/USD", D18) == "missing"


def test_warnings_are_saved_in_the_meta_file_but_do_not_block(cfg):
    results, _, _ = run(cfg, [D18], FakeAlpaca(day_builder=lambda d: synthetic_day(d, jump_at=700)))
    assert outcomes(results) == ["stored"] and "warning" in results[0].detail
    assert any("Big one-bar moves" in w for w in read_meta(cfg, "BTC/USD", D18)["quality_gate_warnings"])


def test_an_empty_download_is_reported_not_saved(cfg):
    from types import SimpleNamespace
    from src.history.fetcher import bars_to_frame
    empty = bars_to_frame(SimpleNamespace(data={}), "BTC/USD")          # what a real empty reply turns into
    results, _, _ = run(cfg, [D18], FakeAlpaca([empty]))
    assert outcomes(results) == ["no_data"] and day_state(cfg, "BTC/USD", D18) == "missing"
    garbage, _, _ = run(cfg, [D18], FakeAlpaca([pd.DataFrame()]))      # no columns at all = unusable, not "no data"
    assert outcomes(garbage) == ["rejected"] and "unusable" in garbage[0].detail


# ============================================================ errors, rate limits, timeouts
def test_rate_limit_then_success_is_retried_and_saved(cfg):
    results, fake, rec = run(cfg, [D18], FakeAlpaca([FakeHTTPError(429, "too many requests")]))
    assert outcomes(results) == ["stored"] and len(fake.calls) == 2 and rec.sleeps == [5.0]
    assert any("temporary problem" in line for line in rec.lines)


def test_a_day_that_keeps_failing_is_marked_failed_and_nothing_bad_is_saved(cfg):
    results, _, _ = run(cfg, [D18], FakeAlpaca([FakeHTTPError(503)] * 5))
    assert outcomes(results) == ["failed"] and "gave up after 5" in results[0].detail
    assert day_state(cfg, "BTC/USD", D18) == "missing"


def test_a_permanent_error_is_not_retried(cfg):
    results, fake, rec = run(cfg, [D18], FakeAlpaca([FakeHTTPError(403)]))
    assert outcomes(results) == ["failed"] and len(fake.calls) == 1 and rec.sleeps == []


def test_the_run_stops_after_several_failed_days_in_a_row(cfg):
    quick = replace(cfg, retry_waits_seconds=(), max_consecutive_failed_days=2)
    days = [date(2026, 11, d) for d in (14, 15, 16, 17)]
    results, fake, _ = run(quick, days, FakeAlpaca([FakeHTTPError(503)] * 10))
    assert outcomes(results) == ["failed", "failed", "not_attempted", "not_attempted"] and len(fake.calls) == 2


def test_one_success_resets_the_failure_streak(cfg):
    quick = replace(cfg, retry_waits_seconds=(), max_consecutive_failed_days=2)
    days = [date(2026, 11, d) for d in (14, 15, 16, 17)]
    script = [FakeHTTPError(503), None, FakeHTTPError(503), None]
    results, _, _ = run(quick, days, FakeAlpaca(script))
    assert outcomes(results) == ["failed", "stored", "failed", "stored"]


def test_secrets_are_hidden_in_failure_messages(cfg):
    quick = replace(cfg, retry_waits_seconds=())
    results, _, _ = run(quick, [D18], FakeAlpaca([ConnectionError("oops key=TOPSECRET")]), secrets=["TOPSECRET"])
    assert "TOPSECRET" not in results[0].detail


# ============================================================ never silently overwrite
def test_orphans_are_reported_and_left_alone(cfg):
    run(cfg, [D18])
    csv_path, meta_path = day_paths(cfg, "BTC/USD", D18)
    meta_path.unlink()
    before = csv_path.read_bytes()
    results, fake, _ = run(cfg, [D18])
    assert outcomes(results) == ["skipped_orphan"] and fake.calls == [] and csv_path.read_bytes() == before


def test_verify_existing_compares_and_never_writes(cfg):
    run(cfg, [D18])
    saved = digest(cfg, "BTC/USD", D18)
    same, _, _ = run(cfg, [D18], verify_existing=True)
    assert outcomes(same) == ["verified_same"]
    changed, _, _ = run(cfg, [D18], FakeAlpaca(day_builder=lambda d: synthetic_day(d, base=250.0)), verify_existing=True)
    assert outcomes(changed) == ["verified_differs"] and "1440 bar(s) have different values" in changed[0].detail
    shorter, _, _ = run(cfg, [D18], FakeAlpaca(day_builder=lambda d: synthetic_day(d, minutes=range(1400))), verify_existing=True)
    assert "40 only in saved file" in shorter[0].detail
    assert digest(cfg, "BTC/USD", D18) == saved                    # nothing was touched


def test_verify_existing_reports_a_damaged_saved_file(cfg):
    run(cfg, [D18])
    csv_path, _ = day_paths(cfg, "BTC/USD", D18)
    csv_path.write_bytes(csv_path.read_bytes() + b"\n")
    results, _, _ = run(cfg, [D18], verify_existing=True)
    assert outcomes(results) == ["verified_differs"] and "damaged" in results[0].detail


# ============================================================ command line
def cli(tmp_path, *args, fake=None, now=NOW):
    lines = []
    fake = fake or FakeAlpaca()
    code = download.main(["--root", str(tmp_path / "hist"), *args], fetch_factory=lambda cfg: (fake, False, []),
                         now=now, sleep=lambda s: None, out=lines.append)
    return code, "\n".join(lines), fake


def test_cli_dry_run_never_builds_a_fetcher(tmp_path):
    lines = []
    code = download.main(["--root", str(tmp_path / "h"), "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-18",
                          "--dry-run"], fetch_factory=lambda cfg: pytest.fail("must not be called"), now=NOW, out=lines.append)
    assert code == 0 and "would_download=2" in "\n".join(lines) and not (tmp_path / "h").exists()


def test_cli_downloads_and_saves_and_reports(tmp_path):
    code, text, fake = cli(tmp_path, "--symbol", "BTC/USD", "ETH/USD", "--start", "2026-11-17", "--end", "2026-11-18")
    assert code == 0 and "stored=4" in text and len(fake.calls) == 4
    assert (tmp_path / "hist/ETH-USD/1Min/2026-11-18.csv").exists()


def test_cli_exit_code_is_1_when_a_day_fails(tmp_path):
    code, text, _ = cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-17",
                        fake=FakeAlpaca([FakeHTTPError(403)]))
    assert code == 1 and "failed=1" in text


@pytest.mark.parametrize("args", [["--start", "2026-11-19", "--end", "2026-11-17"],
                                  ["--start", "2026-01-01", "--end", "2026-12-31"]])
def test_cli_refuses_backwards_or_huge_ranges(tmp_path, args):
    code, text, fake = cli(tmp_path, "--symbol", "BTC/USD", *args)
    assert code == 2 and fake.calls == []


def test_cli_rejects_unsupported_symbols_and_bad_dates(tmp_path):
    with pytest.raises(SystemExit) as caught:
        cli(tmp_path, "--symbol", "DOGE/USD", "--start", "2026-11-17", "--end", "2026-11-17")
    assert caught.value.code == 2
    with pytest.raises(SystemExit):
        cli(tmp_path, "--symbol", "BTC/USD", "--start", "17-11-2026", "--end", "2026-11-17")


def test_cli_min_coverage_can_be_changed_on_purpose_and_is_validated(tmp_path):
    thin = FakeAlpaca(day_builder=lambda d: synthetic_day(d, minutes=range(1000)))          # 69% of a day
    code, text, _ = cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-17", fake=thin)
    assert code == 1 and "rejected=1" in text and "incomplete" in text
    thin = FakeAlpaca(day_builder=lambda d: synthetic_day(d, minutes=range(1000)))
    code, text, _ = cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-17",
                        "--min-coverage", "0.5", fake=thin)
    assert code == 0 and "stored=1" in text and "440 missing" in text
    code, text, _ = cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-18", "--end", "2026-11-18", "--min-coverage", "0")
    assert code == 2 and "Bad setting" in text


def test_cli_max_days_can_be_raised_on_purpose(tmp_path):
    code, text, _ = cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-01", "--end", "2026-11-20",
                        "--max-days", "20", "--dry-run")
    assert code == 0 and "would_download=20" in text


def test_cli_verify_existing_path(tmp_path):
    cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-17")
    code, text, _ = cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-17", "--verify-existing")
    assert code == 0 and "verified_same=1" in text


def test_cli_handles_missing_alpaca_library_and_no_timeout_possible(tmp_path):
    def no_library(cfg):
        raise ImportError("no alpaca")

    def no_timeout(cfg):
        raise RuntimeError("timeout cannot be enforced")
    for factory, text in ((no_library, "not installed"), (no_timeout, "Not starting")):
        lines = []
        code = download.main(["--root", str(tmp_path / "h"), "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-17"],
                             fetch_factory=factory, now=NOW, out=lines.append)
        assert code == 2 and text in "\n".join(lines)


# ============================================================ inspect tools
def test_show_history_lists_loads_and_summarises(tmp_path, capsys):
    cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-18")
    root = str(tmp_path / "hist")
    assert show_history.main(["--symbol", "BTC/USD", "--root", root]) == 0
    assert "2 saved day(s)" in capsys.readouterr().out
    assert show_history.main(["--symbol", "BTC/USD", "--root", root, "--start", "2026-11-17", "--end", "2026-11-18"]) == 0
    text = capsys.readouterr().out
    assert "Loaded 2880 bars" in text and "Quality gate" in text and "stored" in text


def test_show_history_reports_empty_and_damaged_data_politely(tmp_path, capsys):
    root = str(tmp_path / "hist")
    assert show_history.main(["--symbol", "BTC/USD", "--root", root]) == 0
    assert "No saved days" in capsys.readouterr().out
    cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-17")
    csv_path = tmp_path / "hist/BTC-USD/1Min/2026-11-17.csv"
    csv_path.write_bytes(csv_path.read_bytes() + b"x")
    assert show_history.main(["--symbol", "BTC/USD", "--root", root, "--start", "2026-11-17", "--end", "2026-11-17"]) == 1
    assert "Cannot load" in capsys.readouterr().out


def test_example_shows_both_ways_of_loading(tmp_path, capsys):
    root = str(tmp_path / "hist")
    assert example_load.main(["--root", root]) == 0 and "Nothing saved yet" in capsys.readouterr().out
    cli(tmp_path, "--symbol", "BTC/USD", "--start", "2026-11-17", "--end", "2026-11-17")
    assert example_load.main(["--root", root]) == 0
    text = capsys.readouterr().out
    assert "WAY 1" in text and "WAY 2" in text and "1440 rows" in text and "UTC" in text


# ============================================================ project boundaries
def test_history_code_has_no_trading_no_deleting_and_no_overwrite_modes():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "src/history"
    files = list(root.glob("*.py"))
    assert len(files) >= 9
    for path in files:
        text = path.read_text()
        for banned in ("TradingClient", "submit_order", "place_order", "alpaca.trading", "experiments/output",
                       "os.remove", ".unlink(", "rmtree", "os.replace", "os.rename", "shutil"):
            assert banned not in text, f"{path.name} contains {banned}"
        assert 'open(path, "w' not in text and "'w'" not in text and '"w"' not in text and '"wb"' not in text
    assert 'open(path, "xb")' in (root / "store.py").read_text()      # the only way a data file is created
