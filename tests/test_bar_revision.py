"""
Offline tests for the bar-revision experiment (collector + analysis).

No internet and no API keys. A FAKE clock and a FAKE Alpaca feed with scripted behaviour
(revisions at known times, slow replies, errors, missing bars) let us check that the
tools measure what they claim to measure. The fake prices are made up for testing and are
not market data.
"""

import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from experiments.run_bar_revision_experiment import ExperimentConfig, redact, run_experiment
from src.research.bar_revision import (AnalysisConfig, analyze_bars, compare_recheck, describe,
                                       format_report, load_run, recommend, summarize,
                                       wilson_interval)

START = datetime(2026, 11, 24, 15, 0, 0, tzinfo=timezone.utc)
SECRET = "SUPERSECRETKEY123"
CFG = AnalysisConfig(min_follow_seconds=120.0, poll_interval_seconds=10.0)


class FakeWorld:
    """A clock we control. sleep() moves time forward instantly, so a 20-minute run takes milliseconds."""

    def __init__(self):
        self.t = 0.0

    def clock(self):
        return START + timedelta(seconds=self.t)

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(seconds, 0.0)


def make_fetcher(world, latency=0.2, revise_after=None, show_forming=False, hide_until_age=None,
                 fail_when=None, drop_when=None, stale_when=None, error_text="boom"):
    """A pretend Alpaca. The 'server state' is sampled at the moment the request is sent."""
    calls = {"n": 0}

    def fetch(symbol, start):
        n = calls["n"]
        calls["n"] += 1
        server_t = world.t
        world.t += latency(n) if callable(latency) else latency
        if fail_when and fail_when(n, server_t):
            raise ConnectionError(error_text)
        server = START + timedelta(seconds=server_t)
        out, k = [], math.ceil((start - START).total_seconds() / 60)
        while True:
            bar_time = START + timedelta(minutes=k)
            close = bar_time + timedelta(seconds=60)
            if (bar_time > server) if show_forming else (close > server):
                break
            k += 1
            age = (server - close).total_seconds()
            if hide_until_age is not None and age < hide_until_age:
                continue
            if drop_when and drop_when(n, bar_time):
                continue
            base = (100.0 if symbol.startswith("BTC") else 10.0) + (bar_time - START).total_seconds() / 60
            stale = bool(stale_when and stale_when(n))
            if age < 0:
                close_px, vwap = base + 0.1, base + 0.05
            elif revise_after is not None and age >= revise_after and not stale:
                close_px, vwap = base + 0.3, base + 0.25
            else:
                close_px, vwap = base + 0.2, base + 0.15
            out.append({"bar_time": bar_time, "open": base, "high": base + 1, "low": base - 1,
                        "close": close_px, "volume": 1.0, "trade_count": 3, "vwap": vwap})
        return out
    return fetch


def simulate(tmp_path, minutes=15, interval=10.0, secrets=(), exp_overrides=None, **feed):
    world = FakeWorld()
    cfg = ExperimentConfig(poll_interval_seconds=interval, duration_minutes=minutes,
                           output_root=str(tmp_path), **(exp_overrides or {}))
    run_dir = run_experiment(cfg, make_fetcher(world, **feed), secrets=secrets, clock=world.clock,
                             sleep=world.sleep, monotonic=world.monotonic, log=lambda *_: None)
    return run_dir


def analyse(run_dir, cfg=CFG):
    obs, polls, meta = load_run(run_dir)
    bars = analyze_bars(obs, polls, cfg)
    return obs, polls, meta, bars, summarize(bars, polls, cfg)


# ============================================================ measuring timing correctly
def test_known_revision_time_is_recovered(tmp_path):
    run = simulate(tmp_path, revise_after=25, show_forming=True)
    _, _, _, bars, summ = analyse(run)
    elig = bars[bars["eligible"]]
    assert len(elig) >= 15                                   # about 9-10 bars per symbol
    post = elig[elig["last_change_kind"] == "post-close"]
    assert len(post) == len(elig)                            # every eligible bar was revised
    assert post["last_change_age_s"].between(30.0, 31.0).all()   # revised at 25s; first seen at the 30s poll
    assert set(post["changed_fields"]) == {"close|vwap"}
    s = summ["BTC/USD"]
    assert s["rate_postclose"] == 1.0 and s["changes_after_default_delay"] == 0


def test_revision_after_the_current_default_triggers_raise(tmp_path):
    run = simulate(tmp_path, revise_after=75, show_forming=True)
    _, _, _, bars, summ = analyse(run)
    assert (bars[bars["eligible"]]["last_change_age_s"] > 60).all()
    assert summ["BTC/USD"]["changes_after_default_delay"] == summ["BTC/USD"]["bars_with_postclose_revision"] > 0
    rec = recommend(summ, CFG)
    assert rec["action"].startswith("RAISE")


def test_boundary_change_is_not_counted_as_post_close_revision(tmp_path):
    """Bar visible while forming, then completed at the close: a 'boundary' change, not a revision."""
    run = simulate(tmp_path, revise_after=None, show_forming=True)
    _, _, _, bars, summ = analyse(run)
    elig = bars[bars["eligible"]]
    assert (elig["postclose_changes"] == 0).all()                        # nothing changed after the close
    watched_forming = elig[elig["first_obs_age_s"] < 0]
    assert len(watched_forming) >= 8 and (watched_forming["boundary_changes"] == 1).all()
    first_seen_after_close = elig[elig["first_obs_age_s"] >= 0]          # e.g. the bar that closed as the run began
    assert (first_seen_after_close["boundary_changes"] == 0).all()
    s = summ["BTC/USD"]
    assert s["rate_postclose"] == 0.0 and s["bars_with_change_after_close"] > 0


def test_stable_feed_shows_no_changes_and_does_not_claim_finality(tmp_path):
    run = simulate(tmp_path, revise_after=None, show_forming=False)
    _, _, _, bars, summ = analyse(run)
    s = summ["BTC/USD"]
    assert s["eligible_bars"] >= 8 and s["bars_with_change_after_close"] == 0
    lo, hi = s["rate_any_ci95"]
    assert lo == 0.0 and hi > 0.2                            # few bars: the honest upper bound is wide
    rec = recommend(summ, CFG)
    assert rec["evidence_level"] == "insufficient" and rec["action"].startswith("KEEP")
    assert any("not proven permanently final" in n for n in rec["notes"])
    assert "not prove" in " ".join(rec["notes"])


# ============================================================ delayed replies are not revisions
def test_slow_responses_do_not_create_false_revisions(tmp_path):
    run = simulate(tmp_path, latency=8.0, revise_after=None, show_forming=False)
    obs, polls, _, bars, summ = analyse(run, replace(CFG, slow_latency_ms=3000.0))
    assert summ["BTC/USD"]["bars_with_change_after_close"] == 0
    assert summ["BTC/USD"]["slow_responses"] > 10 and summ["BTC/USD"]["latency_ms"]["median"] >= 8000
    assert (obs["latency_ms"] >= 8000).all()


def test_change_seen_during_a_slow_response_is_flagged(tmp_path):
    run = simulate(tmp_path, latency=5.0, revise_after=25, show_forming=True)
    _, _, _, bars, summ = analyse(run)
    assert bars[bars["eligible"]]["latency_suspect"].all()
    assert summ["BTC/USD"]["latency_suspect_changes"] > 0


def test_changing_back_to_an_earlier_value_is_flagged(tmp_path):
    """A stale reply (A, then B, then A again) must not be taken as a clean revision."""
    run = simulate(tmp_path, revise_after=25, show_forming=True, stale_when=lambda n: n % 11 == 3)
    _, _, _, bars, summ = analyse(run)
    assert bars["reverted"].any() and summ["BTC/USD"]["reverted_bars"] + summ["ETH/USD"]["reverted_bars"] > 0


# ============================================================ errors and missing observations
def test_api_errors_are_recorded_and_create_coverage_holes(tmp_path):
    run = simulate(tmp_path, minutes=20, revise_after=25, show_forming=True,
                   fail_when=lambda n, t: 300 <= t < 420)
    obs, polls, meta, bars, summ = analyse(run)
    assert (polls["status"] == "error").sum() > 10
    assert set(polls.loc[polls["status"] == "error", "error_type"]) == {"ConnectionError"}
    assert any("observation gap" in r or "watched only" in r for r in bars["ineligible_reason"])
    assert summ["BTC/USD"]["polls_error"] > 0 and summ["BTC/USD"]["eligible_bars"] > 0
    assert meta["stopped_reason"] == "completed"


def test_secret_values_never_reach_the_saved_files(tmp_path):
    run = simulate(tmp_path, minutes=3, secrets=(SECRET,), error_text=f"401 bad key {SECRET}",
                   fail_when=lambda n, t: True, exp_overrides={"max_consecutive_failed_polls": 100})
    for name in ("polls.csv", "observations.csv", "run_meta.json"):
        assert SECRET not in (run / name).read_text()
    assert "[hidden]" in (run / "polls.csv").read_text()
    assert redact(f"x {SECRET} y", [SECRET]) == "x [hidden] y"


def test_run_aborts_after_too_many_failed_polls(tmp_path):
    run = simulate(tmp_path, minutes=30, fail_when=lambda n, t: True, exp_overrides={"max_consecutive_failed_polls": 3})
    _, _, meta = load_run(run)
    assert meta["stopped_reason"].startswith("aborted") and meta["polls_executed"] == 3


def test_ctrl_c_keeps_data_saved_so_far(tmp_path):
    def interrupt(n, t):
        if n >= 4:
            raise KeyboardInterrupt
        return False
    run = simulate(tmp_path, minutes=30, show_forming=True, fail_when=interrupt)
    obs, polls, meta = load_run(run)
    assert meta["stopped_reason"] == "interrupted by user" and len(polls) >= 4 and len(obs) > 0


def test_a_slow_collector_skips_ticks_instead_of_bursting(tmp_path):
    run = simulate(tmp_path, minutes=5, latency=25.0)
    _, _, meta = load_run(run)
    assert meta["skipped_ticks"] > 0 and meta["polls_executed"] < 15


def test_malformed_bars_are_dropped_not_analysed(tmp_path):
    world = FakeWorld()
    good = make_fetcher(world, show_forming=True)

    def fetcher(symbol, start):
        bars = good(symbol, start)
        if bars:
            bars.append({**bars[-1], "bar_time": bars[-1]["bar_time"] + timedelta(minutes=1), "close": float("nan")})
            bars.append({**bars[0], "bar_time": datetime(2026, 11, 24, 15, 0, 0)})      # no timezone
        return bars
    cfg = ExperimentConfig(duration_minutes=2, output_root=str(tmp_path))
    run = run_experiment(cfg, fetcher, clock=world.clock, sleep=world.sleep, monotonic=world.monotonic, log=lambda *_: None)
    obs, polls, _ = load_run(run)
    assert (polls["status"].isin(["partial", "ok"])).all() and (polls["status"] == "partial").any()
    assert obs[list(["open", "high", "low", "close"])].notna().all().all()


# ============================================================ late and missing bars
def test_a_bar_that_appears_late_is_reported_and_excluded(tmp_path):
    run = simulate(tmp_path, hide_until_age=45)
    _, _, _, bars, summ = analyse(run)
    late = bars[bars["could_see_at_close"]]
    assert (~late["eligible"]).all() and late["ineligible_reason"].str.startswith("first observed").all()
    assert summ["BTC/USD"]["late_first_seen"] > 0


def test_a_bar_missing_from_one_poll_is_reported(tmp_path):
    victim = START + timedelta(minutes=5)
    run = simulate(tmp_path, show_forming=True, drop_when=lambda n, bar_time: bar_time == victim and n == 80)   # call 80 = the BTC request of the poll at t=400 s
    _, _, _, bars, _ = analyse(run)
    assert (bars["missing_in_polls"] > 0).any()
    assert bars.loc[bars["bar_time_utc"] == pd.Timestamp(victim), "missing_in_polls"].max() >= 1


# ============================================================ safety of the run itself
def test_existing_run_folder_is_never_reused(tmp_path):
    world = FakeWorld()
    (tmp_path / START.strftime("%Y%m%dT%H%M%SZ")).mkdir()
    cfg = ExperimentConfig(duration_minutes=1, output_root=str(tmp_path))
    with pytest.raises(FileExistsError):
        run_experiment(cfg, make_fetcher(world), clock=world.clock, sleep=world.sleep,
                       monotonic=world.monotonic, log=lambda *_: None)


def test_bad_settings_are_rejected():
    for kwargs in ({"poll_interval_seconds": 0}, {"duration_minutes": -1}, {"lookback_bars": 1}, {"symbols": ()}):
        with pytest.raises(ValueError):
            ExperimentConfig(**kwargs)


def test_experiment_code_contains_no_trading_calls():
    root = Path(__file__).resolve().parent.parent
    forbidden = ["TradingClient", "submit_order", "place_order", "cancel_order", "close_position",
                 "close_all_positions", "OrderRequest", "replace_order"]
    for rel in ("src/research/bar_revision.py", "experiments/run_bar_revision_experiment.py",
                "experiments/analyze_bar_revisions.py", "experiments/recheck_bar_revisions.py"):
        text = (root / rel).read_text()
        assert not [w for w in forbidden if w in text], rel


# ============================================================ statistics and advice
def test_wilson_interval_and_describe():
    lo, hi = wilson_interval(0, 100)
    assert lo == 0.0 and 0.03 < hi < 0.04                    # the "rule of three": about 3/n
    lo, hi = wilson_interval(50, 100)
    assert lo < 0.5 < hi
    assert all(math.isnan(x) for x in wilson_interval(0, 0))
    d = describe([1, 2, 3, 4, 100])
    assert d["n"] == 5 and d["median"] == 3 and d["max"] == 100
    assert describe([])["n"] == 0


def fake_summary(eligible, max_change=None, first_post=12.0, runs=1, p95_latency=500.0, time_blocks=None):
    n_changes = 0 if max_change is None else 3
    return {"eligible_bars": eligible, "runs": runs,
            "time_blocks": runs if time_blocks is None else time_blocks,     # default: every run is its own block
            "last_change_age": {"n": n_changes, "max": max_change if max_change is not None else float("nan")},
            "first_postclose_age": {"n": eligible, "max": first_post},
            "latency_ms": {"n": 10, "p95": p95_latency}}


def test_recommendation_only_supports_lowering_with_strong_evidence():
    thin = recommend({"BTC/USD": fake_summary(60), "ETH/USD": fake_summary(60)})
    assert thin["action"].startswith("KEEP") and "lower" not in thin["action"].lower()
    one_run = recommend({"BTC/USD": fake_summary(800), "ETH/USD": fake_summary(800)})
    assert one_run["action"] == "KEEP the current default"
    strong = recommend({"BTC/USD": fake_summary(800, runs=2), "ETH/USD": fake_summary(800, runs=2)})
    assert "SUPPORT lowering" in strong["action"] and "repeat at other times" in strong["action"]
    late = recommend({"BTC/USD": fake_summary(800, max_change=95, runs=3), "ETH/USD": fake_summary(800, runs=3)})
    assert late["action"].startswith("RAISE") and late["candidate_delay_seconds"] >= 200


def test_recommendation_uses_the_thinner_symbol_for_evidence_level():
    rec = recommend({"BTC/USD": fake_summary(900), "ETH/USD": fake_summary(40)})
    assert rec["evidence_level"] == "insufficient" and rec["min_eligible_bars"] == 40


def test_report_text_is_readable(tmp_path):
    run = simulate(tmp_path, revise_after=25, show_forming=True)
    _, _, _, bars, summ = analyse(run)
    text = format_report(summ, recommend(summ, CFG), CFG)
    assert "=== BTC/USD ===" in text and "=== ETH/USD ===" in text and "Recommendation" in text
    assert "nothing was changed" in text


def test_recheck_finds_late_revisions_and_missing_bars():
    t = pd.Timestamp("2026-11-24T15:00:00Z")
    cols = {"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 1.0, "trade_count": 2.0, "vwap": 1.2}
    seen = pd.DataFrame([{"symbol": "BTC/USD", "bar_time_utc": t + pd.Timedelta(minutes=i), **cols} for i in range(3)])
    now = seen.copy()
    now.loc[1, "close"] = 1.6                                  # one late revision
    now = now.drop(index=2)                                    # one bar gone
    res = compare_recheck(seen, now).set_index("bar_time_utc")["status"].tolist()
    assert res == ["identical", "changed", "missing_now"]
