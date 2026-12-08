"""
Tests for the research views (src/research_views). No internet; everything here is SYNTHETIC test data.
"""

import ast
import hashlib
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from history_helpers import NOW, UTC
from src.data.data_quality import DEFAULT_CONFIG, ValidatedBars, require_valid_bars
from src.history.config import HistoryConfig
from src.history.loader import load_bars
from src.history.store import write_day
from src.learning import moving_averages
from src.research_views import bar_views, compare_averages
from src.research_views.bar_views import (IrregularSpacingError, TradeFlagError, _hourly_frame, _trade_only_frame,
                                          all_bars_view, hourly_view, make_all_views, mark_trades, marked_view,
                                          rows_known_at, trade_only_view, view_summary, window_span_minutes)

START = datetime(2026, 11, 22, tzinfo=UTC)


def frame(minutes, traded, start=START, price=lambda m: 100.0 + 0.01 * m):
    """`minutes` 1-minute bars; `traded(m)` says whether minute m had trades. Gate-friendly prices."""
    rows = []
    for m in range(minutes):
        p, has = price(m), bool(traded(m))
        rows.append({"timestamp": start + timedelta(minutes=m), "open": p, "high": p + 0.5, "low": p - 0.5,
                     "close": p + 0.1, "volume": (1.0 + m % 3) if has else 0.0, "trade_count": (2 + m % 4) if has else 0,
                     "vwap": p})
    return pd.DataFrame(rows)


def gated(df, symbol="BTC/USD"):
    return require_valid_bars(df, symbol, DEFAULT_CONFIG, now=NOW, require_fresh=False)


def every_third(m):
    return m % 3 == 0


# ============================================================ the one rule
def test_has_trades_is_trade_count_above_zero():
    df = frame(30, every_third)
    marked = mark_trades(df)
    assert marked["has_trades"].tolist() == [m % 3 == 0 for m in range(30)]
    assert marked["has_trades"].dtype == bool
    assert (marked["has_trades"] == (df["trade_count"] > 0)).all()


def test_mark_trades_returns_a_copy_and_leaves_the_input_alone():
    df = frame(30, every_third)
    before = df.copy(deep=True)
    marked = mark_trades(df)
    marked.loc[0, "close"] = -1.0
    assert "has_trades" not in df.columns
    pd.testing.assert_frame_equal(df, before)


@pytest.mark.parametrize("volume, trades", [(1.0, 0), (0.0, 3)])
def test_disagreement_between_volume_and_trade_count_raises(volume, trades):
    df = frame(10, every_third)
    df.loc[4, ["volume", "trade_count"]] = [volume, trades]
    with pytest.raises(TradeFlagError, match="disagree"):
        mark_trades(df)


@pytest.mark.parametrize("column, value", [("volume", np.nan), ("trade_count", np.nan), ("volume", -1.0), ("trade_count", -2)])
def test_missing_or_negative_values_raise(column, value):
    df = frame(10, every_third).astype({"trade_count": float})
    df.loc[3, column] = value
    with pytest.raises(TradeFlagError):
        mark_trades(df)


def test_missing_column_and_empty_table_raise():
    with pytest.raises(TradeFlagError, match="missing column"):
        mark_trades(frame(10, every_third).drop(columns=["trade_count"]))
    with pytest.raises(TradeFlagError, match="no bars"):
        mark_trades(frame(10, every_third).iloc[0:0])


def test_disagreement_stops_every_public_view():
    df = frame(120, every_third)
    df.loc[6, "volume"] = 0.0                      # trade_count stays above zero
    v = gated(df)                                  # the gate only WARNS about this; research code must stop
    for build in (all_bars_view, marked_view, trade_only_view, hourly_view, make_all_views):
        with pytest.raises(TradeFlagError):
            build(v)


def test_views_require_gated_data():
    with pytest.raises(TypeError, match="ValidatedBars"):
        marked_view(frame(10, every_third))


# ============================================================ the views
def test_view_a_is_the_bars_as_saved():
    v = gated(frame(90, every_third))
    a = all_bars_view(v)
    pd.testing.assert_frame_equal(a.bars, v.bars)
    assert "has_trades" not in a.bars.columns
    assert a.regular_spacing and a.bar_minutes == 1
    a.require_regular_spacing()


def test_view_c_keeps_every_minute_and_adds_only_the_marker():
    v = gated(frame(90, every_third))
    c = marked_view(v)
    assert len(c.bars) == len(v.bars) == 90
    assert list(c.bars.columns) == list(v.bars.columns) + ["has_trades"]
    pd.testing.assert_frame_equal(c.bars.drop(columns="has_trades"), v.bars)
    assert c.kind == bar_views.KIND_MARKED and c.regular_spacing


def test_view_b_keeps_only_trade_rows_and_shows_the_gaps():
    v = gated(frame(90, every_third))
    b = trade_only_view(v)
    assert len(b.bars) == 30 and b.bars["has_trades"].all()
    assert np.isnan(b.bars["minutes_since_previous_row"].iloc[0])
    assert (b.bars["minutes_since_previous_row"].iloc[1:] == 3.0).all()
    assert not b.regular_spacing
    with pytest.raises(IrregularSpacingError, match="NOT N x"):
        b.require_regular_spacing()


def test_view_b_with_no_trades_at_all_is_an_error_not_an_empty_table():
    with pytest.raises(ValueError, match="no bar in this range has any trades"):
        trade_only_view(gated(frame(90, lambda m: False)))


def test_views_are_copies_of_the_gated_bars():
    v = gated(frame(150, every_third))
    snapshot = v.bars.copy(deep=True)
    for view in make_all_views(v).values():
        view.bars.iloc[0, view.bars.columns.get_loc("close")] = -999.0
    pd.testing.assert_frame_equal(v.bars, snapshot)


# ============================================================ time honesty
def test_toy_example_numbers():
    toy = compare_averages.toy_example()
    assert toy["sma3_all"] == pytest.approx(112.0)
    assert toy["sma3_trade_only"] == pytest.approx((100 + 108 + 114) / 3)
    assert toy["span_all_minutes"] == 3.0
    assert toy["span_trade_only_minutes"] == 8.0


def test_twenty_trade_rows_are_not_twenty_minutes():
    df = frame(600, every_third)
    a = all_bars_view(gated(df))
    b = trade_only_view(gated(df))
    assert window_span_minutes(a, 20).dropna().eq(20.0).all()
    # every 3rd minute: 20 rows run from the start of the first to the end of the last = 19*3 + 1 minutes
    assert window_span_minutes(b, 20).dropna().eq(58.0).all()
    assert window_span_minutes(b, 20).iloc[:19].isna().all()


def test_window_span_rejects_bad_window():
    b = all_bars_view(gated(frame(60, every_third)))
    for bad in (0, -1, True, 2.5):
        with pytest.raises(ValueError):
            window_span_minutes(b, bad)


def test_existing_sma_gives_the_expected_numbers_on_each_view():
    df = frame(60, every_third)
    a, b = all_bars_view(gated(df)), trade_only_view(gated(df))
    sma_a = moving_averages.simple_moving_average(a.closes(), 4)
    sma_b = moving_averages.simple_moving_average(b.closes(), 4)
    assert sma_a.iloc[-1] == pytest.approx(a.closes().iloc[-4:].mean())
    assert sma_b.iloc[-1] == pytest.approx(b.closes().iloc[-4:].mean())
    assert sma_a.iloc[-1] != pytest.approx(sma_b.iloc[-1])


def test_rows_known_at_hides_bars_that_have_not_ended():
    v = gated(frame(180, every_third))
    a = all_bars_view(v)
    known = rows_known_at(a, START + timedelta(minutes=10))
    assert len(known) == 10 and known["timestamp"].iloc[-1] == START + timedelta(minutes=9)
    with pytest.raises(ValueError, match="timezone-aware"):
        rows_known_at(a, datetime(2026, 11, 22, 1, 0))


def test_hourly_bar_is_hidden_until_the_hour_has_ended():
    h = hourly_view(gated(frame(180, every_third)))
    assert len(rows_known_at(h, START + timedelta(hours=1, minutes=30))) == 1     # only the 00:00 hour is over
    assert len(rows_known_at(h, START + timedelta(hours=2))) == 2
    assert len(rows_known_at(h, START + timedelta(minutes=59))) == 0


def test_later_bars_cannot_change_what_was_known_earlier():
    base = frame(300, every_third)
    changed = base.copy()
    changed.loc[200:, ["open", "high", "low", "close", "vwap"]] += 50.0           # rewrite the "future"
    t = START + timedelta(minutes=150)
    for build in (all_bars_view, trade_only_view, hourly_view):
        old = build(gated(base)).bars
        new = build(gated(changed)).bars
        pd.testing.assert_frame_equal(rows_known_at(build(gated(base)), t).reset_index(drop=True),
                                      rows_known_at(build(gated(changed)), t).reset_index(drop=True))
        assert len(old) == len(new)
    a1, a2 = all_bars_view(gated(base)), all_bars_view(gated(changed))
    s1 = moving_averages.simple_moving_average(rows_known_at(a1, t).set_index("timestamp")["close"], 20)
    s2 = moving_averages.simple_moving_average(rows_known_at(a2, t).set_index("timestamp")["close"], 20)
    assert s1.iloc[-1] == s2.iloc[-1]


# ============================================================ hourly bars
def hourly_input():
    """Hour 0: trades at minutes 5 and 30. Hour 1: no trades. Hour 2: only 30 minutes (partial)."""
    rows = []
    for m in range(150):
        p = 100.0 + m
        vol, count, vwap = 0.0, 0, p
        if m == 5:
            vol, count, vwap = 2.0, 4, 100.0
        if m == 30:
            vol, count, vwap = 1.0, 3, 103.0
        if m == 130:
            vol, count, vwap = 5.0, 1, 230.0
        rows.append({"timestamp": START + timedelta(minutes=m), "open": p, "high": p + 1, "low": p - 1,
                     "close": p + 0.5, "volume": vol, "trade_count": count, "vwap": vwap})
    return pd.DataFrame(rows)


def test_hourly_bars_are_built_with_the_standard_rules():
    table, dropped = _hourly_frame(hourly_input())
    assert dropped == 1 and len(table) == 2                                         # the 30-minute hour is dropped
    h0, h1 = table.iloc[0], table.iloc[1]
    assert h0["timestamp"] == pd.Timestamp(START)
    assert (h0["open"], h0["close"]) == (100.0, 159.5)                              # first open, last close
    assert (h0["high"], h0["low"]) == (160.0, 99.0)                                 # highest high, lowest low
    assert (h0["volume"], h0["trade_count"], h0["trade_minutes"], h0["minutes_in_bar"]) == (3.0, 7, 2, 60)
    assert h0["vwap"] == pytest.approx((2 * 100.0 + 1 * 103.0) / 3.0)               # weighted by volume
    assert h0["has_trades"]
    assert (h1["volume"], h1["trade_count"], h1["trade_minutes"]) == (0.0, 0, 0)    # a whole hour with no trades
    assert np.isnan(h1["vwap"]) and not h1["has_trades"]
    assert (h1["open"], h1["close"]) == (160.0, 219.5)                              # still has quote-based prices


def test_hourly_view_is_regular_and_labelled_with_what_was_dropped():
    v = gated(hourly_input())
    h = hourly_view(v)
    assert h.regular_spacing and h.bar_minutes == 60 and h.kind == bar_views.KIND_HOURLY
    assert h.notes == {"partial_hours_dropped": 1}
    assert view_summary(h)["partial_hours_dropped"] == 1
    assert view_summary(h)["avg_trade_minutes_per_bar"] == 1.0


def test_hourly_needs_at_least_one_complete_hour():
    with pytest.raises(ValueError, match="no complete hour"):
        _hourly_frame(hourly_input().iloc[:45])


def test_unsorted_or_duplicate_timestamps_are_refused():
    df = hourly_input()
    swapped = pd.concat([df.iloc[1:2], df.iloc[0:1], df.iloc[2:]], ignore_index=True)
    for bad in (swapped, pd.concat([df, df.iloc[:1]], ignore_index=True)):
        with pytest.raises(ValueError, match="strictly increasing"):
            _hourly_frame(bad)
        with pytest.raises(ValueError, match="strictly increasing"):
            _trade_only_frame(bad)


# ============================================================ summaries
def test_view_summary_numbers():
    v = gated(frame(90, every_third))
    s = view_summary(marked_view(v))
    assert (s["rows"], s["rows_with_trades"], s["rows_without_trades"]) == (90, 30, 60)
    assert s["share_without_trades"] == pytest.approx(2 / 3)
    sb = view_summary(trade_only_view(v))
    assert sb["rows"] == 30 and sb["median_gap_minutes"] == 3.0 and sb["max_gap_minutes"] == 3.0
    assert sb["regular_spacing"] is False


# ============================================================ real storage round trip: nothing is changed
def sha_tree(root: Path):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def store(tmp_path):
    cfg = HistoryConfig(root=tmp_path / "history")
    for day in (date(2026, 11, 22), date(2026, 11, 23)):
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        df = frame(1440, lambda m: (m % 7) in (0, 3) or 600 < m < 640, start=start,
                   price=lambda m, d=day.day: 100.0 + 0.002 * m + d)
        write_day(cfg, "ETH/USD", day, df, now=NOW, gate_counts={"FAIL": 0}, gate_warnings=[])
    return cfg


def test_source_files_and_dataframe_are_unchanged_after_building_all_views(store):
    before_files = sha_tree(store.root)
    validated = load_bars("ETH/USD", date(2026, 11, 22), date(2026, 11, 23), store, now=NOW)
    before_frame = validated.bars.copy(deep=True)
    views = make_all_views(validated)
    summaries = [view_summary(v) for v in views.values()]
    compare_averages.build_comparison(views["all_bars"], views["trade_only"], views["hourly"], 20,
                                      datetime(2026, 11, 24, tzinfo=UTC))
    pd.testing.assert_frame_equal(validated.bars, before_frame)
    assert sha_tree(store.root) == before_files
    assert len(summaries) == 4 and len(views["marked_bars"].bars) == 2880


def test_command_line_report_runs_and_writes_nothing(store, capsys):
    before_files = sha_tree(store.root)
    code = compare_averages.main(["--symbol", "ETH/USD", "--start", "2026-11-22", "--end", "2026-11-23",
                                  "--root", str(store.root), "--period", "10"], now=NOW)
    out = capsys.readouterr().out
    assert code == 0
    assert "A  all minutes" in out and "B  trade-only rows" in out and "D  hourly bars" in out
    assert "NOT 10 minutes" in out and "None of this is a trading signal" in out
    assert sha_tree(store.root) == before_files


def test_command_line_stops_cleanly_when_days_are_missing(store, capsys):
    code = compare_averages.main(["--symbol", "ETH/USD", "--start", "2026-11-22", "--end", "2026-11-25",
                                  "--root", str(store.root)], now=NOW)
    assert code == 2 and "Stopped" in capsys.readouterr().err


def test_command_line_toy_needs_no_files(capsys):
    assert compare_averages.main(["--toy"]) == 0
    out = capsys.readouterr().out
    assert "112.000" in out and "107.333" in out and "covers 8 minutes" in out


def test_command_line_requires_dates(capsys):
    with pytest.raises(SystemExit):
        compare_averages.main(["--symbol", "BTC/USD"])


def test_comparison_numbers_match_a_hand_calculation(store):
    validated = load_bars("ETH/USD", date(2026, 11, 22), date(2026, 11, 23), store, now=NOW)
    views = make_all_views(validated)
    as_of = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
    result = compare_averages.build_comparison(views["all_bars"], views["trade_only"], views["hourly"], 20, as_of)
    a_row, b_row, d_row = result["snapshot"]
    closes = views["all_bars"].closes()
    assert a_row["sma"] == pytest.approx(closes.loc[:pd.Timestamp("2026-11-23 11:59", tz="UTC")].iloc[-20:].mean())
    traded = views["trade_only"].closes()
    assert b_row["sma"] == pytest.approx(traded.loc[:pd.Timestamp("2026-11-23 11:59", tz="UTC")].iloc[-20:].mean())
    assert a_row["window_minutes"] == 20.0 and d_row["window_minutes"] == 1200.0 and b_row["window_minutes"] > 20.0
    assert d_row["last_bar"] == pd.Timestamp("2026-11-23 11:00", tz="UTC")           # the 12:00 hour has not ended


def test_not_enough_history_is_reported_not_guessed(store):
    validated = load_bars("ETH/USD", date(2026, 11, 22), date(2026, 11, 22), store, now=NOW)
    views = make_all_views(validated)
    result = compare_averages.build_comparison(views["all_bars"], views["trade_only"], views["hourly"], 50,
                                               datetime(2026, 11, 22, 12, 0, tzinfo=UTC))
    assert result["snapshot"][2]["enough_history"] is False                          # only 12 hourly bars known
    assert result["snapshot"][0]["enough_history"] is True


# ============================================================ boundaries
SOURCE_FILES = [Path("src/research_views/bar_views.py"), Path("src/research_views/compare_averages.py")]


def test_research_views_import_no_network_or_trading_code():
    forbidden = {"alpaca", "requests", "urllib", "urllib3", "http", "socket", "ssl", "subprocess", "sqlite3"}
    for path in SOURCE_FILES:
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for name in names:
                assert name.split(".")[0] not in forbidden, f"{path} imports {name}"
                assert "execution" not in name and "strategy" not in name, f"{path} imports {name}"


def test_research_views_never_write_files_or_name_trading_actions():
    for path in SOURCE_FILES:
        text = path.read_text()
        for token in ("to_csv(", "open(", "write_text(", "write_bytes(", "place_order", "submit_order", "TradingClient"):
            assert token not in text, f"{path} contains {token}"


def test_the_existing_average_functions_are_the_ones_being_used():
    assert compare_averages.simple_moving_average is moving_averages.simple_moving_average
    assert compare_averages.exponential_moving_average is moving_averages.exponential_moving_average


# ============================================================ regression: missing bars are not "regular spacing" (2026-11-25)
def minutes_without(minute_ranges, total=360):
    df = frame(total, every_third)
    drop = set()
    for a, b in minute_ranges:
        drop.update(range(a, b))
    return df[~df.index.isin(drop)].reset_index(drop=True)


def test_a_missing_hour_is_not_reported_as_regular_spacing():
    v = gated(minutes_without([(120, 180)]))                       # the whole 02:00 hour is absent
    h = hourly_view(v)
    assert [t.hour for t in h.bars["timestamp"]] == [0, 1, 3, 4, 5]
    assert h.regular_spacing is False
    assert h.notes["missing_hours"] == 1 and h.notes["partial_hours_dropped"] == 0
    with pytest.raises(IrregularSpacingError, match="uneven gaps"):
        h.require_regular_spacing()
    assert view_summary(h)["missing_hours"] == 1


def test_a_partial_hour_in_the_middle_leaves_a_hole_and_is_reported():
    v = gated(minutes_without([(125, 140)]))                       # 15 minutes of the 02:00 hour are absent
    h = hourly_view(v)
    assert [t.hour for t in h.bars["timestamp"]] == [0, 1, 3, 4, 5]
    assert h.regular_spacing is False
    assert h.notes == {"partial_hours_dropped": 1, "missing_hours": 1}


def test_two_separate_holes_are_counted():
    h = hourly_view(gated(minutes_without([(60, 120), (240, 300)], total=420)))
    assert h.regular_spacing is False and h.notes["missing_hours"] == 2


def test_continuous_hourly_bars_are_still_regular_with_unchanged_notes():
    h = hourly_view(gated(frame(300, every_third)))
    assert h.regular_spacing is True and h.notes == {"partial_hours_dropped": 0}
    h.require_regular_spacing()


def test_missing_minutes_make_the_minute_views_irregular_too():
    v = gated(minutes_without([(100, 103)], total=240))
    for view in (all_bars_view(v), marked_view(v)):
        assert view.regular_spacing is False and view.notes == {"missing_rows": 3}
        with pytest.raises(IrregularSpacingError):
            view.require_regular_spacing()


def test_complete_minute_data_stays_regular():
    v = gated(frame(240, every_third))
    for view in (all_bars_view(v), marked_view(v)):
        assert view.regular_spacing is True and view.notes == {}
