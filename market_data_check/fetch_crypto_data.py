"""
fetch_crypto_data.py  --  READ-ONLY Alpaca crypto market-data fetch.

What it does
    1. Gets the latest quote for BTC/USD and ETH/USD.
    2. Gets 1-minute bars for each symbol (latest 20 by default).
    3. Prints readable tables and saves them to data/quotes.csv and data/bars.csv.

What it never does
    It only uses the *market data* client (CryptoHistoricalDataClient).
    There is no trading client in this file, so it cannot place, change,
    cancel or close an order.

Run examples (from the project folder, with your virtual environment active)
    python fetch_crypto_data.py
    python fetch_crypto_data.py --replay-mcp     # re-fetch the exact window the MCP test used
"""

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from alpaca.common.enums import Sort
from alpaca.common.exceptions import APIError
from alpaca.data.enums import CryptoFeed
from alpaca.data.historical import CryptoHistoricalDataClient
from alpaca.data.requests import CryptoBarsRequest, CryptoLatestQuoteRequest
from alpaca.data.timeframe import TimeFrame

# ---- Settings (constants are written in CAPITAL_LETTERS by convention) ----
SYMBOLS = ["BTC/USD", "ETH/USD"]
NUM_BARS = 20
FEED = CryptoFeed.US          # the SDK's name for the "us" location the MCP test used
LOOKBACK_HOURS = 2            # how far back we search when asking for "the latest N bars"
DATA_DIR = Path("data")

# The exact window the MCP test returned (first bar 15:27, last bar 15:46, UTC).
MCP_WINDOW_START = datetime(2026, 11, 23, 15, 27, tzinfo=timezone.utc)
MCP_WINDOW_END = datetime(2026, 11, 23, 15, 46, tzinfo=timezone.utc)


def make_client():
    """Create the market-data client. Returns (client, is_authenticated).

    Crypto market data works without keys, but keys raise your rate limit.
    Keys are read from environment variables, never typed into the code.
    Alpaca's standard variable names are APCA_API_KEY_ID and APCA_API_SECRET_KEY.
    """
    key = os.environ.get("APCA_API_KEY_ID")
    secret = os.environ.get("APCA_API_SECRET_KEY")
    if key and secret:
        return CryptoHistoricalDataClient(api_key=key, secret_key=secret), True
    if key or secret:
        print("WARNING: only one of APCA_API_KEY_ID / APCA_API_SECRET_KEY is set; "
              "continuing WITHOUT keys.")
    return CryptoHistoricalDataClient(), False


def quotes_to_frame(quotes, fetched_at):
    """Turn the SDK's {symbol: Quote} dictionary into a pandas table (DataFrame)."""
    rows = []
    for symbol, q in quotes.items():
        spread = q.ask_price - q.bid_price
        mid = (q.ask_price + q.bid_price) / 2
        rows.append({
            "symbol": symbol,
            "quote_time_utc": q.timestamp.isoformat(),
            "bid_price": q.bid_price,
            "bid_size": q.bid_size,
            "ask_price": q.ask_price,
            "ask_size": q.ask_size,
            "spread": spread,
            "spread_pct": spread / mid * 100,
            "fetched_at_utc": fetched_at.isoformat(),
        })
    return pd.DataFrame(rows)


def bars_to_frame(bar_set, symbol):
    """Turn one symbol's bars from a BarSet into a tidy DataFrame, oldest first."""
    if symbol not in bar_set.data or len(bar_set.data[symbol]) == 0:
        return pd.DataFrame()
    df = bar_set.df.loc[symbol].reset_index()       # .df is indexed by (symbol, timestamp)
    df = df.sort_values("timestamp").reset_index(drop=True)
    df.insert(0, "symbol", symbol)
    df["timestamp"] = df["timestamp"].map(lambda t: t.isoformat())   # e.g. 2026-11-23T15:46:00+00:00
    return df[["symbol", "timestamp", "open", "high", "low", "close",
               "volume", "trade_count", "vwap"]]


def fetch_bars(client, symbol, start=None, end=None):
    """Ask Alpaca for 1-minute bars for ONE symbol.

    Why one symbol per request? Alpaca's `limit` counts data points across all
    symbols together, so a combined request can return an uneven split.

    Latest mode (start is None): newest NUM_BARS bars (sort=DESC, limit=NUM_BARS).
    Replay mode  (start given):  every bar between start and end.
    """
    if start is None:
        request = CryptoBarsRequest(
            symbol_or_symbols=symbol,
            timeframe=TimeFrame.Minute,
            start=datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS),
            sort=Sort.DESC,
            limit=NUM_BARS,
        )
    else:
        request = CryptoBarsRequest(
            symbol_or_symbols=symbol,
            timeframe=TimeFrame.Minute,
            start=start,
            end=end,
            sort=Sort.ASC,
        )
    return bars_to_frame(client.get_crypto_bars(request, feed=FEED), symbol)


def main():
    parser = argparse.ArgumentParser(description="Read-only Alpaca crypto data check.")
    parser.add_argument("--replay-mcp", action="store_true",
                        help="fetch the exact 15:27-15:46 UTC window the MCP test returned")
    args = parser.parse_args()

    client, authenticated = make_client()
    print(f"Feed: {FEED.value} | Authenticated: {'yes' if authenticated else 'no (keys not required)'}")

    try:
        fetched_at = datetime.now(timezone.utc)
        quotes = client.get_crypto_latest_quote(
            CryptoLatestQuoteRequest(symbol_or_symbols=SYMBOLS), feed=FEED)
        quote_df = quotes_to_frame(quotes, fetched_at)

        start, end = (MCP_WINDOW_START, MCP_WINDOW_END) if args.replay_mcp else (None, None)
        bar_frames = [fetch_bars(client, s, start, end) for s in SYMBOLS]
    except APIError as err:
        # APIError carries Alpaca's message and HTTP status code, never your keys.
        print(f"\nAlpaca API error (HTTP {err.status_code}): {err}")
        print("Common causes: 401 = wrong/missing keys, 403 = no permission for this data, "
              "429 = too many requests (wait a minute), 400 = bad request parameters.")
        sys.exit(1)
    except Exception as err:   # network problems, DNS, timeouts ...
        print(f"\nCould not reach Alpaca ({type(err).__name__}): {err}")
        print("Check your internet connection, VPN or firewall, then try again.")
        sys.exit(1)

    bars_df = pd.concat(bar_frames, ignore_index=True)

    print(f"\n=== Latest quotes (fetched {fetched_at.isoformat()}) ===")
    print(quote_df.to_string(index=False))
    for symbol in SYMBOLS:
        part = bars_df[bars_df["symbol"] == symbol]
        print(f"\n=== {symbol} 1-minute bars ({len(part)} bars, times are UTC) ===")
        print(part.drop(columns="symbol").to_string(index=False))

    DATA_DIR.mkdir(exist_ok=True)
    quote_df.to_csv(DATA_DIR / "quotes.csv", index=False)
    bars_df.to_csv(DATA_DIR / "bars.csv", index=False)
    print(f"\nSaved {DATA_DIR / 'quotes.csv'} and {DATA_DIR / 'bars.csv'}")
    print("Next: python validate_crypto_data.py")


if __name__ == "__main__":
    main()
