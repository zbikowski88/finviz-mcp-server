"""Classic base pattern detection (flat base, cup, cup with handle, double bottom).

Works on daily or weekly OHLCV bars. Everything is expressed in bars, so the
same code runs on both time frames with different :class:`PatternParams`.

How a base is found at a given end bar ``e``:

1. The *staircase* of highs is every bar whose high is not exceeded by any
   later bar up to ``e``. Walking back from ``e`` these highs only rise.
2. Each staircase bar at least ``min_flat_bars`` before ``e`` is a candidate
   left-side high. The nearest one that forms a valid base wins, so the most
   recent base is the one reported.
3. The candidate base (left high to ``e``) is classified:

   * **flat base**: no deeper than ``max_flat_depth_pct``; pivot = left high.
   * **cup with handle**: cup low in the middle of the base, right side back
     near the left high, then a shallow pullback in the upper half of the base
     lasting ``handle_min_bars``-``handle_max_bars``; pivot = handle high.
   * **double bottom**: two troughs separated by a middle peak, the second
     low near or under the first; pivot = middle peak high.
   * **cup without handle**: cup whose right side has come back near the left
     high but has not pulled back yet; pivot = left high.

A base also needs a prior uptrend of ``min_prior_advance_pct`` into the left
high, and a maximum depth of ``max_depth_pct``.

:func:`find_setup` then checks the latest bars: either price is still in the
base (``building``) or it closed above the pivot within the last
``breakout_window`` bars (``breakout``), with the pivot distance and the
breakout bar's volume against its average.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import numpy as np
import pandas as pd

FLAT_BASE = "flat base"
CUP_WITH_HANDLE = "cup with handle"
CUP = "cup (no handle)"
DOUBLE_BOTTOM = "double bottom"


@dataclass
class PatternParams:
    """Thresholds in bars of the chosen time frame. Percentages are 0-100."""

    timeframe: str = "daily"
    min_flat_bars: int = 25  # 5 weeks
    min_cup_bars: int = 35  # 7 weeks (cups and double bottoms)
    max_lookback_bars: int = 325  # 65 weeks
    max_depth_pct: float = 35.0
    max_flat_depth_pct: float = 15.0
    prior_trend_bars: int = 130  # 26 weeks before the left high
    min_prior_advance_pct: float = 20.0
    handle_min_bars: int = 5
    handle_max_bars: int = 25
    max_handle_depth_pct: float = 12.0
    # The right side of a cup must recover to within this % of the left high.
    cup_recovery_pct: float = 10.0
    # The two lows of a double bottom: second within this % above the first.
    db_max_second_low_above_pct: float = 2.0
    db_max_undercut_pct: float = 8.0
    db_min_gap_bars: int = 10
    breakout_window: int = 5
    avg_volume_bars: int = 50

    @classmethod
    def weekly(cls) -> "PatternParams":
        return cls(
            timeframe="weekly",
            min_flat_bars=5,
            min_cup_bars=7,
            max_lookback_bars=65,
            prior_trend_bars=26,
            handle_min_bars=1,
            handle_max_bars=5,
            max_handle_depth_pct=15.0,
            db_min_gap_bars=2,
            breakout_window=1,
            avg_volume_bars=10,
        )


@dataclass
class Base:
    pattern: str
    start: int  # bar index of the left-side high
    end: int  # last bar of the base
    left_high: float
    pivot: float
    depth_pct: float
    bars: int


@dataclass
class Setup:
    """A base plus where price sits relative to its pivot right now."""

    timeframe: str
    status: str  # "breakout" or "building"
    base: Base
    start_date: str
    close: float
    pivot_distance_pct: float  # negative = below pivot
    breakout_date: Optional[str] = None
    breakout_volume_ratio: Optional[float] = None  # breakout bar vs average
    volume_ratio: Optional[float] = None  # latest bar vs average

    @property
    def weeks(self) -> float:
        bars = self.base.bars
        return round(bars / 5.0, 1) if self.timeframe == "daily" else float(bars)


def to_weekly(daily: pd.DataFrame) -> pd.DataFrame:
    """Resample date-indexed daily OHLCV to weeks ending Friday."""
    agg = {"high": "max", "low": "min", "close": "last"}
    if "open" in daily.columns:
        agg["open"] = "first"
    if "volume" in daily.columns:
        agg["volume"] = "sum"
    weekly = daily.resample("W-FRI").agg(agg).dropna(subset=["close"])
    # Label each week with its last trading day, not the calendar Friday.
    last_day = (
        daily["close"]
        .resample("W-FRI")
        .apply(lambda s: s.index[-1] if len(s) else pd.NaT)
    )
    days = daily["close"].resample("W-FRI").count().loc[weekly.index]
    weekly.index = pd.DatetimeIndex(last_day.loc[weekly.index].values)
    weekly["days"] = days.values
    if "volume" in weekly.columns:
        weekly["volume"] = weekly["volume"].astype(float)
    if "volume" in weekly.columns and len(weekly) and 0 < weekly["days"].iloc[-1] < 5:
        # Run-rate the unfinished current week so its volume compares fairly.
        weekly.iloc[-1, weekly.columns.get_loc("volume")] *= 5 / weekly["days"].iloc[-1]
    return weekly


def _staircase(high: np.ndarray, lo: int, e: int) -> List[int]:
    """Bars in [lo, e] whose high no later bar up to e exceeds, nearest first."""
    out: List[int] = []
    running = -np.inf
    for j in range(e, lo - 1, -1):
        if high[j] > running:
            out.append(j)
            running = high[j]
    return out


def _classify(
    high: np.ndarray, low: np.ndarray, start: int, e: int, p: PatternParams
) -> Optional[Base]:
    left_high = float(high[start])
    # The left-high bar's own low is excluded: on a weekly chart it often
    # holds the first leg down and would make any base look deeper.
    seg_low = low[start + 1 : e + 1]
    a = start + 1 + int(np.argmin(seg_low))
    base_low = float(low[a])
    depth = (left_high - base_low) / left_high * 100.0
    bars = e - start + 1
    if depth > p.max_depth_pct or left_high <= 0:
        return None

    prior_lo = max(0, start - p.prior_trend_bars)
    if start - prior_lo < p.prior_trend_bars // 3:
        return None
    prior_low = float(low[prior_lo : start + 1].min())
    if prior_low <= 0 or (left_high / prior_low - 1) * 100 < p.min_prior_advance_pct:
        return None

    def make(pattern: str, pivot: float) -> Base:
        return Base(pattern, start, e, left_high, float(pivot), round(depth, 1), bars)

    if depth <= p.max_flat_depth_pct:
        return make(FLAT_BASE, left_high)
    if bars < p.min_cup_bars:
        return None

    # Cup shapes: the low sits in the middle of the base, not at either edge.
    pos = (a - start) / max(1, bars - 1)
    right = high[a + 1 : e + 1]
    if 0.2 <= pos <= 0.85 and len(right):
        r = a + 1 + int(np.argmax(right))
        recovered = high[r] >= left_high * (1 - p.cup_recovery_pct / 100)
        if recovered:
            handle_bars = e - r
            if p.handle_min_bars <= handle_bars <= p.handle_max_bars:
                h_low = float(low[r + 1 : e + 1].min())
                h_depth = (high[r] - h_low) / high[r] * 100
                upper_half = h_low >= base_low + (left_high - base_low) / 2
                if 0 < h_depth <= p.max_handle_depth_pct and upper_half:
                    return make(CUP_WITH_HANDLE, high[r])
            if handle_bars < p.handle_min_bars:
                return make(CUP, left_high)

    db = _double_bottom(high, low, start, e, a, depth, p)
    if db is not None:
        return make(DOUBLE_BOTTOM, db)
    return None


def _double_bottom(
    high: np.ndarray,
    low: np.ndarray,
    start: int,
    e: int,
    a: int,
    depth: float,
    p: PatternParams,
) -> Optional[float]:
    """Pivot (middle peak high) of a W inside [start, e], or None."""
    gap = p.db_min_gap_bars
    pairs = []
    if a - gap > start + 1:
        first = start + 1 + int(np.argmin(low[start + 1 : a - gap + 1]))
        pairs.append((first, a))
    if a + gap < e:
        second = a + gap + int(np.argmin(low[a + gap : e + 1]))
        pairs.append((a, second))
    left_high = high[start]
    for x, y in pairs:
        if y - x < gap:
            continue
        mid = x + 1 + int(np.argmax(high[x + 1 : y]))
        lo1, lo2 = low[x], low[y]
        above = (lo2 / lo1 - 1) * 100
        if above > p.db_max_second_low_above_pct or -above > p.db_max_undercut_pct:
            continue
        rally = (high[mid] - max(lo1, lo2)) / (left_high - min(lo1, lo2))
        if rally < 0.4 or high[mid] >= left_high:
            continue
        # Price has to be climbing the right leg, above the second low.
        if e - y < 2 and y != e:
            continue
        return float(high[mid])
    return None


def detect_base(bars: pd.DataFrame, e: int, p: PatternParams) -> Optional[Base]:
    """Most recent valid base ending at bar ``e`` (0-based position)."""
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    lo = max(0, e - p.max_lookback_bars)
    # The left high must be a local peak, not a bar on the way down from one.
    peak_w = max(2, p.min_flat_bars // 5)
    for start in _staircase(high, lo, e):
        if e - start + 1 < p.min_flat_bars:
            continue
        if high[start] < high[max(0, start - peak_w) : start + 1].max():
            continue
        base = _classify(high, low, start, e, p)
        if base is not None:
            return base
    return None


def find_setup(
    bars: pd.DataFrame,
    p: PatternParams,
    max_below_pivot_pct: float = 5.0,
    max_above_pivot_pct: float = 5.0,
) -> Optional[Setup]:
    """Breakout in the buy zone, or a base within reach of its pivot, or None.

    ``breakout``: the bar after the base closed above the pivot, within the
    last ``breakout_window`` bars, and the latest close is 0 to
    ``max_above_pivot_pct`` % above the pivot.
    ``building``: still inside the base, within ``max_below_pivot_pct`` % of
    the pivot.
    """
    if len(bars) < p.min_flat_bars + p.prior_trend_bars // 3 + 2:
        return None
    close = bars["close"].to_numpy(dtype=float)
    vol = bars["volume"].to_numpy(dtype=float) if "volume" in bars else None
    t = len(bars) - 1
    dates = bars.index

    def avg_vol(i: int) -> Optional[float]:
        if vol is None or i < p.avg_volume_bars:
            return None
        avg = vol[i - p.avg_volume_bars : i].mean()
        return round(float(vol[i] / avg), 2) if avg > 0 else None

    for k in range(0, p.breakout_window + 1):
        e = t - k
        base = detect_base(bars, e, p)
        if base is None:
            continue
        dist = (close[t] / base.pivot - 1) * 100
        common = dict(
            timeframe=p.timeframe,
            base=base,
            start_date=dates[base.start].strftime("%Y-%m-%d"),
            close=round(float(close[t]), 2),
            pivot_distance_pct=round(float(dist), 2),
            volume_ratio=avg_vol(t),
        )
        if k == 0:
            if -max_below_pivot_pct <= dist <= 0:
                return Setup(status="building", **common)
            return None
        b = e + 1
        if close[b] > base.pivot and 0 <= dist <= max_above_pivot_pct:
            return Setup(
                status="breakout",
                breakout_date=dates[b].strftime("%Y-%m-%d"),
                breakout_volume_ratio=avg_vol(b),
                **common,
            )
    return None
