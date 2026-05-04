"""Layer 1: Data acquisition via OKX MCP tools."""

from utils.mcp_client import get_client, extract_data
from utils.logger import log
import config


def fetch_ohlcv(symbol: str, timeframe: str, limit: int = 200) -> list:
    """Fetch OHLCV candles via MCP. Returns list of [ts, o, h, l, c, vol]."""
    client = get_client()
    try:
        wrapper = client.call_tool("market_get_candles", {
            "instId": symbol,
            "bar": timeframe,
            "limit": limit,
        })
        data = extract_data(wrapper)
        if isinstance(data, list):
            return data
        return []
    except Exception as e:
        log.error(f"Failed to fetch candles {symbol} {timeframe}: {e}")
        return []


def fetch_ticker(symbol: str) -> dict | None:
    """Fetch current ticker."""
    client = get_client()
    try:
        wrapper = client.call_tool("market_get_ticker", {"instId": symbol})
        data = extract_data(wrapper)
        if isinstance(data, list) and data:
            return data[0]
        return data
    except Exception as e:
        log.error(f"Failed to fetch ticker for {symbol}: {e}")
        return None


def fetch_funding_rate(symbol: str) -> dict | None:
    """Fetch current and next funding rate."""
    client = get_client()
    try:
        wrapper = client.call_tool("market_get_funding_rate", {"instId": symbol})
        data = extract_data(wrapper)
        if isinstance(data, list) and data:
            return data[0]
        return data
    except Exception as e:
        log.error(f"Failed to fetch funding rate for {symbol}: {e}")
        return None


def fetch_open_interest(symbol: str) -> dict | None:
    """Fetch open interest."""
    client = get_client()
    try:
        wrapper = client.call_tool("market_get_open_interest", {
            "instType": "SWAP",
            "instId": symbol,
        })
        data = extract_data(wrapper)
        if isinstance(data, list) and data:
            return data[0]
        return data
    except Exception as e:
        log.error(f"Failed to fetch OI for {symbol}: {e}")
        return None


def screen_oi_change(instType: str = "SWAP", bar: str = "1H",
                     limit: int = 30, minOiUsd: str = "10000000") -> list:
    """Screen SWAP instruments by open interest change. Returns list of dicts."""
    client = get_client()
    try:
        wrapper = client.call_tool("market_filter_oi_change", {
            "instType": instType,
            "bar": bar,
            "limit": limit,
            "minOiUsd": minOiUsd,
        })
        data = extract_data(wrapper)
        if isinstance(data, list):
            return data
        return []
    except Exception as e:
        log.error(f"Failed to screen OI change: {e}")
        return []


def screen_by_filter(instType: str = "SWAP", minVolUsd24h: str = "50000000",
                    sortBy: str = "volUsd24h", sortOrder: str = "desc",
                    limit: int = 30) -> list:
    """Screen instruments by volume and other criteria. Returns list of dicts."""
    client = get_client()
    try:
        wrapper = client.call_tool("market_filter", {
            "instType": instType,
            "minVolUsd24h": minVolUsd24h,
            "sortBy": sortBy,
            "sortOrder": sortOrder,
            "limit": limit,
        })
        data = extract_data(wrapper)
        if isinstance(data, list):
            return data
        return []
    except Exception as e:
        log.error(f"Failed to screen by filter: {e}")
        return []


def fetch_balance() -> dict:
    """Fetch account balance."""
    client = get_client()
    try:
        wrapper = client.call_tool("account_get_balance", {})
        data = extract_data(wrapper)
        if isinstance(data, list) and data:
            # Response: [{"details": [{"ccy": "USDT", "availBal": ..., "eq": ..., ...}], ...}]
            result = {}
            for account in data:
                details = account.get("details", [])
                for item in details:
                    ccy = item.get("ccy")
                    if ccy and float(item.get("eq", 0)) > 0:
                        result[ccy] = {
                            "free": float(item.get("availBal", 0)),
                            "total": float(item.get("eq", 0)),
                        }
            return result
        return {"USDT": {"free": 0, "total": 0}}
    except Exception as e:
        log.error(f"Failed to fetch balance: {e}")
        return {"USDT": {"free": 0, "total": 0}}


def fetch_positions() -> list:
    """Fetch open positions."""
    client = get_client()
    try:
        wrapper = client.call_tool("swap_get_positions", {"instType": "SWAP"})
        return extract_data(wrapper) or []
    except Exception as e:
        log.error(f"Failed to fetch positions: {e}")
        return []


def get_indicator(symbol: str, indicator: str, bar: str,
                  params: list | None = None, return_list: bool = False,
                  limit: int = 10) -> dict | None:
    """Fetch technical indicator via MCP.

    Returns the indicator dict, e.g.:
      {"ts": "...", "values": {"14": "47.34"}}  for RSI
      {"ts": "...", "values": {"dif": ..., "dea": ..., "macd": ...}}  for MACD
    """
    client = get_client()
    args: dict = {"instId": symbol, "indicator": indicator, "bar": bar}
    if params:
        args["params"] = params
    if return_list:
        args["returnList"] = True
        args["limit"] = limit

    try:
        wrapper = client.call_tool("market_get_indicator", args)
        data = extract_data(wrapper)
        # data = [{"data": [{"instId": ..., "timeframes": {tf: {"indicators": {NAME: [values]}}}}}]]
        if isinstance(data, list) and data:
            item = data[0]
            if isinstance(item, dict):
                inner = item.get("data", [])
                if isinstance(inner, list) and inner:
                    inst = inner[0]
                    tfs = inst.get("timeframes", {})
                    if bar in tfs:
                        indicators = tfs[bar].get("indicators", {})
                        # Get the indicator values (list for history, single for latest)
                        ind_data = indicators.get(indicator.upper(), [])
                        if ind_data:
                            if return_list:
                                return ind_data  # list of {ts, values}
                            return ind_data[0]  # latest {ts, values}
        return None
    except Exception as e:
        log.error(f"Failed to fetch indicator {indicator} for {symbol}: {e}")
        return None
