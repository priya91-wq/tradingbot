"""
Tests for the three fixes made before the long live experiments:

  1. a request timeout so a silent connection cannot freeze a run
  2. the next-day recheck ignores bars that were not fairly watched
  3. "independent sessions" are counted as time blocks, not as run folders

No internet and no API keys. The local "silent server" only listens on this computer.
The simulated prices are made up for testing and are not market data.
"""

import socket
import threading
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
import requests

from experiments import analyze_bar_revisions
from experiments.run_bar_revision_experiment import ExperimentConfig, make_alpaca_fetcher, run_experiment
from src.research.bar_revision import (AnalysisConfig, FIELDS, analyze_bars, compare_recheck, load_run,
                                       recheck_bars, recommend, select_recheck_bars, summarize,
                                       time_block_starts)
from src.research.http_timeout import TimeoutHTTPAdapter, install_request_timeout
from test_bar_revision import CFG, START, FakeWorld, fake_summary, make_fetcher, simulate


# ============================================================ fix 1: request timeout
@pytest.fixture
def silent_server():
    """A TCP server that accepts connections and then never says anything."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    held = []

    def accept_forever():
        while True:
            try:
                conn, _ = srv.accept()
                held.append(conn)          # keep it open, never reply
            except OSError:
                return
    threading.Thread(target=accept_forever, daemon=True).start()
    yield "http://127.0.0.1:%d/" % srv.getsockname()[1]
    srv.close()
    for c in held:
        c.close()


def session_with_timeout(connect, read):
    session = requests.Session()
    install_request_timeout(type("FakeClient", (), {"_session": session})(), connect, read)
    return session


def test_silent_server_raises_a_timeout_instead_of_hanging(silent_server):
    session = session_with_timeout(1.0, 0.4)
    started = time.monotonic()
    with pytest.raises(requests.exceptions.Timeout):
        session.get(silent_server)                       # no timeout argument given, like alpaca-py does
    assert time.monotonic() - started < 5


def test_default_timeout_is_applied_only_when_the_caller_gave_none(monkeypatch):
    seen = []
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send",
                        lambda self, request, **kw: seen.append(kw.get("timeout")))
    adapter = TimeoutHTTPAdapter(timeout=(5.0, 15.0))
    adapter.send(object())                               # nothing supplied -> our default
    adapter.send(object(), timeout=None)                 # explicit None -> our default
    adapter.send(object(), timeout=99)                   # caller's own value wins
    assert seen == [(5.0, 15.0), (5.0, 15.0), 99]


def test_installing_mounts_the_adapter_for_http_and_https():
    session = requests.Session()
    applied = install_request_timeout(type("C", (), {"_session": session})(), 3.0, 9.0)
    assert applied == (3.0, 9.0)
    assert session.get_adapter("https://data.alpaca.markets/x").timeout == (3.0, 9.0)
    assert session.get_adapter("http://example.test/x").timeout == (3.0, 9.0)


def test_missing_session_stops_loudly_instead_of_running_without_a_timeout():
    with pytest.raises(RuntimeError, match="timeout cannot be enforced"):
        install_request_timeout(object())
    with pytest.raises(ValueError):
        install_request_timeout(type("C", (), {"_session": requests.Session()})(), 0, 5)


def test_the_real_alpaca_client_receives_the_timeout():
    pytest.importorskip("alpaca")
    fetch, _, _ = make_alpaca_fetcher(connect_timeout=2.0, read_timeout=7.0)
    adapter = fetch.client._session.get_adapter("https://data.alpaca.markets/v1beta3/crypto/us/bars")
    assert adapter.timeout == (2.0, 7.0)


def test_timeouts_are_configurable_and_validated():
    cfg = ExperimentConfig(connect_timeout_seconds=3, read_timeout_seconds=20)
    assert (cfg.connect_timeout_seconds, cfg.read_timeout_seconds) == (3, 20)
    with pytest.raises(ValueError):
        ExperimentConfig(read_timeout_seconds=0)


def test_a_hung_connection_becomes_an_error_row_and_the_run_finishes(tmp_path, silent_server):
    """End to end with REAL time: the collector must record the timeouts and keep going."""
    session = session_with_timeout(1.0, 0.3)

    def hanging_fetcher(symbol, start):
        session.get(silent_server)                       # waits for a reply that never comes
        return []
    cfg = ExperimentConfig(poll_interval_seconds=1.0, duration_minutes=0.07, output_root=str(tmp_path))
    started = time.monotonic()
    run = run_experiment(cfg, hanging_fetcher, log=lambda *_: None)
    assert time.monotonic() - started < 15
    _, polls, meta = load_run(run)
    assert meta["stopped_reason"] == "completed"
    assert len(polls) >= 4 and (polls["status"] == "error").all()
    assert set(polls["error_type"]) <= {"ReadTimeout", "ConnectTimeout"}
    assert (polls["latency_ms"].astype(float) >= 250).all()      # each poll really waited for the timeout


# ============================================================ fix 2: recheck only fairly watched bars
def settled_server_state(symbols=("BTC/USD", "ETH/USD")):
    """What a (simulated) server shows days later: every bar in its final state."""
    world = FakeWorld()
    world.t = 100000.0
    fetch = make_fetcher(world, latency=0, revise_after=25, show_forming=True)
    rows = [{"symbol": s, "bar_time_utc": pd.Timestamp(b["bar_time"]), **{f: b[f] for f in FIELDS}}
            for s in symbols for b in fetch(s, START - timedelta(hours=1))]
    return pd.DataFrame(rows)


def finished_run_observations(tmp_path):
    obs, polls, meta = load_run(simulate(tmp_path, minutes=15, revise_after=25, show_forming=True))
    return obs


def test_old_comparison_raised_false_alarms_for_unfinished_bars(tmp_path):
    """Documents the bug: comparing every last-seen value flags bars that were simply unfinished."""
    obs = finished_run_observations(tmp_path)
    last = (obs.sort_values("response_received_utc").groupby(["symbol", "bar_time_utc"], as_index=False)
               .tail(1)[["symbol", "bar_time_utc", *FIELDS]])
    old_style = compare_recheck(last, settled_server_state())
    assert (old_style["status"] == "changed").sum() >= 2


def test_recheck_has_no_false_alarms_and_lists_skipped_bars(tmp_path):
    obs = finished_run_observations(tmp_path)
    result = recheck_bars(obs, settled_server_state())
    assert (result["status"] == "changed").sum() == 0
    skipped = result[result["status"] == "not_checked"]
    assert len(skipped) >= 2 and skipped["note"].str.contains("last seen only").all()
    assert (skipped["last_obs_age_s"] < 300).all()
    assert (result[result["status"] == "identical"]["last_obs_age_s"] >= 300).all()


def test_recheck_never_drops_a_bar_silently(tmp_path):
    obs = finished_run_observations(tmp_path)
    result = recheck_bars(obs, settled_server_state())
    assert len(result) == len(select_recheck_bars(obs))


def test_recheck_still_catches_a_genuine_late_revision(tmp_path):
    obs = finished_run_observations(tmp_path)
    fresh = settled_server_state()
    victim = select_recheck_bars(obs).query("checkable").iloc[3]
    mask = (fresh["symbol"] == victim["symbol"]) & (fresh["bar_time_utc"] == victim["bar_time_utc"])
    fresh.loc[mask, "close"] += 1.0                        # the server changed this bar after we last looked
    result = recheck_bars(obs, fresh)
    changed = result[result["status"] == "changed"]
    assert len(changed) == 1 and changed.iloc[0]["changed_fields"] == "close"


def test_recheck_reports_bars_that_vanished(tmp_path):
    obs = finished_run_observations(tmp_path)
    fresh = settled_server_state()
    victim = select_recheck_bars(obs).query("checkable").iloc[0]
    fresh = fresh[~((fresh["symbol"] == victim["symbol"]) & (fresh["bar_time_utc"] == victim["bar_time_utc"]))]
    assert (recheck_bars(obs, fresh)["status"] == "missing_now").sum() == 1


def test_follow_threshold_is_adjustable(tmp_path):
    obs = finished_run_observations(tmp_path)
    strict = select_recheck_bars(obs, min_follow_seconds=600)["checkable"].sum()
    lenient = select_recheck_bars(obs, min_follow_seconds=60)["checkable"].sum()
    assert lenient > strict > 0


# ============================================================ fix 3: independent time blocks
def eligible_bars(*run_start_times):
    """Minimal 'bars' table: one run per start time, 10 eligible bars each."""
    rows = []
    for i, start in enumerate(run_start_times):
        for k in range(10):
            rows.append({"run_id": f"run{i}", "symbol": "BTC/USD", "eligible": True,
                         "bar_time_utc": pd.Timestamp(start, tz="UTC") + pd.Timedelta(minutes=k)})
    return pd.DataFrame(rows)


def test_five_back_to_back_runs_are_one_time_block():
    starts = ["2026-11-24 15:00", "2026-11-24 15:15", "2026-11-24 15:30", "2026-11-24 15:45", "2026-11-24 16:00"]
    assert len(time_block_starts(eligible_bars(*starts), 6.0)) == 1


def test_runs_at_clearly_different_times_are_separate_blocks():
    starts = ["2026-11-24 14:00", "2026-11-25 02:00", "2026-11-25 14:00"]       # 12 h apart
    assert len(time_block_starts(eligible_bars(*starts), 6.0)) == 3


def test_blocks_are_measured_from_the_first_run_of_the_block():
    starts = ["2026-11-24 00:00", "2026-11-24 05:00", "2026-11-24 10:00", "2026-11-24 15:00"]
    # 05:00 joins the 00:00 block; 10:00 is 10 h after it and starts a new block; 15:00 joins that one
    assert len(time_block_starts(eligible_bars(*starts), 6.0)) == 2


def test_no_eligible_bars_means_no_blocks():
    bars = eligible_bars("2026-11-24 15:00")
    bars["eligible"] = False
    assert time_block_starts(bars, 6.0) == []


def test_the_block_length_is_configurable():
    starts = ["2026-11-24 15:00", "2026-11-24 17:00"]
    assert len(time_block_starts(eligible_bars(*starts), 6.0)) == 1
    assert len(time_block_starts(eligible_bars(*starts), 1.0)) == 2


def test_lowering_the_delay_needs_blocks_not_run_folders():
    five_runs_one_block = {s: fake_summary(800, runs=5, time_blocks=1) for s in ("BTC/USD", "ETH/USD")}
    rec = recommend(five_runs_one_block)
    assert rec["action"] == "KEEP the current default" and rec["time_blocks"] == 1
    assert any("one time block" in n for n in rec["notes"])
    two_blocks = {s: fake_summary(800, runs=5, time_blocks=2) for s in ("BTC/USD", "ETH/USD")}
    assert "SUPPORT lowering" in recommend(two_blocks)["action"]


def test_a_missing_block_count_is_treated_cautiously():
    summaries = {s: {k: v for k, v in fake_summary(800, runs=3).items() if k != "time_blocks"}
                 for s in ("BTC/USD", "ETH/USD")}
    assert "SUPPORT lowering" not in recommend(summaries)["action"]


def test_thinner_symbol_decides_the_block_count():
    summaries = {"BTC/USD": fake_summary(800, runs=3, time_blocks=3), "ETH/USD": fake_summary(800, runs=3, time_blocks=1)}
    assert recommend(summaries)["time_blocks"] == 1


def test_two_simulated_runs_in_the_same_hour_count_as_one_block(tmp_path):
    first = load_run(simulate(tmp_path / "a", revise_after=25, show_forming=True))
    second = load_run(simulate(tmp_path / "b", revise_after=25, show_forming=True))
    obs2, polls2 = second[0].assign(run_id="second"), second[1].assign(run_id="second")
    obs, polls = pd.concat([first[0], obs2], ignore_index=True), pd.concat([first[1], polls2], ignore_index=True)
    summ = summarize(analyze_bars(obs, polls, CFG), polls, CFG)
    assert summ["BTC/USD"]["runs"] == 2 and summ["BTC/USD"]["time_blocks"] == 1


def test_the_report_tells_the_reader_how_runs_were_grouped(tmp_path, capsys):
    run = simulate(tmp_path, revise_after=25, show_forming=True)
    assert analyze_bar_revisions.main([str(run), "--min-follow", "120"]) == 0
    text = capsys.readouterr().out
    assert "independent time block(s)" in text and "count as one" in text
