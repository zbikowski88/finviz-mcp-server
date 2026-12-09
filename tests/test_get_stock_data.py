"""Offline tests for FinvizClient.get_stock_data snapshot parsing."""

import csv
import io
from unittest.mock import Mock

import pytest
import requests

from src.finviz_client.base import FinvizClient

STOCK_HEADERS = ["Ticker", "Company", "Sector", "Industry", "Country", "Price"]
STOCK_ROW = ["AAPL", "Synthetic Stock", "Technology", "Software", "USA", "100"]
ETF_HEADERS = [
    "Ticker",
    "Company",
    "Price",
    "Security Type",
    "Assets Under Management",
    "Net Expense Ratio",
]
ETF_ROW = ["SPY", "Synthetic Fund", "500", "Exchange Traded Fund", "1000", "0.09%"]
HISTORY_HEADERS = ["Date", "Open", "High", "Low", "Close", "Volume"]


def csv_response(headers, rows=()):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)
    writer.writerows(rows)
    response = requests.Response()
    response.status_code = 200
    response._content = output.getvalue().encode()
    response.encoding = "utf-8"
    return response


@pytest.fixture
def client(monkeypatch):
    client = FinvizClient(api_key="synthetic-key")
    client.rate_limit_delay = 0
    monkeypatch.setattr("src.finviz_client.base.time.sleep", lambda _: None)
    return client


def test_stock_snapshot_uses_screener_export(client):
    client.session.get = Mock(return_value=csv_response(STOCK_HEADERS, [STOCK_ROW]))

    stock = client.get_stock_data(" aapl ")

    assert stock is not None
    assert stock.ticker == "AAPL"
    assert stock.company_name == "Synthetic Stock"
    assert stock.price == 100
    request = client.session.get.call_args
    assert request.args[0] == client.EXPORT_URL
    assert request.args[0] != client.QUOTE_EXPORT_URL
    params = request.kwargs["params"]
    assert params["t"] == "AAPL"
    assert params["type"] == "stocks"
    assert params["c"] == client.SCREENER_COLUMNS
    assert client.session.get.call_count == 1


def test_etf_snapshot_falls_back_to_etf_export(client):
    def get(url, params=None, **kwargs):
        assert url == client.EXPORT_URL
        if params["type"] == "stocks":
            return csv_response(STOCK_HEADERS)
        return csv_response(ETF_HEADERS, [ETF_ROW])

    client.session.get = Mock(side_effect=get)

    stock = client.get_stock_data("SPY")

    assert stock is not None
    assert stock.ticker == "SPY"
    assert stock.price == 500
    assert client.session.get.call_count == 2


def test_unknown_ticker_returns_none(client):
    def get(url, params=None, **kwargs):
        headers = STOCK_HEADERS if params["type"] == "stocks" else ETF_HEADERS
        return csv_response(headers)

    client.session.get = Mock(side_effect=get)
    assert client.get_stock_data("NOPE") is None
    assert client.session.get.call_count == 2


def test_empty_ticker_makes_no_request(client):
    client.session.get = Mock()
    assert client.get_stock_data("  ") is None
    client.session.get.assert_not_called()


def test_price_history_is_never_parsed_as_snapshot(client):
    """quote_export.ashx returns OHLCV history; the old code read its oldest row."""
    history = csv_response(
        HISTORY_HEADERS, [["01/02/2024", "1", "2", "0.5", "1.5", "10"]]
    )
    snapshot = csv_response(STOCK_HEADERS, [STOCK_ROW])

    def get(url, params=None, **kwargs):
        return history if url == client.QUOTE_EXPORT_URL else snapshot

    client.session.get = Mock(side_effect=get)

    stock = client.get_stock_data("AAPL")

    assert stock.ticker == "AAPL"
    assert stock.price == 100
