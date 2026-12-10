"""Unit tests for the seven-rule trade checker."""

import math

import pytest

from src.trade_check_cli import main as cli_main
from src.trade_rules import (
    FAIL,
    PASS,
    SKIPPED,
    WARN,
    TradeInput,
    check_trade,
    expected_value,
    fake_winner_odds,
    format_report,
    kelly_fraction,
    price_impact,
    recovery_gain,
    required_t,
    t_stat,
    volatility_tax,
)


def by_rule(report, n):
    return next(r for r in report.results if r.rule == n)


class TestEquations:
    def test_ev(self):
        assert expected_value(0.5, 2, 1) == pytest.approx(0.5)
        assert expected_value(0.3, 1, 1) == pytest.approx(-0.4)

    def test_kelly(self):
        assert kelly_fraction(0.55, 2) == pytest.approx(0.55 - 0.45 / 2)
        with pytest.raises(ValueError):
            kelly_fraction(0.5, 0)

    def test_vol_tax(self):
        assert volatility_tax(0.10, 0.40) == pytest.approx(0.10 - 0.08)

    def test_t_stat(self):
        assert t_stat(0.1, 400) == pytest.approx(2.0)

    def test_fake_winners(self):
        assert fake_winner_odds(1) == pytest.approx(0.05)
        assert fake_winner_odds(20) == pytest.approx(1 - 0.95**20)

    def test_required_t(self):
        assert required_t(1) == 2.0
        assert required_t(20) > 3.0

    def test_impact(self):
        assert price_impact(0.02, 10_000, 1_000_000) == pytest.approx(0.002)

    def test_recovery(self):
        assert recovery_gain(0.5) == pytest.approx(1.0)
        assert recovery_gain(0.2) == pytest.approx(0.25)
        with pytest.raises(ValueError):
            recovery_gain(1.0)


class TestCheckTrade:
    def test_minimal_take(self):
        r = check_trade(TradeInput(p=0.5, win=2, loss=1))
        assert r.verdict == "TAKE"
        assert by_rule(r, 1).status == PASS
        assert by_rule(r, 4).status == SKIPPED
        assert [x.rule for x in r.results] == list(range(1, 8))

    def test_negative_ev_skips(self):
        r = check_trade(TradeInput(p=0.3, win=1, loss=1))
        assert r.verdict == "SKIP"
        assert by_rule(r, 1).status == FAIL
        assert by_rule(r, 2).status == FAIL

    def test_oversized_risk_fails(self):
        # half Kelly for p=.5, b=2 is 12.5%; risking 20% is too much
        r = check_trade(
            TradeInput(p=0.5, win=2, loss=1, account_size=10_000, risk_amount=2_000)
        )
        assert r.suggested_risk == pytest.approx(1_250)
        assert by_rule(r, 2).status == FAIL
        assert r.verdict == "SKIP"

    def test_vol_cut(self):
        r = check_trade(
            TradeInput(
                p=0.5, win=2, loss=1, account_size=10_000, mean_return=0.05, sigma=0.25
            )
        )
        assert by_rule(r, 3).status == WARN
        assert r.suggested_risk_fraction < 0.125

    def test_vol_kills_growth(self):
        r = check_trade(TradeInput(p=0.5, win=2, loss=1, mean_return=0.02, sigma=0.3))
        assert by_rule(r, 3).status == FAIL
        assert r.verdict == "SKIP"

    def test_t_with_many_ideas(self):
        # t = 2.5 passes alone but not after 20 ideas
        alone = check_trade(
            TradeInput(p=0.5, win=2, loss=1, sharpe=0.125, n_periods=400)
        )
        many = check_trade(
            TradeInput(
                p=0.5, win=2, loss=1, sharpe=0.125, n_periods=400, ideas_tested=20
            )
        )
        assert by_rule(alone, 4).status == PASS
        assert by_rule(many, 4).status == FAIL
        assert by_rule(many, 5).status == WARN

    def test_backtest_returns(self):
        rets = [0.01, -0.005] * 200
        r = check_trade(TradeInput(p=0.5, win=2, loss=1, backtest_returns=rets))
        assert by_rule(r, 4).values["n"] == 400

    def test_impact_slice_and_wipeout(self):
        r = check_trade(
            TradeInput(
                p=0.51,
                win=1,
                loss=1,
                risk_amount=100,
                daily_sigma=0.03,
                order_shares=50_000,
                avg_daily_volume=1_000_000,
                position_value=500_000,
            )
        )
        six = by_rule(r, 6)
        assert "Slice" in six.detail
        assert six.status == FAIL

    def test_drawdown_stop(self):
        r = check_trade(
            TradeInput(p=0.5, win=2, loss=1, current_drawdown=0.25, max_drawdown=0.2)
        )
        assert by_rule(r, 7).status == FAIL

    def test_drawdown_after_loss(self):
        r = check_trade(
            TradeInput(
                p=0.5,
                win=2,
                loss=1,
                account_size=10_000,
                risk_amount=1_000,
                current_drawdown=0.15,
                max_drawdown=0.2,
            )
        )
        seven = by_rule(r, 7)
        assert seven.values["drawdown_if_loss"] == pytest.approx(0.235)
        assert seven.status == FAIL

    def test_bad_inputs(self):
        with pytest.raises(ValueError):
            check_trade(TradeInput(p=55, win=1, loss=1))
        with pytest.raises(ValueError):
            check_trade(TradeInput(p=0.5, win=1, loss=-1))

    def test_format(self):
        text = format_report(check_trade(TradeInput(p=0.3, win=1, loss=1)))
        assert text.startswith("VERDICT: SKIP")
        assert "not financial advice" in text


def test_cli(capsys):
    code = cli_main(
        [
            "--p",
            "0.55",
            "--win",
            "300",
            "--loss",
            "150",
            "--account",
            "50000",
            "--risk",
            "1000",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "VERDICT: TAKE" in out
