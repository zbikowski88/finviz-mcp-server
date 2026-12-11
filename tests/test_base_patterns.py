"""Offline tests for classic base pattern detection on synthetic price paths."""

import numpy as np
import pandas as pd

from src.finviz_client.base_patterns import (
    CUP,
    CUP_WITH_HANDLE,
    DOUBLE_BOTTOM,
    FLAT_BASE,
    PatternParams,
    find_setup,
    to_weekly,
)


def _bars(closes, volume=None, spread=0.005):
    closes = np.asarray(closes, dtype=float)
    idx = pd.bdate_range("2025-01-06", periods=len(closes))
    vol = np.full(len(closes), 1_000_000) if volume is None else np.asarray(volume)
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes * (1 + spread),
            "low": closes * (1 - spread),
            "close": closes,
            "volume": vol,
        },
        index=idx,
    )


def _path(*legs):
    """Linear legs: (bars, end_price), starting from the first leg's price."""
    start, *rest = legs
    out = [float(start)]
    for n, end in rest:
        out.extend(np.linspace(out[-1], end, n + 1)[1:])
    return out


def _uptrend():
    return _path(50, (150, 100))  # +100% prior advance, ends at the left high


def test_flat_base_building():
    closes = _uptrend() + _path(100, (10, 92), (15, 95), (10, 98))
    s = find_setup(_bars(closes), PatternParams())
    assert s is not None and s.status == "building"
    assert s.base.pattern == FLAT_BASE
    assert abs(s.base.pivot - 100.5) < 0.01
    assert -5 <= s.pivot_distance_pct <= 0


def test_flat_base_breakout_on_volume():
    closes = _uptrend() + _path(100, (10, 92), (15, 95), (10, 99.5), (1, 102))
    vol = [1_000_000.0] * (len(closes) - 1) + [2_000_000.0]
    s = find_setup(_bars(closes, vol), PatternParams())
    assert s is not None and s.status == "breakout"
    assert s.base.pattern == FLAT_BASE
    assert s.breakout_volume_ratio == 2.0
    assert 0 <= s.pivot_distance_pct <= 5


def test_extended_breakout_is_rejected():
    closes = _uptrend() + _path(100, (10, 92), (15, 95), (10, 99.5), (3, 112))
    assert find_setup(_bars(closes), PatternParams()) is None


def test_cup_with_handle_pivot_is_handle_high():
    closes = _uptrend() + _path(100, (20, 75), (10, 74), (20, 98), (8, 92), (2, 94))
    s = find_setup(_bars(closes), PatternParams())
    assert s is not None and s.base.pattern == CUP_WITH_HANDLE
    assert abs(s.base.pivot - 98 * 1.005) < 0.01
    assert s.status == "building"


def test_cup_without_handle():
    closes = _uptrend() + _path(100, (20, 75), (10, 74), (22, 97))
    s = find_setup(_bars(closes), PatternParams())
    assert s is not None and s.base.pattern == CUP
    assert abs(s.base.pivot - 100.5) < 0.01


def test_double_bottom_pivot_is_middle_peak():
    closes = _uptrend() + _path(100, (12, 76), (10, 90), (12, 75), (6, 86), (2, 87))
    s = find_setup(_bars(closes), PatternParams())
    assert s is not None and s.base.pattern == DOUBLE_BOTTOM
    assert abs(s.base.pivot - 90 * 1.005) < 0.01
    assert s.status == "building"


def test_too_deep_is_not_a_base():
    closes = _uptrend() + _path(100, (20, 55), (25, 97))
    assert find_setup(_bars(closes), PatternParams()) is None


def test_no_prior_uptrend_is_not_a_base():
    closes = _path(100, (150, 100), (10, 92), (15, 95), (10, 98))
    assert find_setup(_bars(closes), PatternParams()) is None


def test_weekly_flat_base_breakout():
    closes = _uptrend() + _path(100, (12, 92), (13, 96), (8, 99), (2, 101.5))
    weekly = to_weekly(_bars(closes))
    s = find_setup(weekly, PatternParams.weekly())
    assert s is not None and s.timeframe == "weekly"
    assert s.base.pattern == FLAT_BASE
    assert s.status in ("breakout", "building")


def test_to_weekly_runs_rate_on_partial_week():
    daily = _bars([10.0] * 13)  # 2 full weeks + 3 days
    weekly = to_weekly(daily)
    assert list(weekly["days"]) == [5, 5, 3]
    assert weekly["volume"].iloc[-1] == 5_000_000.0
