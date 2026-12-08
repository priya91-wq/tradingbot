"""
analyze_bar_revisions.py -- summarise one or more saved experiment runs. Read-only, no network.

Run from the PROJECT ROOT:
    python -m experiments.analyze_bar_revisions experiments/output/20261124T150000Z
    python -m experiments.analyze_bar_revisions experiments/output/RUN_A experiments/output/RUN_B

Results are printed and also saved NEXT TO the raw data as new files:
    bar_summary.csv        one row per bar (what happened to it)
    analysis_report.txt    the text you see on screen
The raw observations.csv / polls.csv are only ever read. Existing analysis files are not
overwritten unless you pass --overwrite-analysis.

Nothing here changes data_quality.py or any default. The recommendation is advice only.
"""

import argparse
import sys
from pathlib import Path

import pandas as pd

from src.research.bar_revision import (AnalysisConfig, analyze_bars, format_report, load_run,
                                       recommend, summarize)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Analyse saved bar-revision experiment runs.")
    p.add_argument("run_dirs", nargs="+", help="one or more experiments/output/<run_id> folders")
    p.add_argument("--min-follow", type=float, default=300.0,
                   help="seconds a bar must be watched after its close to count as evidence (default 300)")
    p.add_argument("--overwrite-analysis", action="store_true")
    args = p.parse_args(argv)

    obs_all, polls_all, intervals, lookbacks = [], [], [], []
    for d in args.run_dirs:
        if not (Path(d) / "observations.csv").exists():
            print(f"No observations.csv in {d}")
            return 2
        obs, polls, meta = load_run(d)
        obs_all.append(obs)
        polls_all.append(polls)
        cfgm = meta.get("config", {})
        intervals.append(cfgm.get("poll_interval_seconds", 10.0))
        lookbacks.append(cfgm.get("lookback_bars", 12))
    obs, polls = pd.concat(obs_all, ignore_index=True), pd.concat(polls_all, ignore_index=True)

    cfg = AnalysisConfig(poll_interval_seconds=max(intervals), min_follow_seconds=args.min_follow)
    if min(lookbacks) * cfg.bar_interval_seconds < cfg.min_follow_seconds + cfg.bar_interval_seconds:
        print(f"WARNING: lookback of {min(lookbacks)} bars cannot follow a bar for {cfg.min_follow_seconds:.0f}s; "
              "few bars will qualify. Lower --min-follow or rerun with a larger --lookback-bars.\n")

    bars = analyze_bars(obs, polls, cfg)
    if bars.empty:
        print("No bars were recorded. Check polls.csv for errors.")
        return 1
    summaries = summarize(bars, polls, cfg)
    report = format_report(summaries, recommend(summaries, cfg), cfg)
    print(report)

    out_dir = Path(args.run_dirs[0])
    for name, writer in (("bar_summary.csv", lambda f: bars.to_csv(f, index=False)),
                         ("analysis_report.txt", lambda f: Path(f).write_text(report + "\n"))):
        target = out_dir / name
        if target.exists() and not args.overwrite_analysis:
            print(f"\n{target} already exists; not overwritten (use --overwrite-analysis).")
        else:
            writer(target)
            print(f"\nSaved {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
