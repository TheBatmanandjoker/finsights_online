"""Market data from Yahoo Finance through yfinance. Unofficial, so every call can fail.
Functions return partial results or empty values instead of raising."""


def stats_from_closes(closes):
    """Price statistics from about a year of daily closing prices."""
    closes = [float(c) for c in closes if c == c]
    if len(closes) < 50:
        return {}
    out = dict(price=closes[-1], hi52=max(closes), lo52=min(closes), ret1y=(closes[-1] / closes[0] - 1) * 100)
    if len(closes) >= 200:
        out["dma200"] = sum(closes[-200:]) / 200
    return out


def _closes(ticker):
    import yfinance
    return list(yfinance.Ticker(ticker).history(period="1y")["Close"].dropna())


def stock(ticker):
    out = {}
    try:
        out.update(stats_from_closes(_closes(ticker)))
    except Exception:
        pass
    try:
        import yfinance
        t = yfinance.Ticker(ticker)
        if "price" not in out:
            out["price"] = float(t.fast_info["last_price"])
        out["shares_crore"] = float(t.fast_info["shares"]) / 1e7
    except Exception:
        pass
    try:
        import yfinance
        info = yfinance.Ticker(ticker).info
        if info.get("beta"):
            out["beta"] = float(info["beta"])
        if info.get("trailingEps"):
            out["yahoo_eps"] = float(info["trailingEps"])
        out["name"] = info.get("shortName") or ""
    except Exception:
        pass
    return out


def index(symbol):
    try:
        return stats_from_closes(_closes(symbol))
    except Exception:
        return {}


_found = {}  # ticker: (time, row). Only good answers are kept, so fewer requests reach Yahoo


def peer(ticker, tries=3):
    """One competitor's figures. Yahoo sometimes refuses a request for a moment, so try again before giving up."""
    import time
    when, row = _found.get(ticker, (0, None))
    if row and time.time() - when < 3600:
        return dict(row)
    for attempt in range(tries):
        row = _peer(ticker)
        if row["Name"]:
            _found[ticker] = (time.time(), dict(row))
            return row
        if attempt < tries - 1:
            time.sleep(1 + attempt)
    return row


def _peer(ticker):
    row = {"Ticker": ticker, "Name": "", "Price (₹)": None, "P/E": None, "P/B": None, "ROE %": None, "ROA %": None, "Net margin %": None,
           "Debt/Equity": None, "Revenue growth %": None, "Profit growth %": None, "Current ratio": None}
    try:
        import yfinance
        info = yfinance.Ticker(ticker).info
        row["Name"] = info.get("shortName") or ""
        row["Industry"] = info.get("industry") or ""
        row["Price (₹)"] = info.get("currentPrice") or info.get("regularMarketPrice")
        row["P/E"] = info.get("trailingPE")
        row["P/B"] = info.get("priceToBook")

        def pct(key):
            return None if info.get(key) is None else float(info[key]) * 100
        row["ROE %"], row["Net margin %"] = pct("returnOnEquity"), pct("profitMargins")
        row["ROA %"] = pct("returnOnAssets")
        row["Revenue growth %"], row["Profit growth %"] = pct("revenueGrowth"), pct("earningsGrowth")
        if info.get("debtToEquity") is not None:
            row["Debt/Equity"] = float(info["debtToEquity"]) / 100  # Yahoo gives it as a percentage
        row["Current ratio"] = info.get("currentRatio")
    except Exception:
        pass
    return row


def profile(ticker):
    try:
        import yfinance
        info = yfinance.Ticker(ticker).info
        return {"name": info.get("shortName") or "", "industry": info.get("industry") or "",
                "summary": (info.get("longBusinessSummary") or "")[:1500]}
    except Exception:
        return {}
