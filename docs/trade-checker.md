# Trade checker: the 7 equations

`check_trade` (MCP tool) and `trade-check` (CLI) check a trade against seven
rules and answer **TAKE** or **SKIP**. It is pure math and needs no Finviz key.
Any rule whose inputs are missing is shown as "not checked"; the verdict only
covers the rules that ran. A single FAIL means SKIP.

| # | Rule | Equation | Fails when |
|---|------|----------|------------|
| 1 | Expected value | EV = p·Win − (1−p)·Loss | EV ≤ 0 |
| 2 | Kelly size | f = p − (1−p)/b, b = Win/Loss; bet f/2 | f ≤ 0, or planned risk > half Kelly × account (after rule 3's cut) |
| 3 | Volatility tax | growth ≈ mean − σ²/2 | growth ≤ 0. Otherwise size is scaled by growth/mean (WARN below 75%) |
| 4 | Skill or luck | t = SR·√n | t ≤ the required t (2, raised by rule 5) |
| 5 | Fake winners | 1 − 0.95^N | Never fails alone; raises the t bar to the Bonferroni level for N ideas (WARN at ≥50% fake odds) |
| 6 | Price impact | cost ≈ σ·√(Q/V) | Round-trip impact ≥ dollar EV. WARN (slice) when Q > 1% of daily volume |
| 7 | Drawdown | gain = DD/(1−DD) | Current DD ≥ your stop, or a loss on this trade would push past it |

Units: `win`/`loss` are positive sizes in one unit (dollars, % or R). Returns,
σ and drawdowns are decimals (0.02 = 2%). SR and n must use the same period
(daily SR with a count of days, not an annualized SR).

## CLI

```bash
trade-check --p 0.55 --win 300 --loss 150 --account 50000 --risk 1000 \
  --ideas 10 --sharpe 0.12 --n 500 --mean-return 0.01 --sigma 0.1 \
  --daily-sigma 0.02 --shares 2000 --adv 800000 --position-value 60000 \
  --dd 0.08 --max-dd 0.2
```

Add `--json` for machine output. The exit code is 0 for TAKE, 1 for SKIP and
2 for bad input. `--returns-file` takes backtest returns (one per line) in
place of `--sharpe`/`--n`.

## In Claude

Ask: "Check this trade: AAPL long, 55% win rate, +$300/−$150, risking $1,000
of $50k, down 8% with a 20% stop." For price impact, Claude can pull average
volume and volatility with `get_stock_fundamentals` first.

These are heuristics for discipline, not financial advice. Kelly in particular
is only as good as honest estimates of p and b; overestimating p oversizes.
