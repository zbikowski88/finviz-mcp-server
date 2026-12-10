"""Offline tests for the RS line 52-week high + base scanner."""

import csv
import io
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd
import pytest
import requests

from src.finviz_client.base import FinvizClient, FinvizDataError
from src.finviz_client.rs_base import (
    RSBaseParams,
    analyze_rs_base,
    compute_rs_line,
    format_scan,
    parse_price_history,
    run_scan,
)

N = 300
BASE = 45  # sessions in the synthetic base


def _frame(close, volume=None, spread=0.006):
    close = np.asarray(close, dtype=float)
    dates = pd.bdate_range(end="2026-12-10", periods=len(close))
    vol = np.full(len(close), 1_000_000.0) if volume is None else volume
    return pd.DataFrame(
        {
            "open": close,
            "high": close * (1 + spread),
            "low": close * (1 - spread),
            "close": close,
            "volume": vol,
        },
        index=dates,
    )


def _base_stock(depths=(0.12, 0.07, 0.03), end_pct=0.97, dry_volume=True):
    """Uptrend to a 100 pivot, then a base whose pullbacks shrink."""
    advance = np.linspace(55, 100, N - BASE)
    seg = BASE // 3
    base = []
    level = 100.0
    for i, depth in enumerate(depths):
        low = 100 * (1 - depth)
        top = 100 * (1 - depth / 3) if i < 2 else 100 * end_pct
        half = seg // 2
        base += list(np.linspace(level, low, half)) + list(
            np.linspace(low, top, seg - half)
        )
        level = top
    base = base[: BASE - 1] + [100 * end_pct]
    close = np.concatenate([advance, base])
    volume = np.full(N, 1_000_000.0)
    if dry_volume:
        volume[-10:] = 600_000.0
    return _frame(close, volume)


def _bench(drop_in_base=0.06):
    """Benchmark rising slowly, then sagging during the stock's base."""
    up = np.linspace(400, 480, N - BASE)
    down = np.linspace(480, 480 * (1 - drop_in_base), BASE)
    return _frame(np.concatenate([up, down]))


def test_textbook_base_with_rs_high_passes():
    result = analyze_rs_base("SYN", _base_stock(), _bench())
    assert result.failed_rules == []
    assert result.passed
    assert result.rs_at_52w_high and result.rs_days_since_high == 0
    assert result.rs_leads_price  # price is still below its own high
    assert result.contracting
    assert result.base_depth_pct < 15
    assert -5 < result.pivot_distance_pct < 0
    assert result.volume_ratio < 0.9
    assert result.status.startswith("in base")


def test_rs_line_not_at_high_fails():
    # Benchmark rallies harder than the stock during the base.
    result = analyze_rs_base("SYN", _base_stock(), _bench(drop_in_base=-0.10))
    assert not result.passed
    assert "rs_high" in result.failed_codes


def test_deep_base_fails():
    result = analyze_rs_base("SYN", _base_stock(depths=(0.40, 0.2, 0.05)), _bench())
    assert "base_depth" in result.failed_codes


def test_widening_ranges_fail_contraction():
    result = analyze_rs_base("SYN", _base_stock(depths=(0.04, 0.08, 0.14)), _bench())
    assert "contraction" in result.failed_codes
    relaxed = analyze_rs_base(
        "SYN",
        _base_stock(depths=(0.04, 0.08, 0.14)),
        _bench(drop_in_base=0.2),
        RSBaseParams(require_contraction=False, max_pivot_distance_pct=20),
    )
    assert "contraction" not in relaxed.failed_codes


def test_stock_at_new_highs_without_base_fails():
    close = np.linspace(50, 120, N)
    result = analyze_rs_base("RUN", _frame(close), _bench())
    assert "base_length" in result.failed_codes


def test_breakout_above_pivot_is_flagged():
    stock = _base_stock(end_pct=1.02)
    stock.iloc[-1, stock.columns.get_loc("volume")] = 2_500_000
    result = analyze_rs_base("BRK", stock, _bench())
    assert result.passed, result.failed_rules
    assert result.status.startswith("breaking out")
    assert result.breakout_volume_ratio > 2


def test_volume_dry_up_rule_is_optional():
    stock = _base_stock(dry_volume=False)
    assert analyze_rs_base("SYN", stock, _bench()).passed
    strict = analyze_rs_base(
        "SYN", stock, _bench(), RSBaseParams(require_volume_dry_up=True)
    )
    assert strict.failed_codes == ["volume"]


def test_short_history_fails_cleanly():
    result = analyze_rs_base("IPO", _base_stock().iloc[-40:], _bench())
    assert result.failed_codes == ["history"]


def test_rs_line_is_ratio_on_shared_dates():
    a = pd.Series(
        [10.0, 20.0, 30.0],
        index=pd.to_datetime(["2026-01-02", "2026-01-05", "2026-01-06"]),
    )
    b = pd.Series([5.0, 10.0], index=pd.to_datetime(["2026-01-02", "2026-01-06"]))
    rs = compute_rs_line(a, b)
    assert list(rs) == [2.0, 3.0]


def test_parse_price_history_sorts_and_cleans():
    raw = pd.DataFrame(
        {
            "Date": ["01/05/2026", "01/02/2026", "bad"],
            "Open": [1, 1, 1],
            "High": [2, 2, 2],
            "Low": [0.5, 0.5, 0.5],
            "Close": [1.5, 1.2, 1.0],
            "Volume": ["1,000", "2,000", "3"],
        }
    )
    frame = parse_price_history(raw)
    assert list(frame["close"]) == [1.2, 1.5]
    assert frame["volume"].iloc[0] == 2000


def test_run_scan_collects_hits_misses_and_errors():
    data = {
        "SPY": _bench(),
        "GOOD": _base_stock(),
        "DEEP": _base_stock(depths=(0.30, 0.15, 0.04)),
    }

    def fetch(ticker):
        if ticker == "BAD":
            raise FinvizDataError("No price history returned for BAD")
        return data[ticker]

    scan = run_scan(["GOOD", "DEEP", "BAD", "SPY"], fetch)
    assert [r.ticker for r in scan.hits] == ["GOOD"]
    assert [r.ticker for r in scan.near_misses] == ["DEEP"]
    assert scan.fail_counts == {"base_depth": 1}
    assert "BAD" in scan.errors
    text = format_scan(scan)
    assert "GOOD [RS leads price]" in text
    assert "Near misses" in text and "DEEP" in text


def _csv_response(frame):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Date", "Open", "High", "Low", "Close", "Volume"])
    for date, row in frame.iterrows():
        writer.writerow(
            [
                date.strftime("%m/%d/%Y"),
                row.open,
                row.high,
                row.low,
                row.close,
                int(row.volume),
            ]
        )
    response = requests.Response()
    response.status_code = 200
    response._content = out.getvalue().encode()
    response.encoding = "utf-8"
    return response


@pytest.fixture
def client(monkeypatch):
    client = FinvizClient(api_key="synthetic-key")
    client.rate_limit_delay = 0
    return client


def test_get_price_history_uses_quote_export(client):
    client.session.get = Mock(return_value=_csv_response(_bench()))
    frame = client.get_price_history("spy")
    url = client.session.get.call_args.args[0]
    params = client.session.get.call_args.kwargs["params"]
    assert url == client.QUOTE_EXPORT_URL
    assert params["t"] == "SPY" and params["p"] == "d"
    assert len(frame) == N and frame.index.is_monotonic_increasing


def test_get_price_history_empty_raises(client):
    response = requests.Response()
    response.status_code = 200
    response._content = b""
    client.session.get = Mock(return_value=response)
    with pytest.raises(FinvizDataError):
        client.get_price_history("SPY")


def test_tool_with_explicit_tickers():
    from src import server

    data = {"SPY": _bench(), "GOOD": _base_stock()}
    with (
        patch.object(server.finviz_client, "get_price_history", side_effect=data.get),
        patch.object(server.finviz_client, "screen_stocks_raw") as screen,
    ):
        out = server.rs_line_base_scanner(tickers="good")
    screen.assert_not_called()
    assert "Signals: 1" in out[0].text and "GOOD" in out[0].text


def test_tool_screens_default_universe():
    from src import server

    data = {"SPY": _bench(), "GOOD": _base_stock()}
    stock = Mock(ticker="GOOD")
    with (
        patch.object(server.finviz_client, "get_price_history", side_effect=data.get),
        patch.object(
            server.finviz_client, "screen_stocks_raw", return_value=[stock]
        ) as screen,
    ):
        out = server.rs_line_base_scanner(max_candidates=10)
    kwargs = screen.call_args.kwargs
    assert "ta_highlow52w_b0to10h" in kwargs["filters"]
    assert kwargs["max_results"] == 10
    assert "GOOD" in out[0].text


def test_tool_rejects_bad_input():
    from src import server

    with pytest.raises(ValueError):
        server.rs_line_base_scanner(tickers="GOOD", max_candidates=0)
    with pytest.raises(ValueError):
        server.rs_line_base_scanner(tickers="not a ticker!")
