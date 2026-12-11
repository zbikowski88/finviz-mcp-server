#!/usr/bin/env python3
"""Intraday alerts for the RS line + base watchlist.

Reads the latest daily list (``<date>.json`` written by ``rs_base_daily.py``)
and checks live Finviz Elite quotes for its names. A ticker alerts once per
day when it meets the criteria:

* **breakout**: price is above its pivot and no more than 5% above it, having
  been at or below the pivot in the daily list; relative volume (Finviz's
  intraday volume vs normal pace) is shown so you can judge the move.
* **extended**: a breakout that has run past the 5% buy zone (reported once,
  so you know the entry has passed).

The RS line check uses the live price against SPY's live price and the
stock's 52-week RS line high from daily closes, so the alert says whether
the RS line is at a new high right now.

Prints nothing and exits 0 when nothing new triggered; prints the alerts and
records them in ``alerts-<today>.json`` next to the list otherwise.

    PYTHONPATH=. python3 scripts/rs_base_alerts.py --dir /mnt/project-files/rs-base-list
"""

from __future__ import annotations

import argparse
import glob
import io
import json
import os
import sys
from datetime import datetime
from typing import Dict, List
from zoneinfo import ZoneInfo

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rs_base_daily import Finviz  # noqa: E402

from src.finviz_client.rs_base import compute_rs_line  # noqa: E402

TZ = ZoneInfo("America/Chicago")
BUY_ZONE_PCT = 5.0


def latest_list(directory: str) -> dict:
    files = sorted(
        f
        for f in glob.glob(os.path.join(directory, "*.json"))
        if not os.path.basename(f).startswith("alerts-")
    )
    if not files:
        raise SystemExit(f"no daily list in {directory}")
    with open(files[-1]) as f:
        return json.load(f)


def quotes(fv: Finviz, tickers: List[str]) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for i in range(0, len(tickers), 50):
        text = fv.get(
            "export.ashx",
            {"v": "152", "t": ",".join(tickers[i : i + 50]), "c": "1,65,66,67,64"},
        )
        for _, row in pd.read_csv(io.StringIO(text)).iterrows():
            out[str(row["Ticker"])] = {
                "price": float(row["Price"]),
                "change": str(row["Change"]),
                "rel_volume": row.get("Relative Volume"),
            }
    return out


def rs_new_high(fv: Finviz, ticker: str, price: float, spy_price: float, bench):
    stock = fv.history(ticker)
    rs = compute_rs_line(stock["close"], bench["close"]).iloc[-251:]
    return price / spy_price >= rs.max()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", default="/mnt/project-files/rs-base-list")
    args = ap.parse_args()
    key = os.environ.get("FINVIZ_API_KEY")
    if not key:
        print("FINVIZ_API_KEY is required", file=sys.stderr)
        return 2

    data = latest_list(args.dir)
    hits = {h["ticker"]: h for h in data["hits"]}
    if not hits:
        return 0
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    state_path = os.path.join(args.dir, f"alerts-{today}.json")
    state: Dict[str, str] = {}
    if os.path.exists(state_path):
        with open(state_path) as f:
            state = json.load(f)

    fv = Finviz(key)
    live = quotes(fv, list(hits))
    spy = quotes(fv, ["SPY"]).get("SPY")
    bench = fv.history("SPY")
    alerts: List[str] = []
    for ticker, h in hits.items():
        q = live.get(ticker)
        if not q or not spy:
            continue
        dist = (q["price"] / h["pivot"] - 1) * 100
        if 0 < dist <= BUY_ZONE_PCT:
            kind = "breakout"
        elif dist > BUY_ZONE_PCT:
            kind = "extended"
        else:
            continue
        if h["status"] == "breakout" and kind == "breakout":
            continue  # already listed as a breakout last night
        if state.get(ticker) in (kind, "extended"):
            continue
        rs_high = rs_new_high(fv, ticker, q["price"], spy["price"], bench)
        rv = q["rel_volume"]
        rv_txt = f"rel volume {float(rv):.1f}x" if pd.notna(rv) else "rel volume n/a"
        if kind == "breakout":
            line = (
                f"🔔 {ticker} breaking out of its {h['pattern']} ({h['timeframe']}): "
                f"${q['price']:.2f}, {dist:+.1f}% vs pivot ${h['pivot']:.2f} "
                f"(buy zone to ${h['pivot'] * 1.05:.2f}), {q['change']} today, {rv_txt}, "
                f"RS line {'at a new high' if rs_high else 'below its high'} now"
            )
        else:
            line = (
                f"⚠️ {ticker} is {dist:+.1f}% above its ${h['pivot']:.2f} pivot, "
                f"past the 5% buy zone (${q['price']:.2f}, {rv_txt})"
            )
        alerts.append(line)
        state[ticker] = kind

    if alerts:
        now = datetime.now(TZ).strftime("%-I:%M %p CT")
        print(f"RS line + base alerts, {now} (list of {data['as_of']}):")
        print("\n".join(f"- {a}" for a in alerts))
        with open(state_path, "w") as f:
            json.dump(state, f, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
