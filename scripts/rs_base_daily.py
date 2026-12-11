#!/usr/bin/env python3
"""Daily list: RS line at a 52-week high + a base at a proper buy point.

A stock makes the list when both hold:

* its RS line (close / SPY close) closed at a 52-week high within the last
  ``--rs-days`` sessions, and
* on the daily or the weekly chart it has a flat base, cup with handle, cup
  or double bottom and is either breaking out (closed above the pivot within
  the last 5 sessions / this week, now 0-5% above it) or still building the
  base within 5% below the pivot.

Steps: a Finviz Elite screener export gives liquid stocks above the 200-day
average, near their highs and outperforming SPY over 3 and 6 months (a
necessary condition for an RS line high). Each survivor's daily history comes
from ``quote_export.ashx``.

Usage (from the repo root, FINVIZ_API_KEY set):

    PYTHONPATH=. python3 scripts/rs_base_daily.py --out reports/rs_base
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

import pandas as pd
import requests

from src.finviz_client.base_patterns import PatternParams, Setup, find_setup, to_weekly
from src.finviz_client.rs_base import compute_rs_line, parse_price_history

BASE_URL = "https://elite.finviz.com"
UNIVERSE_FILTERS = (
    "cap_smallover,ind_stocksonly,sh_avgvol_o300,sh_price_o10,ta_sma200_pa"
)
COLUMNS = ",".join(str(i) for i in range(129))


@dataclass
class Hit:
    ticker: str
    company: str
    industry: str
    timeframe: str
    status: str
    pattern: str
    weeks: float
    depth_pct: float
    pivot: float
    close: float
    pivot_distance_pct: float
    breakout_date: Optional[str]
    breakout_volume_ratio: Optional[float]
    volume_ratio: Optional[float]
    rs_days_since_high: int
    rs_leads_price: bool
    base_start: str


class Finviz:
    def __init__(self, key: str, pause: float = 0.25):
        self.key = key
        self.pause = pause
        self.session = requests.Session()

    def get(self, path: str, params: Dict[str, str]) -> str:
        params = {**params, "auth": self.key}
        last: Optional[Exception] = None
        for attempt in range(4):
            time.sleep(self.pause * (2**attempt))
            try:
                r = self.session.get(f"{BASE_URL}/{path}", params=params, timeout=30)
                if r.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {r.status_code}")
                r.raise_for_status()
                if r.text.lstrip().startswith("<"):
                    raise RuntimeError("Finviz returned HTML (check FINVIZ_API_KEY)")
                return r.text
            except (requests.RequestException, RuntimeError) as exc:
                last = exc
        raise RuntimeError(f"{path} failed: {last}")

    def screen(self, filters: str) -> pd.DataFrame:
        text = self.get("export.ashx", {"v": "152", "f": filters, "c": COLUMNS})
        return pd.read_csv(io.StringIO(text))

    def snapshot(self, ticker: str) -> pd.DataFrame:
        text = self.get("export.ashx", {"v": "152", "t": ticker, "c": COLUMNS})
        return pd.read_csv(io.StringIO(text))

    def history(self, ticker: str) -> pd.DataFrame:
        text = self.get("quote_export.ashx", {"t": ticker, "p": "d"})
        return parse_price_history(pd.read_csv(io.StringIO(text)))


def _pct(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series.astype(str).str.rstrip("%"), errors="coerce")


def build_universe(fv: Finviz, max_below_high: float, slack: float) -> pd.DataFrame:
    df = fv.screen(UNIVERSE_FILTERS)
    spy = fv.snapshot("SPY").iloc[0]
    q_spy = float(str(spy["Performance (Quarter)"]).rstrip("%"))
    h_spy = float(str(spy["Performance (Half Year)"]).rstrip("%"))
    below_high = -_pct(df["52-Week High"])
    keep = (
        (below_high <= max_below_high)
        & (_pct(df["Performance (Quarter)"]) >= q_spy - slack)
        & (_pct(df["Performance (Half Year)"]) >= h_spy - slack)
    )
    print(
        f"universe: {len(df)} liquid stocks above SMA200 -> {int(keep.sum())} near "
        f"highs and beating SPY (SPY 3m {q_spy:+.1f}%, 6m {h_spy:+.1f}%)",
        file=sys.stderr,
    )
    return df[keep]


def rs_status(stock: pd.DataFrame, bench: pd.DataFrame, within: int):
    rs = compute_rs_line(stock["close"], bench["close"])
    if len(rs) < 252:
        return None
    window = rs.iloc[-252:]
    top = window.max()
    last_top = window[window >= top * (1 - 1e-9)].index[-1]
    days = len(window) - 1 - window.index.get_loc(last_top)
    if days >= within:
        return None
    price_high = stock["high"].iloc[-252:].max()
    leads = bool(stock["high"].iloc[-within:].max() < price_high)
    return days, leads


def analyze(
    ticker: str,
    row: pd.Series,
    stock: pd.DataFrame,
    bench: pd.DataFrame,
    rs_days: int,
) -> Optional[Hit]:
    stock = stock.loc[stock.index.intersection(bench.index)]
    if len(stock) < 260:
        return None
    rs = rs_status(stock, bench, rs_days)
    if rs is None:
        return None
    setups: List[Setup] = []
    for frame, params in (
        (stock, PatternParams()),
        (to_weekly(stock), PatternParams.weekly()),
    ):
        s = find_setup(frame, params)
        if s is not None:
            setups.append(s)
    if not setups:
        return None
    # Prefer a breakout over a base still building; then the daily chart.
    setups.sort(key=lambda s: (s.status != "breakout", s.timeframe != "daily"))
    s = setups[0]
    return Hit(
        ticker=ticker,
        company=str(row.get("Company", "")),
        industry=str(row.get("Industry", "")),
        timeframe=s.timeframe,
        status=s.status,
        pattern=s.base.pattern,
        weeks=s.weeks,
        depth_pct=s.base.depth_pct,
        pivot=round(s.base.pivot, 2),
        close=s.close,
        pivot_distance_pct=s.pivot_distance_pct,
        breakout_date=s.breakout_date,
        breakout_volume_ratio=s.breakout_volume_ratio,
        volume_ratio=s.volume_ratio,
        rs_days_since_high=rs[0],
        rs_leads_price=rs[1],
        base_start=s.start_date,
    )


def to_markdown(hits: List[Hit], as_of: str, stats: Dict[str, int]) -> str:
    out = [f"# RS line new high + base list, {as_of}", ""]
    out.append(
        f"Scanned {stats['universe']} candidates ({stats['rs_high']} with the RS "
        f"line at a 52-week high). Buy zone = 0-5% above the pivot. Volume is the "
        f"breakout bar vs its 50-day (daily) or 10-week (weekly) average; 1.4x+ "
        f"is the ideal."
    )
    out.append("")

    def rs_txt(h: Hit) -> str:
        t = "today" if h.rs_days_since_high == 0 else f"{h.rs_days_since_high}d ago"
        return t + (" (leads price)" if h.rs_leads_price else "")

    groups = [
        ("Breakouts in the buy zone", [h for h in hits if h.status == "breakout"]),
        (
            "Building, within 5% of the pivot",
            [h for h in hits if h.status == "building"],
        ),
    ]
    for title, rows in groups:
        out.append(f"## {title} ({len(rows)})")
        out.append("")
        if not rows:
            out.append("None today.")
            out.append("")
            continue
        breakout = rows[0].status == "breakout"
        head = "| Ticker | Base | Chart | Weeks | Depth | Pivot | Close | From pivot |"
        head += " Breakout vol |" if breakout else " Vol today |"
        head += " RS new high |"
        out.append(head)
        out.append("|---" * (head.count("|") - 1) + "|")
        for h in rows:
            vol = h.breakout_volume_ratio if breakout else h.volume_ratio
            vol_txt = f"{vol:.1f}x" if vol is not None else "n/a"
            if breakout and h.breakout_date:
                vol_txt += f" ({h.breakout_date[5:]})"
            out.append(
                f"| {h.ticker} | {h.pattern} | {h.timeframe} | {h.weeks:g} | "
                f"{h.depth_pct:.0f}% | {h.pivot:.2f} | {h.close:.2f} | "
                f"{h.pivot_distance_pct:+.1f}% | {vol_txt} | {rs_txt(h)} |"
            )
        out.append("")
    out.append(
        "_Patterns are detected by rules on price history, so check each chart "
        "before acting. Not financial advice._"
    )
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--rs-days",
        type=int,
        default=5,
        help="RS line 52w high within this many sessions (default 5)",
    )
    ap.add_argument("--max-below-high", type=float, default=35.0)
    ap.add_argument(
        "--slack",
        type=float,
        default=3.0,
        help="allowed shortfall vs SPY 3m/6m performance, points",
    )
    ap.add_argument("--tickers", help="comma list to check instead of the screen")
    ap.add_argument("--out", help="directory for <date>.md and <date>.json")
    args = ap.parse_args()

    key = os.environ.get("FINVIZ_API_KEY")
    if not key:
        print("FINVIZ_API_KEY is required", file=sys.stderr)
        return 2
    fv = Finviz(key)
    if args.tickers:
        names = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
        universe = pd.DataFrame({"Ticker": names})
    else:
        universe = build_universe(fv, args.max_below_high, args.slack)

    bench = fv.history("SPY")
    as_of = bench.index[-1].strftime("%Y-%m-%d")
    hits: List[Hit] = []
    rs_high = 0
    errors: Dict[str, str] = {}
    for _, row in universe.iterrows():
        ticker = str(row["Ticker"])
        try:
            stock = fv.history(ticker)
            if stock.index[-1] != bench.index[-1]:
                continue  # stale or halted
            if rs_status(
                stock.loc[stock.index.intersection(bench.index)], bench, args.rs_days
            ):
                rs_high += 1
            hit = analyze(ticker, row, stock, bench, args.rs_days)
        except Exception as exc:  # one bad ticker must not stop the list
            errors[ticker] = str(exc)
            continue
        if hit:
            hits.append(hit)

    hits.sort(
        key=lambda h: (
            h.status != "breakout",
            -h.pivot_distance_pct if h.status == "building" else h.pivot_distance_pct,
        )
    )
    stats = {"universe": len(universe), "rs_high": rs_high, "errors": len(errors)}
    md = to_markdown(hits, as_of, stats)
    if errors:
        md += (
            f"\n\nSkipped {len(errors)} tickers on errors: {', '.join(sorted(errors))}"
        )
    print(md)
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, f"{as_of}.md"), "w") as f:
            f.write(md + "\n")
        with open(os.path.join(args.out, f"{as_of}.json"), "w") as f:
            json.dump(
                {
                    "as_of": as_of,
                    "stats": stats,
                    "errors": errors,
                    "hits": [asdict(h) for h in hits],
                },
                f,
                indent=2,
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
