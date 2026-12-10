"""Command line front end for the seven-rule trade checker.

Example:
    trade-check --p 0.55 --win 300 --loss 150 --account 50000 --risk 1000 \
        --ideas 5 --sharpe 0.12 --n 500 --dd 0.08 --max-dd 0.2
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from .trade_rules import TradeInput, check_trade, format_report


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="trade-check",
        description="Check a trade against the 7 trading equations.",
    )
    a = ap.add_argument
    a("--p", type=float, required=True, help="win probability, e.g. 0.55")
    a("--win", type=float, required=True, help="average win size (positive)")
    a("--loss", type=float, required=True, help="average loss size (positive)")
    a("--account", type=float, help="account size in $")
    a("--risk", type=float, help="$ you lose if the stop is hit")
    a("--kelly-mult", type=float, default=0.5, help="Kelly fraction (default 0.5)")
    a("--mean-return", type=float, help="avg return per period, decimal")
    a("--sigma", type=float, help="stdev of returns per period, decimal")
    a("--sharpe", type=float, help="Sharpe ratio per period (same period as --n)")
    a("--n", type=int, help="number of periods behind the Sharpe ratio")
    a("--returns-file", help="file of backtest returns, one decimal per line")
    a("--ideas", type=int, help="number of ideas/variants tested")
    a("--daily-sigma", type=float, help="daily volatility, decimal (0.02 = 2%%)")
    a("--shares", type=float, help="order size in shares")
    a("--adv", type=float, help="average daily volume in shares")
    a("--position-value", type=float, help="position size in $")
    a("--dd", type=float, help="current drawdown from peak, decimal")
    a("--max-dd", type=float, help="drawdown at which you stop, decimal")
    a("--json", action="store_true", help="print JSON instead of text")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = _parser().parse_args(argv)
    returns = None
    if args.returns_file:
        with open(args.returns_file) as fh:
            returns = [float(x) for x in fh.read().split() if x.strip()]
    trade = TradeInput(
        p=args.p,
        win=args.win,
        loss=args.loss,
        account_size=args.account,
        risk_amount=args.risk,
        kelly_multiplier=args.kelly_mult,
        mean_return=args.mean_return,
        sigma=args.sigma,
        sharpe=args.sharpe,
        n_periods=args.n,
        backtest_returns=returns,
        ideas_tested=args.ideas,
        daily_sigma=args.daily_sigma,
        order_shares=args.shares,
        avg_daily_volume=args.adv,
        position_value=args.position_value,
        current_drawdown=args.dd,
        max_drawdown=args.max_dd,
    )
    try:
        report = check_trade(trade)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(format_report(report))
    return 0 if report.verdict == "TAKE" else 1


if __name__ == "__main__":
    sys.exit(main())
