"""Trade checker built on seven trading equations.

Each rule is a small, pure function. ``check_trade`` runs every rule that has
the inputs it needs and returns a take/skip verdict. Rules without inputs are
reported as "not checked" rather than silently passing.

The seven rules:

1. Expected value      EV = p*Win - (1-p)*Loss          trade only if EV > 0
2. Kelly size          f = p - (1-p)/b                   bet half of f
3. Volatility tax      growth ~ mean - sigma^2/2         cut size in wild markets
4. Skill or luck       t = SR * sqrt(n)                  go live only if t > 2
5. Fake winners        1 - 0.95^N                        count every idea tested
6. Price impact        cost ~ sigma * sqrt(Q/V)          slice big orders
7. Drawdown            gain = DD / (1 - DD)              stop at a set loss

These are heuristics for discipline, not financial advice. Every output is
only as good as the estimates that go in, especially ``p`` and the win/loss
sizes.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Sequence

PASS = "pass"
FAIL = "fail"
WARN = "warn"
SKIPPED = "not checked"

# Share of average daily volume above which an order should be sliced.
SLICE_THRESHOLD = 0.01


# --------------------------------------------------------------------------
# The seven equations
# --------------------------------------------------------------------------


def expected_value(p: float, win: float, loss: float) -> float:
    """Rule 1: EV = p*Win - (1-p)*Loss (win and loss are positive sizes)."""
    return p * win - (1 - p) * loss


def kelly_fraction(p: float, b: float) -> float:
    """Rule 2: full Kelly fraction f = p - (1-p)/b, where b = Win/Loss."""
    if b <= 0:
        raise ValueError("b (win/loss ratio) must be positive")
    return p - (1 - p) / b


def volatility_tax(mean_return: float, sigma: float) -> float:
    """Rule 3: compound growth ~ arithmetic mean - sigma^2 / 2."""
    return mean_return - sigma**2 / 2


def t_stat(sharpe: float, n: int) -> float:
    """Rule 4: t = SR * sqrt(n). SR and n must use the same period."""
    return sharpe * math.sqrt(n)


def fake_winner_odds(n_ideas: int, alpha: float = 0.05) -> float:
    """Rule 5: chance at least one of N tested ideas looks good by luck."""
    return 1 - (1 - alpha) ** n_ideas


def required_t(n_ideas: int, base: float = 2.0, alpha: float = 0.05) -> float:
    """t a strategy must beat once N ideas were tried (Bonferroni, two-sided).

    Never lower than ``base`` (the card's t > 2).
    """
    n_ideas = max(1, n_ideas)
    z = NormalDist().inv_cdf(1 - alpha / (2 * n_ideas))
    return max(base, z)


def price_impact(sigma_daily: float, order_qty: float, avg_volume: float) -> float:
    """Rule 6: impact cost as a fraction of price ~ sigma * sqrt(Q/V)."""
    if avg_volume <= 0:
        raise ValueError("avg_volume must be positive")
    return sigma_daily * math.sqrt(order_qty / avg_volume)


def recovery_gain(drawdown: float) -> float:
    """Rule 7: gain needed to recover a drawdown, DD / (1 - DD)."""
    if not 0 <= drawdown < 1:
        raise ValueError("drawdown must be in [0, 1)")
    return drawdown / (1 - drawdown)


def sharpe_from_returns(returns: Sequence[float]) -> float:
    """Per-period Sharpe ratio (mean / sample stdev) of a return series."""
    if len(returns) < 2:
        raise ValueError("need at least 2 returns")
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    if var == 0:
        raise ValueError("returns have zero variance")
    return mean / math.sqrt(var)


# --------------------------------------------------------------------------
# Trade check
# --------------------------------------------------------------------------


@dataclass
class TradeInput:
    """Everything the checker can use. Only p, win and loss are required.

    Units: ``win`` and ``loss`` are positive sizes in the same unit (dollars,
    percent or R). ``risk_amount`` and ``account_size`` are in dollars.
    Returns, sigma and drawdowns are decimals (0.2 = 20%).
    """

    p: float
    win: float
    loss: float
    # Sizing (rule 2)
    account_size: Optional[float] = None
    risk_amount: Optional[float] = None  # $ lost if the stop is hit
    kelly_multiplier: float = 0.5
    # Volatility tax (rule 3): per-period mean return and stdev, same period
    mean_return: Optional[float] = None
    sigma: Optional[float] = None
    # Skill or luck (rule 4)
    sharpe: Optional[float] = None
    n_periods: Optional[int] = None
    backtest_returns: Optional[List[float]] = None
    # Fake winners (rule 5)
    ideas_tested: Optional[int] = None
    # Price impact (rule 6)
    daily_sigma: Optional[float] = None
    order_shares: Optional[float] = None
    avg_daily_volume: Optional[float] = None
    position_value: Optional[float] = None  # $ size of the position
    # Drawdown (rule 7)
    current_drawdown: Optional[float] = None
    max_drawdown: Optional[float] = None


@dataclass
class RuleResult:
    rule: int
    name: str
    status: str
    detail: str
    values: Dict[str, float] = field(default_factory=dict)


@dataclass
class TradeReport:
    verdict: str  # "TAKE" or "SKIP"
    results: List[RuleResult]
    suggested_risk: Optional[float] = None
    suggested_risk_fraction: Optional[float] = None
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _validate(t: TradeInput) -> None:
    if not 0 < t.p < 1:
        raise ValueError("p must be between 0 and 1 (e.g. 0.55)")
    if t.win <= 0 or t.loss <= 0:
        raise ValueError("win and loss must be positive sizes")
    for name in ("current_drawdown", "max_drawdown"):
        v = getattr(t, name)
        if v is not None and not 0 <= v < 1:
            raise ValueError(f"{name} must be a decimal in [0, 1), e.g. 0.15")
    if t.account_size is not None and t.account_size <= 0:
        raise ValueError("account_size must be positive")


def check_trade(t: TradeInput) -> TradeReport:
    """Run every rule that has inputs and return a verdict."""
    _validate(t)
    results: List[RuleResult] = []
    b = t.win / t.loss

    # 1. Expected value
    ev = expected_value(t.p, t.win, t.loss)
    ev_per_loss = ev / t.loss
    results.append(
        RuleResult(
            1,
            "Expected value",
            PASS if ev > 0 else FAIL,
            f"EV = {ev:+.4g} per trade ({ev_per_loss:+.2f}R). "
            + ("Positive edge." if ev > 0 else "No edge: trade only if EV > 0."),
            {"ev": ev, "ev_r": ev_per_loss},
        )
    )

    # 2. Kelly size
    f = kelly_fraction(t.p, b)
    sized = max(0.0, f * t.kelly_multiplier)
    kelly_vals = {"b": b, "kelly_f": f, "sized_f": sized}
    suggested_risk = None
    vol_scale = 1.0

    # 3. Volatility tax (computed before sizing so it can scale size down)
    if t.mean_return is not None and t.sigma is not None:
        g = volatility_tax(t.mean_return, t.sigma)
        drag = t.sigma**2 / 2
        if g <= 0:
            status = FAIL
            msg = (
                f"Growth ~ {g:+.2%} after a {drag:.2%} volatility drag: "
                "volatility eats the whole average return."
            )
            vol_scale = 0.0
        else:
            # Size by the share of the average return that survives the tax:
            # if the drag eats 40% of the average, bet 60% of the Kelly size.
            vol_scale = g / t.mean_return
            if vol_scale < 0.75:
                status = WARN
                msg = (
                    f"Growth ~ {g:+.2%} vs average {t.mean_return:+.2%}: the "
                    f"{drag:.2%} drag eats {1 - vol_scale:.0%} of it. Wild "
                    f"market: cut size to {vol_scale:.0%}."
                )
            else:
                status = PASS
                msg = (
                    f"Growth ~ {g:+.2%} after a {drag:.2%} volatility drag; "
                    f"size scaled to {vol_scale:.0%}."
                )
        results.append(
            RuleResult(
                3,
                "Volatility tax",
                status,
                msg,
                {"growth": g, "drag": drag, "size_scale": vol_scale},
            )
        )
    else:
        results.append(
            RuleResult(
                3, "Volatility tax", SKIPPED, "Give mean_return and sigma to check."
            )
        )

    final_f = sized * vol_scale
    kelly_vals["final_f"] = final_f
    if f <= 0:
        k_status = FAIL
        k_msg = f"Kelly f = {f:.2%}: the edge does not support any size."
    else:
        k_msg = f"Kelly f = {f:.2%} of the account; half Kelly = {sized:.2%}" + (
            f", after volatility cut = {final_f:.2%}." if vol_scale < 1 else "."
        )
        k_status = PASS
        if t.account_size is not None:
            suggested_risk = final_f * t.account_size
            kelly_vals["suggested_risk"] = suggested_risk
            k_msg += f" Max risk: ${suggested_risk:,.2f}."
            if t.risk_amount is not None:
                risk_frac = t.risk_amount / t.account_size
                kelly_vals["risk_fraction"] = risk_frac
                if t.risk_amount > suggested_risk * 1.0001:
                    k_status = FAIL
                    k_msg += (
                        f" Planned risk ${t.risk_amount:,.2f} ({risk_frac:.2%}) is "
                        "over the limit: size down."
                    )
                else:
                    k_msg += f" Planned risk {risk_frac:.2%} is within it."
    results.insert(1, RuleResult(2, "Kelly size", k_status, k_msg, kelly_vals))

    # 4 + 5. Skill or luck, adjusted for how many ideas were tried
    sharpe = t.sharpe
    n = t.n_periods
    if t.backtest_returns:
        sharpe = sharpe_from_returns(t.backtest_returns)
        n = len(t.backtest_returns)
    n_ideas = t.ideas_tested or 1
    threshold = required_t(n_ideas)
    if sharpe is not None and n is not None:
        tval = t_stat(sharpe, n)
        ok = tval > threshold
        results.append(
            RuleResult(
                4,
                "Skill or luck",
                PASS if ok else FAIL,
                f"t = {sharpe:.3f} x sqrt({n}) = {tval:.2f}; needs > {threshold:.2f}"
                + (" (raised for ideas tested)." if threshold > 2 else ".")
                + ("" if ok else " Not proven: do not go live."),
                {"t": tval, "required_t": threshold, "sharpe": sharpe, "n": n},
            )
        )
    else:
        results.append(
            RuleResult(
                4,
                "Skill or luck",
                SKIPPED,
                "Give sharpe and n_periods (or backtest_returns) to check.",
            )
        )

    if t.ideas_tested is not None:
        odds = fake_winner_odds(t.ideas_tested)
        results.append(
            RuleResult(
                5,
                "Fake winners",
                WARN if odds >= 0.5 else PASS,
                f"{t.ideas_tested} ideas tested: {odds:.0%} chance at least one "
                f"looks good by luck. Required t raised to {threshold:.2f}.",
                {"fake_odds": odds, "required_t": threshold},
            )
        )
    else:
        results.append(
            RuleResult(
                5,
                "Fake winners",
                SKIPPED,
                "Give ideas_tested (count every variant you tried).",
            )
        )

    # 6. Price impact
    if (
        t.daily_sigma is not None
        and t.order_shares is not None
        and t.avg_daily_volume is not None
    ):
        cost = price_impact(t.daily_sigma, t.order_shares, t.avg_daily_volume)
        participation = t.order_shares / t.avg_daily_volume
        vals = {"impact": cost, "participation": participation}
        status = WARN if participation > SLICE_THRESHOLD else PASS
        msg = (
            f"Impact ~ {cost:.3%} of price; order is {participation:.2%} of "
            "average daily volume."
        )
        if participation > SLICE_THRESHOLD:
            msg += " Slice the order."
        if t.position_value is not None and t.risk_amount is not None:
            # Pay impact on entry and exit; compare to dollar EV per trade.
            cost_dollars = 2 * cost * t.position_value
            vals["impact_dollars"] = cost_dollars
            ev_dollars = ev_per_loss * t.risk_amount
            vals["ev_after_impact"] = ev_dollars - cost_dollars
            msg += f" Round-trip impact ${cost_dollars:,.2f} vs EV ${ev_dollars:,.2f}."
            if ev_dollars - cost_dollars <= 0:
                status = FAIL
                msg += " Impact wipes out the edge."
        results.append(RuleResult(6, "Price impact", status, msg, vals))
    else:
        results.append(
            RuleResult(
                6,
                "Price impact",
                SKIPPED,
                "Give daily_sigma, order_shares and avg_daily_volume to check.",
            )
        )

    # 7. Drawdown
    if t.current_drawdown is not None:
        dd = t.current_drawdown
        gain = recovery_gain(dd)
        vals = {"drawdown": dd, "recovery_gain": gain}
        msg = f"Down {dd:.1%}: needs +{gain:.1%} to recover."
        status = PASS
        if t.max_drawdown is not None:
            vals["max_drawdown"] = t.max_drawdown
            if dd >= t.max_drawdown:
                status = FAIL
                msg += f" At or past your {t.max_drawdown:.0%} stop: stop trading."
            elif t.account_size is not None and t.risk_amount is not None:
                # Drawdown after this trade loses, measured from the peak
                equity_frac = (1 - dd) * (1 - t.risk_amount / t.account_size)
                dd_after = 1 - equity_frac
                vals["drawdown_if_loss"] = dd_after
                msg += f" If this trade loses: down {dd_after:.1%}."
                if dd_after > t.max_drawdown:
                    status = FAIL
                    msg += f" That breaks your {t.max_drawdown:.0%} stop: size down."
        results.append(RuleResult(7, "Drawdown", status, msg, vals))
    else:
        results.append(
            RuleResult(
                7,
                "Drawdown",
                SKIPPED,
                "Give current_drawdown (and max_drawdown) to check.",
            )
        )

    results.sort(key=lambda r: r.rule)
    reasons = [
        f"Rule {r.rule} ({r.name}): {r.detail}" for r in results if r.status == FAIL
    ]
    verdict = "SKIP" if reasons else "TAKE"
    return TradeReport(
        verdict=verdict,
        results=results,
        suggested_risk=suggested_risk,
        suggested_risk_fraction=final_f,
        reasons=reasons,
    )


_ICON = {PASS: "PASS", FAIL: "FAIL", WARN: "WARN", SKIPPED: "----"}


def format_report(report: TradeReport) -> str:
    """Plain-text report for a terminal or chat."""
    lines = [f"VERDICT: {report.verdict}", ""]
    for r in report.results:
        lines.append(f"[{_ICON[r.status]}] {r.rule}. {r.name}: {r.detail}")
    if report.verdict == "SKIP":
        lines += ["", "Why skip:"] + [f"  - {x}" for x in report.reasons]
    skipped = [r for r in report.results if r.status == SKIPPED]
    if skipped:
        lines += [
            "",
            f"{len(skipped)} rule(s) not checked for lack of inputs; "
            "the verdict covers only the rules shown as PASS/WARN/FAIL.",
        ]
    lines += [
        "",
        "Heuristics, not financial advice. Results depend on honest p and "
        "win/loss estimates.",
    ]
    return "\n".join(lines)
