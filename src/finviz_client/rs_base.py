"""RS line 52-week high + base pattern scanner.

Finviz has no Relative Strength *line* filter (the IBD-style ratio of a
stock's price to the S&P 500; not RSI), so the scan works in two steps:

1. A Finviz screener export builds a candidate universe (near the 52-week
   high, above rising moving averages, liquid).
2. For each candidate, daily price history from ``quote_export.ashx`` is
   compared with a benchmark (SPY by default) to compute the RS line and to
   detect a base: a consolidation below a pivot high with limited depth,
   contracting price ranges and, optionally, drying-up volume.

The analysis functions are pure (DataFrames in, dataclasses out) so they can
be tested without network access.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

import pandas as pd

logger = logging.getLogger(__name__)

TRADING_DAYS_PER_YEAR = 252

# Liquid stocks 0-10% below their 52-week high, in a Stage 2 uptrend.
DEFAULT_UNIVERSE_FILTERS = (
    "cap_smallover,ind_stocksonly,sh_avgvol_o300,sh_price_o10,"
    "ta_highlow52w_b0to10h,ta_sma50_pa,ta_sma200_pa,ta_sma50_sa200"
)
DEFAULT_UNIVERSE_ORDER = "-perf26w"


@dataclass
class RSBaseParams:
    """Thresholds for the RS line / base scan. Percentages are 0-100."""

    rs_lookback_days: int = TRADING_DAYS_PER_YEAR
    # The RS line's 52-week high must have been set within this many sessions.
    rs_high_within_days: int = 5
    min_base_days: int = 25  # ~5 weeks, the shortest classic base
    max_base_days: int = 65  # ~13 weeks
    # A bar whose high is within this % of the pivot can start the base.
    left_side_tolerance_pct: float = 3.0
    max_base_depth_pct: float = 25.0
    # Close must be no more than this % below the pivot...
    max_pivot_distance_pct: float = 5.0
    # ...and no more than this % above it (a fresh breakout, not extended).
    max_extension_pct: float = 3.0
    tight_days: int = 10
    max_tight_range_pct: float = 10.0
    max_volume_ratio: float = 0.9  # 10-day vs 50-day average volume
    require_contraction: bool = True
    require_volume_dry_up: bool = False
    require_trend: bool = True


@dataclass
class RSBaseResult:
    ticker: str
    passed: bool
    failed_rules: List[str] = field(default_factory=list)
    failed_codes: List[str] = field(default_factory=list)
    as_of: Optional[str] = None
    close: Optional[float] = None
    # RS line
    rs_at_52w_high: bool = False
    rs_days_since_high: Optional[int] = None
    rs_leads_price: bool = False
    rs_change_63d_pct: Optional[float] = None
    price_pct_below_52w_high: Optional[float] = None
    # Base
    base_days: Optional[int] = None
    base_depth_pct: Optional[float] = None
    pivot: Optional[float] = None
    pivot_distance_pct: Optional[float] = None  # negative = below pivot
    contraction_pct: List[float] = field(default_factory=list)
    contracting: bool = False
    tight_range_pct: Optional[float] = None
    volume_ratio: Optional[float] = None
    breakout_volume_ratio: Optional[float] = None
    status: str = ""
    # Trend
    trend_ok: Optional[bool] = None
    sma50: Optional[float] = None
    sma200: Optional[float] = None


def parse_price_history(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize a quote_export.ashx frame to date-indexed OHLCV, oldest first."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    frame = df.rename(columns=lambda c: str(c).strip().lower())
    required = {"date", "high", "low", "close", "volume"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Price history is missing columns: {sorted(missing)}")
    frame = frame.copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    for col in ("open", "high", "low", "close", "volume"):
        if col in frame.columns:
            frame[col] = pd.to_numeric(
                frame[col].astype(str).str.replace(",", ""), errors="coerce"
            )
    frame = frame.dropna(subset=["date", "high", "low", "close"])
    frame = frame.drop_duplicates("date", keep="last").set_index("date")
    return frame.sort_index()


def compute_rs_line(stock_close: pd.Series, bench_close: pd.Series) -> pd.Series:
    """RS line = stock close / benchmark close, on dates both traded."""
    joined = pd.concat([stock_close, bench_close], axis=1, join="inner").dropna()
    joined = joined[joined.iloc[:, 1] > 0]
    return (joined.iloc[:, 0] / joined.iloc[:, 1]).rename("rs")


def _pct(a: float, b: float) -> float:
    return (a / b - 1.0) * 100.0


def _range_pct(window: pd.DataFrame) -> float:
    hi = window["high"].max()
    return (hi - window["low"].min()) / hi * 100.0 if hi > 0 else 0.0


def analyze_rs_base(
    ticker: str,
    stock: pd.DataFrame,
    bench: pd.DataFrame,
    params: Optional[RSBaseParams] = None,
) -> RSBaseResult:
    """Check one stock for an RS line 52-week high while it builds a base."""
    p = params or RSBaseParams()
    res = RSBaseResult(ticker=ticker, passed=False)

    def fail(code: str, message: str) -> None:
        res.failed_codes.append(code)
        res.failed_rules.append(message)

    min_bars = p.max_base_days + p.tight_days
    if len(stock) < min_bars:
        fail("history", f"insufficient history ({len(stock)} bars)")
        return res

    # Align on dates shared with the benchmark so RS and price use one calendar.
    common = stock.index.intersection(bench.index)
    stock = stock.loc[common]
    if len(stock) < min_bars:
        fail("history", "insufficient overlap with benchmark history")
        return res

    close = stock["close"]
    res.as_of = stock.index[-1].strftime("%Y-%m-%d")
    res.close = round(float(close.iloc[-1]), 2)

    # ---- RS line -----------------------------------------------------------
    rs = compute_rs_line(close, bench["close"])
    rs_window = rs.iloc[-p.rs_lookback_days :]
    rs_high = rs_window.max()
    # Bars since the most recent bar at the window's high.
    at_high = rs_window[rs_window >= rs_high * (1 - 1e-9)]
    res.rs_days_since_high = (
        len(rs_window) - 1 - rs_window.index.get_loc(at_high.index[-1])
    )
    res.rs_at_52w_high = res.rs_days_since_high < p.rs_high_within_days
    if len(rs) > 63:
        res.rs_change_63d_pct = round(float(_pct(rs.iloc[-1], rs.iloc[-64])), 2)

    price_window = stock.iloc[-p.rs_lookback_days :]
    price_high = price_window["high"].max()
    res.price_pct_below_52w_high = round(
        float((1 - close.iloc[-1] / price_high) * 100.0), 2
    )
    recent_price_high = price_window["high"].iloc[-p.rs_high_within_days :].max()
    # "Blue dot": RS line at a new high before price has made one.
    res.rs_leads_price = res.rs_at_52w_high and recent_price_high < price_high
    if len(rs_window) < p.rs_lookback_days:
        fail("rs_high", f"RS line has only {len(rs_window)} bars (< 52 weeks)")
    elif not res.rs_at_52w_high:
        fail("rs_high", f"RS line 52w high was {res.rs_days_since_high} sessions ago")

    # ---- Trend -------------------------------------------------------------
    if len(close) >= 220:
        sma50 = close.rolling(50).mean()
        sma200 = close.rolling(200).mean()
        res.sma50 = round(float(sma50.iloc[-1]), 2)
        res.sma200 = round(float(sma200.iloc[-1]), 2)
        res.trend_ok = bool(
            close.iloc[-1] > sma50.iloc[-1] > sma200.iloc[-1]
            and sma200.iloc[-1] > sma200.iloc[-21]
        )
        if p.require_trend and not res.trend_ok:
            fail("trend", "not in uptrend (close > SMA50 > SMA200, SMA200 rising)")
    elif p.require_trend:
        fail("trend", "too little history for SMA200 trend check")

    # ---- Base --------------------------------------------------------------
    # Pivot = highest high of the lookback, excluding today so that a breakout
    # through the pivot today is still recognised.
    lookback = stock.iloc[-(p.max_base_days + 1) : -1]
    pivot = float(lookback["high"].max())
    res.pivot = round(pivot, 2)
    # Base starts at the earliest bar near the pivot (the left-side high).
    near = lookback.index[
        lookback["high"] >= pivot * (1 - p.left_side_tolerance_pct / 100)
    ]
    start_pos = stock.index.get_loc(near[0])
    base = stock.iloc[start_pos:]
    res.base_days = len(base)
    res.base_depth_pct = round(float((pivot - base["low"].min()) / pivot * 100.0), 2)
    res.pivot_distance_pct = round(float(_pct(close.iloc[-1], pivot)), 2)

    if res.base_days < p.min_base_days:
        fail("base_length", f"base only {res.base_days} sessions (< {p.min_base_days})")
    if res.base_depth_pct > p.max_base_depth_pct:
        fail(
            "base_depth",
            f"base too deep ({res.base_depth_pct}% > {p.max_base_depth_pct}%)",
        )
    if res.pivot_distance_pct < -p.max_pivot_distance_pct:
        fail(
            "below_pivot",
            f"{-res.pivot_distance_pct}% below pivot (> {p.max_pivot_distance_pct}%)",
        )
    if res.pivot_distance_pct > p.max_extension_pct:
        fail("extended", f"extended {res.pivot_distance_pct}% above pivot")

    # Volatility contraction: depth of each third of the base should shrink.
    if len(base) >= 9:
        thirds = [
            base.iloc[i * len(base) // 3 : (i + 1) * len(base) // 3] for i in range(3)
        ]
        res.contraction_pct = [round(float(_range_pct(t)), 2) for t in thirds]
        a, b, c = res.contraction_pct
        res.contracting = c < a and c <= b * 1.1
    res.tight_range_pct = round(float(_range_pct(stock.iloc[-p.tight_days :])), 2)
    if p.require_contraction:
        if not res.contracting:
            fail("contraction", f"ranges not contracting {res.contraction_pct}")
        if res.tight_range_pct > p.max_tight_range_pct:
            fail(
                "tightness",
                f"last {p.tight_days}d range {res.tight_range_pct}% too wide",
            )

    if "volume" in stock.columns and len(stock) >= 50:
        vol = stock["volume"]
        avg50 = vol.iloc[-50:].mean()
        if avg50 > 0:
            res.volume_ratio = round(float(vol.iloc[-p.tight_days :].mean() / avg50), 2)
            res.breakout_volume_ratio = round(float(vol.iloc[-1] / avg50), 2)
    if p.require_volume_dry_up and (
        res.volume_ratio is None or res.volume_ratio > p.max_volume_ratio
    ):
        fail("volume", f"volume not drying up (10d/50d = {res.volume_ratio})")

    if res.pivot_distance_pct >= 0:
        vol_note = (
            f", volume {res.breakout_volume_ratio}x avg"
            if res.breakout_volume_ratio is not None
            else ""
        )
        res.status = f"breaking out above pivot{vol_note}"
    else:
        res.status = f"in base, {-res.pivot_distance_pct}% below pivot"

    res.passed = not res.failed_rules
    return res


def rank_results(results: Sequence[RSBaseResult]) -> List[RSBaseResult]:
    """RS leading price first, then closest to pivot, then tightest."""
    return sorted(
        results,
        key=lambda r: (
            not r.rs_leads_price,
            abs(r.pivot_distance_pct or 0.0),
            r.tight_range_pct if r.tight_range_pct is not None else 1e9,
        ),
    )


@dataclass
class RSBaseScan:
    benchmark: str
    universe_size: int
    analyzed: int
    hits: List[RSBaseResult]
    near_misses: List[RSBaseResult]
    errors: Dict[str, str]
    fail_counts: Dict[str, int]


def run_scan(
    tickers: Sequence[str],
    fetch_history: Callable[[str], pd.DataFrame],
    benchmark: str = "SPY",
    params: Optional[RSBaseParams] = None,
    near_miss_max_failures: int = 1,
) -> RSBaseScan:
    """Analyze each ticker against the benchmark using ``fetch_history``.

    ``fetch_history`` returns a parsed frame (see ``parse_price_history``).
    """
    bench = fetch_history(benchmark)
    if bench.empty:
        raise ValueError(f"No price history for benchmark {benchmark}")

    hits: List[RSBaseResult] = []
    near: List[RSBaseResult] = []
    errors: Dict[str, str] = {}
    fail_counts: Dict[str, int] = {}
    analyzed = 0
    for ticker in tickers:
        if ticker == benchmark:
            continue
        try:
            history = fetch_history(ticker)
            result = analyze_rs_base(ticker, history, bench, params)
        except Exception as exc:  # one bad ticker must not stop the scan
            logger.warning("RS base scan failed for %s: %s", ticker, exc)
            errors[ticker] = str(exc)
            continue
        analyzed += 1
        if result.passed:
            hits.append(result)
            continue
        for code in result.failed_codes:
            fail_counts[code] = fail_counts.get(code, 0) + 1
        if len(result.failed_rules) <= near_miss_max_failures:
            near.append(result)

    return RSBaseScan(
        benchmark=benchmark,
        universe_size=len(tickers),
        analyzed=analyzed,
        hits=rank_results(hits),
        near_misses=rank_results(near),
        errors=errors,
        fail_counts=dict(sorted(fail_counts.items(), key=lambda kv: -kv[1])),
    )


def format_scan(scan: RSBaseScan, show_near_misses: bool = True) -> str:
    lines = [
        "RS Line 52-Week High + Base Scanner",
        "=" * 60,
        f"Benchmark: {scan.benchmark} | Universe: {scan.universe_size} | "
        f"Analyzed: {scan.analyzed} | Signals: {len(scan.hits)}",
        "",
    ]
    if not scan.hits:
        lines.append("No stock met every rule today.")
        lines.append("")
    for r in scan.hits:
        lines.extend(_format_result(r))

    if show_near_misses and scan.near_misses:
        lines.append("-" * 60)
        lines.append("Near misses (failed one rule):")
        for r in scan.near_misses[:15]:
            lines.append(f"  {r.ticker}: {r.failed_rules[0]} | {r.status}")
        lines.append("")
    if scan.fail_counts:
        lines.append(
            "Why others failed: "
            + ", ".join(f"{k} ({v})" for k, v in list(scan.fail_counts.items())[:6])
        )
    if scan.errors:
        lines.append(
            f"Errors: {', '.join(f'{k}: {v}' for k, v in scan.errors.items())}"
        )
    return "\n".join(lines).rstrip()


def _format_result(r: RSBaseResult) -> List[str]:
    tag = " [RS leads price]" if r.rs_leads_price else ""
    days = "today" if r.rs_days_since_high == 0 else f"{r.rs_days_since_high}d ago"
    vol = f"{r.volume_ratio}x" if r.volume_ratio is not None else "N/A"
    rs63 = f"{r.rs_change_63d_pct:+.1f}%" if r.rs_change_63d_pct is not None else "N/A"
    return [
        f"{r.ticker}{tag}  close ${r.close} ({r.as_of})",
        f"  RS line: 52w high {days} | RS 3-month {rs63} | "
        f"price {r.price_pct_below_52w_high}% below 52w high",
        f"  Base: {r.base_days} sessions, {r.base_depth_pct}% deep | pivot ${r.pivot} "
        f"({r.pivot_distance_pct:+.2f}%) | {r.status}",
        f"  Range by base third: {' -> '.join(f'{x}%' for x in r.contraction_pct)} | "
        f"last 10d range {r.tight_range_pct}% | volume 10d/50d {vol}",
        "",
    ]
