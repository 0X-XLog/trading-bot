"""Layer 5: Special data - funding rate, OI, orderbook, trade flow, cross-asset correlation via MCP."""

from pipeline import layer1_data
from utils.mcp_client import get_client, extract_data
from utils.logger import log


def analyze_special(symbol: str) -> dict:
    """Gather special data: funding rate, OI, orderbook, trade flow, cross-symbol correlation."""
    result = {}

    # Funding rate
    fr = layer1_data.fetch_funding_rate(symbol)
    if fr:
        current_fr = _safe_float(fr.get("fundingRate"))
        if current_fr is None:
            current_fr = 0.0
        result["funding_rate"] = {
            "current": current_fr,
            "next_rate": _safe_float(fr.get("nextFundingRate")) or 0.0,
            "next_time": fr.get("fundingTime"),
            "annualized_pct": round(current_fr * 3 * 365 * 100, 4),
        }

    # Open interest
    oi = layer1_data.fetch_open_interest(symbol)
    if oi:
        result["open_interest"] = {
            "value": float(oi.get("oi", 0)) if oi.get("oi") else float(oi.get("openInterest", 0)),
        }

    # Fear & Greed proxy: funding rate direction
    if "funding_rate" in result:
        fr_val = result["funding_rate"]["current"]
        if fr_val > 0.0005:
            result["sentiment_proxy"] = "greedy"
        elif fr_val < -0.0005:
            result["sentiment_proxy"] = "fearful"
        else:
            result["sentiment_proxy"] = "neutral"

    # Cross-asset correlation
    result["correlation"] = _cross_correlation(symbol)

    # Orderbook snapshot
    result["orderbook"] = fetch_orderbook_snapshot(symbol)

    # OI trend (4H)
    result["oi_trend"] = fetch_oi_trend(symbol)

    # Recent trade flow
    result["trade_flow"] = fetch_recent_trades(symbol)

    return result


def fetch_orderbook_snapshot(symbol: str) -> dict:
    """Fetch orderbook bid/ask for buy/sell pressure analysis."""
    client = get_client()
    try:
        wrapper = client.call_tool("market_get_orderbook", {
            "instId": symbol,
            "sz": 5,
        })
        data = extract_data(wrapper)
        if isinstance(data, list) and data:
            data = data[0]
        if not isinstance(data, dict):
            log.info(f"[orderbook] Unexpected data type for {symbol}: {type(data).__name__}")
            return {}

        bids = data.get("bids", [])
        asks = data.get("asks", [])
        if not bids or not asks:
            return {}

        total_bid = sum(_safe_float(b[1]) or 0 for b in bids)
        total_ask = sum(_safe_float(a[1]) or 0 for a in asks)
        ratio = round(total_bid / total_ask, 2) if total_ask > 0 else 0

        best_bid = _safe_float(bids[0][0]) if bids else 0
        best_ask = _safe_float(asks[0][0]) if asks else 0
        mid = (best_bid + best_ask) / 2 if best_bid and best_ask else 0
        spread_pct = round((best_ask - best_bid) / mid * 100, 3) if mid > 0 else 0

        # Find biggest bid/ask wall
        bid_wall = max(bids, key=lambda b: _safe_float(b[1]) or 0) if bids else None
        ask_wall = max(asks, key=lambda a: _safe_float(a[1]) or 0) if asks else None

        return {
            "bid_ask_ratio": ratio,
            "spread_pct": spread_pct,
            "bid_wall": round(_safe_float(bid_wall[0]), 6) if bid_wall else None,
            "ask_wall": round(_safe_float(ask_wall[0]), 6) if ask_wall else None,
            "bid_wall_size": round(_safe_float(bid_wall[1]), 4) if bid_wall else None,
            "ask_wall_size": round(_safe_float(ask_wall[1]), 4) if ask_wall else None,
        }
    except Exception as e:
        log.warning(f"Failed to fetch orderbook for {symbol}: {e}")
        return {}


def fetch_oi_trend(symbol: str, bar: str = "1H", limit: int = 6) -> dict:
    """Fetch OI history time series for trend analysis."""
    client = get_client()
    try:
        wrapper = client.call_tool("market_get_oi_history", {
            "instId": symbol,
            "bar": bar,
            "limit": limit,
        })
        data = extract_data(wrapper)
        if not isinstance(data, list) or not data:
            return {}

        # Unwrap: API returns [{bar, instId, rows: [...]}]
        rows = data
        if len(data) == 1 and isinstance(data[0], dict) and "rows" in data[0]:
            rows = data[0]["rows"]

        if len(rows) < 2:
            return {}

        latest = rows[-1]
        oldest = rows[0]
        oi_now = _safe_float(latest.get("oiCcy", 0)) or 0
        oi_prev = _safe_float(oldest.get("oiCcy", 0)) or 0
        oi_pct_change = round((oi_now - oi_prev) / oi_prev * 100, 2) if oi_prev > 0 else 0

        # Price change over same period
        price_now = _safe_float(latest.get("px", 0)) or 0
        price_prev = _safe_float(oldest.get("px", 0)) or 0
        price_pct_change = round((price_now - price_prev) / price_prev * 100, 2) if price_prev > 0 else 0

        # Bull/bear confirmation
        if oi_pct_change > 0 and price_pct_change > 0:
            signal = "bullish confirmation"
        elif oi_pct_change < 0 and price_pct_change < 0:
            signal = "bearish confirmation"
        elif oi_pct_change > 0 and price_pct_change < 0:
            signal = "bearish divergence (OI rising + price falling)"
        elif oi_pct_change < 0 and price_pct_change > 0:
            signal = "bullish divergence (OI falling + price rising)"
        else:
            signal = "neutral"

        return {
            "bar": bar,
            "oi_change_pct": oi_pct_change,
            "price_change_pct": price_pct_change,
            "signal": signal,
        }
    except Exception as e:
        log.warning(f"Failed to fetch OI trend for {symbol}: {e}")
        return {}


def fetch_recent_trades(symbol: str, limit: int = 50) -> dict:
    """Fetch recent trades for buy/sell pressure analysis."""
    client = get_client()
    try:
        wrapper = client.call_tool("market_get_trades", {
            "instId": symbol,
            "limit": limit,
        })
        data = extract_data(wrapper)
        if not isinstance(data, list) or not data:
            return {}

        buys = 0
        sells = 0
        total_size = 0
        buy_size = 0
        sell_size = 0

        for t in data:
            sz = _safe_float(t.get("sz", 0)) or 0
            px = _safe_float(t.get("px", 0)) or 0
            side = t.get("side", "")
            total_size += sz * px
            if side == "buy":
                buys += 1
                buy_size += sz * px
            elif side == "sell":
                sells += 1
                sell_size += sz * px

        total = buys + sells
        ratio = round(buys / sells, 2) if sells > 0 else 999
        avg_size = round(total_size / total, 2) if total > 0 else 0

        if ratio > 1.2:
            pressure = "buy pressure"
        elif ratio < 0.8:
            pressure = "sell pressure"
        else:
            pressure = "balanced"

        return {
            "buy_count": buys,
            "sell_count": sells,
            "buy_sell_ratio": ratio,
            "avg_size_usdt": avg_size,
            "pressure": pressure,
        }
    except Exception as e:
        log.warning(f"Failed to fetch recent trades for {symbol}: {e}")
        return {}


def _cross_correlation(symbol: str) -> dict:
    """Check if other major symbols are moving in same direction."""
    peers = ["ETH-USDT-SWAP", "SOL-USDT-SWAP"]
    correlations = {}

    try:
        base_ticker = layer1_data.fetch_ticker(symbol)
        if not base_ticker:
            return correlations

        base_change = float(base_ticker.get("last", 0)) - float(base_ticker.get("open24h", base_ticker.get("last", 0)))
        base_dir = "up" if base_change > 0 else ("down" if base_change < 0 else "flat")

        for peer in peers:
            peer_ticker = layer1_data.fetch_ticker(peer)
            if peer_ticker:
                peer_last = float(peer_ticker.get("last", 0))
                peer_open = float(peer_ticker.get("open24h", peer_last))
                peer_change_pct = float(peer_ticker.get("change24h", 0))
                peer_dir = "up" if peer_change_pct > 0 else ("down" if peer_change_pct < 0 else "flat")
                correlations[peer] = {
                    "direction": peer_dir,
                    "change_pct": round(peer_change_pct, 2),
                    "aligned": base_dir == peer_dir,
                }
    except Exception as e:
        log.debug(f"Cross-correlation check failed: {e}")

    return correlations


def _safe_float(val):
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None
