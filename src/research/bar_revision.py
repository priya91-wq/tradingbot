"""
bar_revision.py -- analysis of the bar-revision experiment. READ-ONLY, no network.

The collector (experiments/run_bar_revision_experiment.py) saves what Alpaca returned
at every poll. This module answers: "after a bar closes, do its values still change,
and for how long?"

Vocabulary used throughout
    bar close      bar_time + 60 s  (a bar stamped 15:46:00 closes at 15:47:00)
    age            observation time minus bar close, in seconds. Negative = bar still forming.
    observation    one poll's copy of one bar (all seven values plus when we got it)
    change         two consecutive observations of the same bar that differ in any value
    kinds of change
        formation   the newer observation is still before the close (normal; bar is being built)
        boundary    older observation was before the close, newer one after it
                    (the bar may simply have finished forming; we cannot tell revision from completion)
        post-close  both observations are after the close: a true revision of a closed bar
    last_change_age  age of the observation that FIRST showed the final values (boundary or
                     post-close changes only). It is an upper bound on when the change happened.

Honest limits
    * Ages use YOUR computer's clock. A wrong clock shifts every age.
    * Polling every N seconds means timing is only known to within about N seconds + latency.
    * A bar that stops changing while we watch is not proven permanently final.

Compatible with Python 3.9+.
"""

from __future__ import annotations

import bisect
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import numpy as np
import pandas as pd

FIELDS = ("open", "high", "low", "close", "volume", "trade_count", "vwap")

OBS_COLUMNS = ["run_id", "poll_id", "symbol", "bar_time_utc", "request_sent_utc",
               "response_received_utc", "latency_ms", "age_s", *FIELDS]
POLL_COLUMNS = ["run_id", "poll_id", "symbol", "scheduled_utc", "request_sent_utc",
                "response_received_utc", "latency_ms", "scheduler_lag_ms", "status",
                "error_type", "error_message", "bars_returned", "newest_bar_utc"]


@dataclass(frozen=True)
class AnalysisConfig:
    """Rules for deciding which bars give trustworthy evidence."""
    bar_interval_seconds: int = 60
    poll_interval_seconds: float = 10.0
    min_follow_seconds: float = 300.0          # a bar must be watched this long after its close
    max_first_postclose_age_seconds: float = 30.0   # ...and first seen this soon after the close
    max_gap_factor: float = 3.0                # observation gaps above factor x poll interval = coverage hole
    slow_latency_ms: float = 3000.0            # slower responses make timing less certain
    float_tolerance: float = 1e-9
    current_default_delay_seconds: float = 60.0  # QualityConfig.finalization_delay_seconds today
    session_block_hours: float = 6.0           # runs starting within this long of each other count as ONE session


# ============================================================ small statistics
def wilson_interval(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    """95% confidence interval for a proportion k/n (Wilson score; behaves well for small n and k=0)."""
    if n <= 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def describe(values: Sequence[float]) -> Dict[str, float]:
    """n, min, median, p90, p95, max of a list. Percentiles from few values are unreliable."""
    arr = np.asarray([v for v in values if v is not None and not math.isnan(v)], dtype=float)
    if arr.size == 0:
        return {"n": 0, "min": float("nan"), "median": float("nan"),
                "p90": float("nan"), "p95": float("nan"), "max": float("nan")}
    return {"n": int(arr.size), "min": float(arr.min()), "median": float(np.median(arr)),
            "p90": float(np.percentile(arr, 90)), "p95": float(np.percentile(arr, 95)),
            "max": float(arr.max())}


# ============================================================ loading
def load_run(run_dir) -> Tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Read observations.csv, polls.csv and run_meta.json from one experiment folder."""
    run_dir = Path(run_dir)
    obs = pd.read_csv(run_dir / "observations.csv", dtype={"run_id": str})
    polls = pd.read_csv(run_dir / "polls.csv", dtype={"run_id": str}, keep_default_na=False)
    for col in ("bar_time_utc", "request_sent_utc", "response_received_utc"):
        obs[col] = pd.to_datetime(obs[col], utc=True)
    for col in ("scheduled_utc", "request_sent_utc", "response_received_utc"):
        polls[col] = pd.to_datetime(polls[col], utc=True)
    meta_path = run_dir / "run_meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    return obs, polls, meta


# ============================================================ per-bar analysis
def _same(a: float, b: float, tol: float) -> bool:
    return math.isclose(a, b, rel_tol=tol, abs_tol=tol)


def analyze_bars(obs: pd.DataFrame, polls: pd.DataFrame, cfg: AnalysisConfig = AnalysisConfig()) -> pd.DataFrame:
    """One row per (run, symbol, bar) describing what we saw happen to that bar."""
    ok = polls[polls["status"] == "ok"]
    ok_ids = {key: sorted(g["poll_id"].tolist()) for key, g in ok.groupby(["run_id", "symbol"])}
    run_start = polls.groupby("run_id")["request_sent_utc"].min().to_dict()
    interval = pd.Timedelta(seconds=cfg.bar_interval_seconds)
    rows: List[dict] = []

    for (run, symbol, bar_time), g in obs.groupby(["run_id", "symbol", "bar_time_utc"], sort=True):
        g = g.sort_values(["response_received_utc", "poll_id"])
        close = bar_time + interval
        ages = (g["response_received_utc"] - close).dt.total_seconds().to_numpy()
        values = g[list(FIELDS)].to_numpy(dtype=float)
        lat = g["latency_ms"].to_numpy(dtype=float)

        n_form = n_boundary = n_post = 0
        last_change_age, last_kind, last_lat = float("nan"), "", float("nan")
        changed_fields: set = set()
        seen = [tuple(values[0])]
        reverted = False
        for i in range(1, len(g)):
            diff = [f for j, f in enumerate(FIELDS) if not _same(values[i - 1][j], values[i][j], cfg.float_tolerance)]
            if not diff:
                continue
            if ages[i] < 0:
                n_form += 1
                kind = "formation"
            else:
                kind = "boundary" if ages[i - 1] < 0 else "post-close"
                n_boundary += kind == "boundary"
                n_post += kind == "post-close"
                last_change_age, last_kind = float(ages[i]), kind
                last_lat = float(max(lat[i - 1], lat[i]))
                changed_fields.update(diff)
                if any(all(_same(a, b, cfg.float_tolerance) for a, b in zip(prev, values[i])) for prev in seen[:-1]):
                    reverted = True       # went back to an earlier value: suspicious, maybe a stale reply
            seen.append(tuple(values[i]))

        post_ages = ages[ages >= 0]
        first_post = float(post_ages.min()) if post_ages.size else float("nan")
        reason = ""
        if not post_ages.size:
            reason = "never observed after close"
        elif first_post > cfg.max_first_postclose_age_seconds:
            reason = f"first observed {first_post:.0f}s after close"
        elif ages.max() < cfg.min_follow_seconds:
            reason = f"watched only {ages.max():.0f}s after close"
        else:
            upto = ages[(ages >= first_post)]
            stop = np.argmax(upto >= cfg.min_follow_seconds)            # first point at/after the follow limit
            window = upto[: stop + 1]
            if window.size > 1 and np.diff(window).max() > cfg.max_gap_factor * cfg.poll_interval_seconds:
                reason = f"observation gap of {np.diff(window).max():.0f}s"

        # polls that succeeded between this bar's first and last appearance but did not contain it
        ids = sorted(g["poll_id"].unique().tolist())
        lst = ok_ids.get((run, symbol), ids)
        span = bisect.bisect_right(lst, ids[-1]) - bisect.bisect_left(lst, ids[0])
        missing_polls = max(0, span - len(ids))

        rows.append({
            "run_id": run, "symbol": symbol, "bar_time_utc": bar_time, "bar_close_utc": close,
            "observations": len(g), "first_obs_age_s": float(ages[0]), "first_postclose_age_s": first_post,
            "last_obs_age_s": float(ages[-1]),
            "could_see_at_close": bool(close >= run_start.get(run, close)),
            "formation_changes": n_form, "boundary_changes": n_boundary, "postclose_changes": n_post,
            "last_change_age_s": last_change_age, "last_change_kind": last_kind,
            "changed_fields": "|".join(f for f in FIELDS if f in changed_fields),
            "latency_suspect": bool(not math.isnan(last_lat) and last_lat > cfg.slow_latency_ms),
            "reverted": reverted, "missing_in_polls": missing_polls,
            "eligible": reason == "", "ineligible_reason": reason,
        })
    return pd.DataFrame(rows)


# ============================================================ independent sessions
def time_block_starts(bars: pd.DataFrame, block_hours: float) -> List[pd.Timestamp]:
    """Group runs into independent time blocks and return each block's start.

    Five runs started back-to-back are ONE block: they share the same market conditions, so
    they are not five independent tests. Each run is reduced to one "typical time" (the middle
    bar time of its eligible bars). A run joins the current block if its typical time is less
    than `block_hours` after the block's first run; otherwise it starts a new block.
    """
    elig = bars[bars["eligible"]]
    if elig.empty:
        return []
    typical = sorted(pd.Timestamp(g.sort_values().iloc[len(g) // 2])
                     for _, g in elig.groupby("run_id")["bar_time_utc"])
    starts: List[pd.Timestamp] = []
    for t in typical:
        if not starts or (t - starts[-1]) >= pd.Timedelta(hours=block_hours):
            starts.append(t)
    return starts


# ============================================================ per-symbol summary
def summarize_symbol(bars: pd.DataFrame, polls: pd.DataFrame, cfg: AnalysisConfig = AnalysisConfig()) -> dict:
    ok = polls[polls["status"] == "ok"]
    err = polls[polls["status"] != "ok"]
    elig = bars[bars["eligible"]]
    changed = elig[(elig["boundary_changes"] + elig["postclose_changes"]) > 0]
    n, k = len(elig), len(changed)
    lo, hi = wilson_interval(k, n)
    post_only = int((elig["postclose_changes"] > 0).sum())
    plo, phi = wilson_interval(post_only, n)
    fields: Dict[str, int] = {}
    for s in changed["changed_fields"]:
        for f in str(s).split("|"):
            if f:
                fields[f] = fields.get(f, 0) + 1
    late = bars[bars["could_see_at_close"]]
    return {
        "polls_total": int(len(polls)), "polls_ok": int(len(ok)), "polls_error": int(len(err)),
        "error_types": err["error_type"].value_counts().to_dict() if len(err) else {},
        "latency_ms": describe(ok["latency_ms"].astype(float).tolist()),
        "slow_responses": int((ok["latency_ms"].astype(float) > cfg.slow_latency_ms).sum()),
        "bars_seen": int(len(bars)), "eligible_bars": int(n),
        "ineligible_reasons": bars.loc[~bars["eligible"], "ineligible_reason"]
                                  .str.replace(r"[\d.]+", "N", regex=True).value_counts().to_dict(),
        "bars_with_change_after_close": int(k), "rate_any": (k / n if n else float("nan")),
        "rate_any_ci95": (lo, hi),
        "bars_with_postclose_revision": post_only, "rate_postclose": (post_only / n if n else float("nan")),
        "rate_postclose_ci95": (plo, phi),
        "last_change_age": describe(changed["last_change_age_s"].tolist()),
        "changes_after_default_delay": int((changed["last_change_age_s"] > cfg.current_default_delay_seconds).sum()),
        "changed_field_counts": fields,
        "first_postclose_age": describe(elig["first_postclose_age_s"].tolist()),
        "late_first_seen": int(((late["first_postclose_age_s"] > cfg.max_first_postclose_age_seconds)
                                & (late["first_obs_age_s"] >= 0)).sum()),
        "latency_suspect_changes": int(changed["latency_suspect"].sum()),
        "reverted_bars": int(elig["reverted"].sum()),
        "bars_missing_in_some_polls": int((bars["missing_in_polls"] > 0).sum()),
        "runs": int(bars["run_id"].nunique()),
        "time_blocks": len(time_block_starts(bars, cfg.session_block_hours)),
        "time_block_starts": [t.isoformat() for t in time_block_starts(bars, cfg.session_block_hours)],
    }


def summarize(bars: pd.DataFrame, polls: pd.DataFrame, cfg: AnalysisConfig = AnalysisConfig()) -> Dict[str, dict]:
    return {sym: summarize_symbol(bars[bars["symbol"] == sym], polls[polls["symbol"] == sym], cfg)
            for sym in sorted(bars["symbol"].unique())}


# ============================================================ recommendation
def recommend(summaries: Dict[str, dict], cfg: AnalysisConfig = AnalysisConfig(),
              safety_factor: float = 2.0, round_to: int = 10) -> dict:
    """Turn the numbers into a CANDIDATE delay and an honest statement of how much to trust it.

    This function only suggests. It never changes any configuration, and it never suggests
    lowering the current default unless the evidence is 'moderate' and spans two or more runs.
    """
    min_eligible = min(s["eligible_bars"] for s in summaries.values())
    level = "insufficient" if min_eligible < 100 else "limited" if min_eligible < 500 else "moderate"
    runs = max(s["runs"] for s in summaries.values())
    blocks = min(s.get("time_blocks", 0) for s in summaries.values())   # thinner symbol; missing key = 0 = cautious
    change_ages = [s["last_change_age"]["max"] for s in summaries.values() if s["last_change_age"]["n"]]
    any_changes = bool(change_ages)
    first_ages = [s["first_postclose_age"]["max"] for s in summaries.values() if s["first_postclose_age"]["n"]]
    p95_lat = max((s["latency_ms"]["p95"] for s in summaries.values() if s["latency_ms"]["n"]), default=0.0) / 1000

    basis = max(change_ages) if any_changes else (max(first_ages) if first_ages else float("nan"))
    resolution = cfg.poll_interval_seconds + p95_lat
    notes: List[str] = []
    if math.isnan(basis):
        return {"evidence_level": level, "action": "no eligible bars; collect data first",
                "candidate_delay_seconds": float("nan"), "notes": ["No eligible bars were observed."],
                "min_eligible_bars": min_eligible, "runs": runs, "time_blocks": blocks}
    evidence_minimum = basis + resolution
    candidate = math.ceil(evidence_minimum * safety_factor / round_to) * round_to
    exceeded = any_changes and max(change_ages) > cfg.current_default_delay_seconds

    if exceeded:
        action = (f"RAISE the default: a change was still appearing {max(change_ages):.0f}s after close, "
                  f"later than the current {cfg.current_default_delay_seconds:.0f}s")
    elif level == "insufficient":
        action = "KEEP the current default and collect more data"
    elif candidate > cfg.current_default_delay_seconds:
        action = f"consider RAISING the default to about {candidate:.0f}s"
    elif level == "moderate" and blocks >= 2 and candidate < cfg.current_default_delay_seconds:
        action = (f"data would SUPPORT lowering to about {candidate:.0f}s, but repeat at other times "
                  "of day before doing so")
    else:
        action = "KEEP the current default"

    notes.append(f"Evidence level '{level}': {min_eligible} eligible bars on the thinner symbol; "
                 f"{runs} run(s) forming {blocks} independent time block(s) "
                 f"(runs within {cfg.session_block_hours:g} h of each other count as one).")
    if level != "insufficient" and blocks < 2:
        notes.append("All runs fall in one time block, so lowering the delay cannot be supported yet: "
                     "collect runs at clearly different times of day.")
    notes.append("Timing resolution is about poll interval + p95 latency = "
                 f"{resolution:.0f}s; the candidate adds a safety factor of {safety_factor:g}.")
    if not any_changes:
        notes.append("No change after the close was seen in eligible bars. That bounds the rate "
                     "(see the confidence interval) but does not prove bars never change later.")
    notes.append("A bar that stopped changing during the observation window is not proven permanently final.")
    return {"evidence_level": level, "action": action, "candidate_delay_seconds": float(candidate),
            "observed_max_settling_age_s": float(basis), "min_eligible_bars": min_eligible, "runs": runs,
            "time_blocks": blocks, "notes": notes}


# ============================================================ report text
def _fmt(x, nd=1) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}"


def format_report(summaries: Dict[str, dict], rec: dict, cfg: AnalysisConfig = AnalysisConfig()) -> str:
    out: List[str] = []
    for sym, s in summaries.items():
        la, lt = s["last_change_age"], s["latency_ms"]
        out += [f"=== {sym} ===",
                f"Polls: {s['polls_ok']} ok, {s['polls_error']} errors {s['error_types'] or ''}  | "
                f"latency ms median {_fmt(lt['median'], 0)}, p95 {_fmt(lt['p95'], 0)}, max {_fmt(lt['max'], 0)}  | "
                f"slow (> {cfg.slow_latency_ms:.0f} ms): {s['slow_responses']}",
                f"Bars seen {s['bars_seen']}; eligible {s['eligible_bars']}; ineligible reasons: {s['ineligible_reasons'] or 'none'}",
                f"Runs: {s['runs']} in {s['time_blocks']} independent time block(s) "
                f"(runs within {cfg.session_block_hours:g} h of each other count as one)",
                f"Eligible bars whose values changed at or after close: {s['bars_with_change_after_close']} "
                f"({_fmt(s['rate_any'] * 100)}%, 95% CI {_fmt(s['rate_any_ci95'][0] * 100)}-{_fmt(s['rate_any_ci95'][1] * 100)}%)",
                f"  of which true post-close revisions: {s['bars_with_postclose_revision']} "
                f"({_fmt(s['rate_postclose'] * 100)}%, 95% CI {_fmt(s['rate_postclose_ci95'][0] * 100)}-{_fmt(s['rate_postclose_ci95'][1] * 100)}%)",
                f"Age when the final values were first seen (n={la['n']}): median {_fmt(la['median'])}s, "
                f"p90 {_fmt(la['p90'])}s, p95 {_fmt(la['p95'])}s, max {_fmt(la['max'])}s",
                f"Changes first seen later than the current {cfg.current_default_delay_seconds:.0f}s default: {s['changes_after_default_delay']}",
                f"Fields that changed: {s['changed_field_counts'] or 'none'}",
                f"Bars first seen late (after {cfg.max_first_postclose_age_seconds:.0f}s): {s['late_first_seen']}  | "
                f"changes with a slow response involved: {s['latency_suspect_changes']}  | "
                f"reverted-to-earlier-value bars: {s['reverted_bars']}  | bars missing from some polls: {s['bars_missing_in_some_polls']}",
                ""]
    out += ["=== Recommendation (a suggestion only; nothing was changed) ===",
            f"Evidence level: {rec['evidence_level']}", f"Action: {rec['action']}"]
    if not math.isnan(rec.get("candidate_delay_seconds", float("nan"))):
        out.append(f"Candidate delay: {rec['candidate_delay_seconds']:.0f}s "
                   f"(largest settling age seen {rec['observed_max_settling_age_s']:.0f}s)")
    out += [f"- {n}" for n in rec["notes"]]
    return "\n".join(out)


# ============================================================ re-check (late revisions)
def compare_recheck(last_seen: pd.DataFrame, refetched: pd.DataFrame, tol: float = 1e-9) -> pd.DataFrame:
    """Compare the LAST values we observed for each bar with a fresh copy fetched much later.

    Both frames need symbol, bar_time_utc and the seven value columns.
    """
    merged = last_seen.merge(refetched, on=["symbol", "bar_time_utc"], how="left",
                             suffixes=("_seen", "_now"), indicator=True)
    rows = []
    for d in merged.to_dict("records"):          # dicts keep the "_merge" column name intact
        if d["_merge"] == "left_only":
            rows.append({"symbol": d["symbol"], "bar_time_utc": d["bar_time_utc"], "status": "missing_now", "changed_fields": ""})
            continue
        diff = [f for f in FIELDS if not _same(float(d[f + "_seen"]), float(d[f + "_now"]), tol)]
        rows.append({"symbol": d["symbol"], "bar_time_utc": d["bar_time_utc"],
                     "status": "changed" if diff else "identical", "changed_fields": "|".join(diff)})
    return pd.DataFrame(rows)


def select_recheck_bars(obs: pd.DataFrame, min_follow_seconds: float = 300.0,
                        bar_interval_seconds: int = 60) -> pd.DataFrame:
    """Last observation of every bar, with how long after its close that last look happened.

    A bar whose last look was before (or shortly after) its close is not a fair test for a
    later recheck: it may simply have been unfinished when we last saw it. Those bars get
    checkable=False. The default of 300 s matches the follow time the live analysis requires.
    """
    last = (obs.sort_values(["response_received_utc", "poll_id"])
               .groupby(["run_id", "symbol", "bar_time_utc"], as_index=False).tail(1).copy())
    close = last["bar_time_utc"] + pd.Timedelta(seconds=bar_interval_seconds)
    last["last_obs_age_s"] = (last["response_received_utc"] - close).dt.total_seconds()
    last["checkable"] = last["last_obs_age_s"] >= min_follow_seconds
    return last[["symbol", "bar_time_utc", "last_obs_age_s", "checkable", *FIELDS]].reset_index(drop=True)


def recheck_bars(obs: pd.DataFrame, refetched: pd.DataFrame, min_follow_seconds: float = 300.0,
                 bar_interval_seconds: int = 60, tol: float = 1e-9) -> pd.DataFrame:
    """Compare last-seen values with a later download, but only for bars that were fairly watched.

    Output status per bar: identical, changed, missing_now, or not_checked (with the reason).
    Nothing is dropped silently: skipped bars stay in the table.
    """
    sel = select_recheck_bars(obs, min_follow_seconds, bar_interval_seconds)
    ready = sel[sel["checkable"]]
    compared = compare_recheck(ready[["symbol", "bar_time_utc", *FIELDS]], refetched, tol)
    compared["note"] = ""
    skipped = sel[~sel["checkable"]][["symbol", "bar_time_utc", "last_obs_age_s"]].copy()
    skipped["status"] = "not_checked"
    skipped["changed_fields"] = ""
    skipped["note"] = skipped["last_obs_age_s"].map(
        lambda a: f"last seen only {a:.0f}s after close (needs {min_follow_seconds:.0f}s)")
    out = pd.concat([compared.merge(sel[["symbol", "bar_time_utc", "last_obs_age_s"]],
                                    on=["symbol", "bar_time_utc"], how="left"), skipped], ignore_index=True)
    return out[["symbol", "bar_time_utc", "status", "changed_fields", "last_obs_age_s", "note"]] \
        .sort_values(["symbol", "bar_time_utc"]).reset_index(drop=True)
