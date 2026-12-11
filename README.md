# Finviz MCP Server

**English** | [日本語](README_ja.md)

A Model Context Protocol (MCP) server that provides comprehensive stock screening and fundamental analysis capabilities using Finviz data.

## Features

### Stock Screening Tools
- **Earnings Screener**: Find stocks with upcoming earnings announcements
- **Volume Surge Screener**: Detect stocks with unusual volume and price movements
- **Trend Analysis**: Identify uptrend and momentum stocks
- **RS Line + Base Scanner**: Flag stocks whose Relative Strength line (price ÷ S&P 500) is at a 52-week high while they build a tight base below a pivot
- **Dividend Growth Screener**: Find dividend-paying stocks with growth potential
- **ETF Screener**: Screen exchange-traded funds
- **Premarket/Afterhours Earnings**: Track earnings reactions in extended hours

### Fundamental Analysis
- Individual stock fundamental data retrieval
- Multiple stock comparison
- Sector and industry performance analysis
- News and sentiment tracking

### Technical Analysis
- RSI, Beta, and volatility metrics
- Moving average analysis (SMA 20/50/200)
    - **NEW:** `get_moving_average_position` – see how far price sits above/below the 20-, 50-, and 200-day SMAs in a single call
- Relative volume analysis
- 52-week high/low tracking

## 📄 SEC Filing Features

17. **SEC Filing List Retrieval**
    ```python
    # All AAPL filings (past 30 days)
    finviz_get_sec_filings(ticker="AAPL", days_back=30)
    
    # Major forms only (10-K, 10-Q, 8-K, etc.)
    finviz_get_major_sec_filings(ticker="AAPL", days_back=90)
    
    # Insider trading related (Form 3, 4, 5, etc.)
    finviz_get_insider_sec_filings(ticker="AAPL", days_back=30)
    ```

## Installation

### Prerequisites
- Python 3.11 or higher
- **Finviz Elite Subscription** (required for all Finviz tools)
- Finviz Elite API key (required for all Finviz tools)

> **Important**: This MCP server requires a Finviz Elite subscription to access comprehensive screening and data features. For more details about Finviz Elite and subscription options, visit: https://elite.finviz.com/elite.ashx

### Setup

1. **Clone and setup the project:**
```bash
# Clone the repository
git clone <repository-url>
cd finviz-mcp-server

# Create virtual environment with Python 3.11
python3.11 -m venv venv

# Activate virtual environment
source venv/bin/activate  # On macOS/Linux
# or
venv\\Scripts\\activate     # On Windows

# Install the package in development mode
pip install -e .
```

2. **Configure environment variables:**
```bash
# Copy the example environment file
cp .env.example .env

# Edit .env file and add your Finviz API key
FINVIZ_API_KEY=your_actual_api_key_here
```

3. **Test the installation:**
```bash
# Test if the server starts correctly (press Ctrl+C to stop)
finviz-mcp-server

# You should see the server starting in stdio mode
```

## Configuration

The server can be configured using environment variables:

- `FINVIZ_API_KEY`: Your Finviz Elite API key (required for all Finviz tools)
- `MCP_SERVER_PORT`: Server port (default: 8080)
- `LOG_LEVEL`: Logging level (default: INFO)
- `RATE_LIMIT_REQUESTS_PER_MINUTE`: Rate limiting (default: 100)
- `EDGAR_USER_AGENT`: Required only for the EDGAR API tools (`get_edgar_filing_content`,
  `get_multiple_edgar_filing_contents`, `get_edgar_company_filings`,
  `get_edgar_company_facts`, `get_edgar_company_concept`). SEC requires a non-empty
  User-Agent header on every request — set this to something like
  `"Your Name your.email@example.com"`. The Finviz SEC listing tools
  (`get_sec_filings`, `get_major_sec_filings`, `get_insider_sec_filings`,
  `get_sec_filing_summary`) do **not** require this variable.

> **Note**: All Finviz tools require `FINVIZ_API_KEY` and an active Finviz Elite subscription, including screeners, fundamentals, news, sector performance, and Finviz SEC listings. Only the EDGAR API tools can be used without a Finviz key; they require `EDGAR_USER_AGENT`. The server can start without a Finviz key, but Finviz calls return an explicit authentication error.

## Usage

### Running the MCP Server

The server runs as a stdio-based MCP server:

```bash
# Make sure virtual environment is activated
source venv/bin/activate

# Run the server
finviz-mcp-server
```

### Integration with Claude Desktop

Add the server to your Claude Desktop MCP configuration (`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS):

```json
{
  "mcpServers": {
    "finviz": {
      "command": "/path/to/your/project/venv/bin/finviz-mcp-server",
      "args": [],
      "cwd": "/path/to/your/project/finviz-mcp-server",
      "env": {
        "FINVIZ_API_KEY": "your_api_key_here",
        "LOG_LEVEL": "INFO",
        "RATE_LIMIT_REQUESTS_PER_MINUTE": "100"
      }
    }
  }
}
```

**Important Configuration Notes:**
- Replace `/path/to/your/project/` with your actual project path
- Use the absolute path to the `finviz-mcp-server` executable in your virtual environment
- Set the `cwd` (current working directory) to your project root
- Replace `your_api_key_here` with your actual Finviz API key

**Alternative: Using .env file**
If you prefer to use a `.env` file (recommended for security):

```json
{
  "mcpServers": {
    "finviz": {
      "command": "/path/to/your/project/venv/bin/finviz-mcp-server",
      "args": [],
      "cwd": "/path/to/your/project/finviz-mcp-server"
    }
  }
}
```

Make sure your `.env` file contains all required environment variables.

### Docker

Build and run the server in a Docker container with SSE transport:

```bash
# Build the image
docker build -t finviz-mcp-server .

# Local-only Docker exposure (recommended): bind localhost on the host
# while letting the container listen on all interfaces internally.
docker run -d -p 127.0.0.1:8000:8000 \
  -e MCP_TRANSPORT=sse \
  -e MCP_HOST=0.0.0.0 \
  -e MCP_PORT=8000 \
  -e FINVIZ_API_KEY=your_key \
  finviz-mcp-server
```

Or with Docker Compose:

```yaml
services:
  finviz-mcp:
    build: .
    ports:
      # Bind to localhost only on the host. Drop the "127.0.0.1:" prefix
      # only if you intentionally want public exposure — and read the
      # security note below first.
      - "127.0.0.1:8000:8000"
    environment:
      - MCP_TRANSPORT=sse
      - MCP_HOST=0.0.0.0
      - MCP_PORT=8000
      - FINVIZ_API_KEY=${FINVIZ_API_KEY}
    restart: unless-stopped
```

**Environment Variables for Docker:**
- `MCP_TRANSPORT`: Transport mode (`stdio`, `sse`, or `streamable-http`)
- `MCP_HOST`: Host to bind **inside the container** (`0.0.0.0` is correct
  here so Docker can publish the port; restrict exposure on the host side
  via `-p 127.0.0.1:8000:8000` instead)
- `MCP_PORT`: Port to listen on (default: `8000`)

> **Security note**: When you run the server **directly on the host**
> (without Docker), `MCP_HOST` defaults to `127.0.0.1` (loopback). Set
> `MCP_HOST=0.0.0.0` only if you have a deliberate reason — public exposure
> requires DNS-rebinding protection at the application layer, which is
> tracked as Finding #6 in `reviews/REVIEW_TRACKING.md`.

### MCP Tools

#### Earnings Screener
```python
# Find stocks with earnings today after market close
earnings_screener(
    earnings_date="today_after",
    market_cap="large",
    min_price=10,
    min_volume=1000000,
    sectors=["Technology", "Healthcare"]
)
```

#### Volume Surge Screener
```python
# Find stocks with high volume and price increases
volume_surge_screener(
    market_cap="smallover",
    min_price=10,
    min_relative_volume=1.5,
    min_price_change=2.0,
    sma_filter="above_sma200"
)
```

#### Stock Fundamentals
```python
# Get fundamental data for a single stock
get_stock_fundamentals(
    ticker="AAPL",
    data_fields=["pe_ratio", "eps", "dividend_yield", "market_cap"]
)

# Get fundamental data for multiple stocks
get_multiple_stocks_fundamentals(
    tickers=["AAPL", "MSFT", "GOOGL"],
    data_fields=["pe_ratio", "eps", "market_cap"]
)
```

## Advanced Screening Examples

### Earnings-Based Strategies

#### Premarket Earnings Momentum
```python
earnings_premarket_screener(
    earnings_timing="today_before",
    market_cap="large",
    min_price=25,
    min_price_change=2.0,
    include_premarket_data=True
)
```

#### Afterhours Earnings Reactions
```python
earnings_afterhours_screener(
    earnings_timing="today_after",
    min_afterhours_change=5.0,
    market_cap="mid",
    include_afterhours_data=True
)
```



### Technical Analysis Strategies

#### Trend Reversal Candidates
```python
trend_reversion_screener(
    market_cap="large",
    eps_growth_qoq=10.0,
    rsi_max=30,
    sectors=["Technology", "Healthcare"]
)
```

#### Strong Uptrend Stocks
```python
uptrend_screener(
    trend_type="strong_uptrend",
    sma_period="20",
    relative_volume=2.0,
    price_change=5.0
)
```

#### RS Line 52-Week High + Base (pre-breakout)
```python
# Default universe: liquid stocks 0-10% below the 52-week high in a Stage 2 uptrend
rs_line_base_scanner()

# Check your own watchlist, requiring volume to dry up too
rs_line_base_scanner(tickers="NVDA,ANET,CELH", require_volume_dry_up=True)
```

Finviz has no RS line filter, so the tool screens a candidate universe with
Finviz filters, then downloads each candidate's daily history
(`quote_export.ashx`) and compares it with SPY. A signal needs all of:

| Rule | Default |
|------|---------|
| RS line (close ÷ SPY close) at its 252-session high | within the last 5 sessions |
| Uptrend | close > SMA50 > SMA200, SMA200 rising over 21 sessions |
| Base length, from the left-side high (pivot) | 25-65 sessions |
| Base depth, pivot to lowest low | ≤ 25% |
| Close vs pivot | ≤ 5% below, ≤ 3% above (fresh breakout) |
| Volatility contraction | last third of the base tighter than the first; last 10 sessions' range ≤ 10% |
| Volume dry-up (optional) | 10-day avg ≤ 0.9× 50-day avg |

Hits where price has not yet made its own 52-week high are tagged
**RS leads price**, the classic early tell. Stocks that fail one rule are
listed as near misses. Each candidate costs one Finviz request (~1 s), so
the default 50 candidates take about a minute. Requires Finviz Elite.

#### Daily list: RS line new high + named base at a buy point
```bash
PYTHONPATH=. python3 scripts/rs_base_daily.py --out reports/rs_base
```

`scripts/rs_base_daily.py` builds an end-of-day list for the whole market
(about 7 minutes). A stock is listed when its RS line closed at a 52-week
high within the last 5 sessions **and** `src/finviz_client/base_patterns.py`
finds a base on the daily or weekly chart:

| Base | Rule | Pivot |
|------|------|-------|
| Flat base | ≥ 5 weeks, ≤ 15% deep | left-side high |
| Cup with handle | ≥ 7 weeks, ≤ 35% deep, low in the middle, right side back within 10% of the left high, then a 1-5 week handle ≤ 12% deep in the upper half | handle high |
| Cup (no handle) | as above, right side just recovered | left-side high |
| Double bottom | ≥ 7 weeks, second low within +2%/-8% of the first, middle peak recovers ≥ 40% of the depth | middle peak |

Each base needs a 20%+ advance into its left-side high. A **breakout** is a
close above the pivot in the last 5 sessions (or this week on the weekly
chart) with the close now 0-5% above it, reported with the breakout bar's
volume against its 50-day (or 10-week) average. **Building** means still in
the base within 5% below the pivot. The universe is liquid stocks above the
200-day average, within 35% of the 52-week high, not trailing SPY by more
than 3 points over 3 and 6 months. Output is Markdown, plus JSON with `--out`.

### Value Investment Strategies

#### Dividend Growth
```python
dividend_growth_screener(
    min_dividend_yield=2.0,
    max_dividend_yield=6.0,
    min_dividend_growth=5.0,
    min_roe=15.0
)
```

## Data Models

### StockData
Comprehensive stock information including:
- Basic info (ticker, company, sector, industry)
- Price and volume data
- Technical indicators (RSI, Beta, moving averages)
- Fundamental metrics (P/E, EPS, dividend yield)
- Earnings data (surprises, estimates, growth rates)
- Performance metrics (1w, 1m, YTD)

### Screening Results
Structured results with:
- Query parameters used
- List of matching stocks
- Total count and execution time
- Formatted output for easy reading

## Error Handling

The server includes comprehensive error handling:
- Input validation for all parameters
- Rate limiting protection
- Network error recovery with retries
- Detailed error messages and logging

## Rate Limiting

To respect Finviz's servers:
- Default 1-second delay between requests
- Configurable rate limiting
- Automatic retry with exponential backoff
- Finviz Elite API key required for export access

## Logging

Configurable logging levels:
- DEBUG: Detailed request/response information
- INFO: General operation information (default)
- WARNING: Non-critical issues
- ERROR: Critical errors

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Add tests if applicable
5. Submit a pull request

## License

This project is licensed under the MIT License - see the LICENSE file for details.

## Disclaimer

This tool is for educational and research purposes only. Always conduct your own research before making investment decisions. The authors are not responsible for any financial losses incurred using this software.

**Finviz Elite Requirement**: All Finviz tools in this MCP server require a Finviz Elite subscription and API key; free Finviz accounts cannot access these export endpoints. Subscribe to Finviz Elite at https://elite.finviz.com/elite.ashx

## Support

For issues and feature requests, please use the GitHub issue tracker.

## Support the Project

If you find this project helpful, consider supporting its development:

[![Buy Me A Coffee](https://img.shields.io/badge/Buy_Me_A_Coffee-Support_Development-orange?style=for-the-badge&logo=buy-me-a-coffee)](https://coff.ee/tradermonty)

## Changelog

### v1.0.0
- Initial release
- Basic screening tools implementation
- Fundamental data retrieval
- MCP server integration
- Comprehensive error handling and validation
`scripts/rs_base_alerts.py` watches the latest list intraday with live Finviz
Elite quotes and prints an alert (once per ticker per day) when a name moves
above its pivot into the 0-5% buy zone, with relative volume and whether the
live RS line is at a new high, or runs past the buy zone. It prints nothing
when nothing new triggered.
