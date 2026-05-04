"""Layer 8: News sentiment - fetch latest coin news via MCP."""

from utils.mcp_client import get_client, extract_data
from utils.logger import log


def fetch_coin_news(symbol: str, limit: int = 5) -> dict:
    """Fetch latest news for a coin. Returns parsed news list."""
    client = get_client()
    try:
        # Extract base currency from symbol (e.g. BTC-USDT-SWAP -> BTC)
        base_ccy = symbol.split("-")[0]

        wrapper = client.call_tool("news_get_by_coin", {
            "coins": base_ccy,
            "limit": limit,
            "language": "en-US",
        })
        data = extract_data(wrapper)

        if not isinstance(data, list) or not data:
            return {"headlines": [], "sentiment_summary": "no news"}

        headlines = []
        bullish = 0
        bearish = 0
        neutral = 0

        for item in data[:limit]:
            title = item.get("title", "")
            source = item.get("source", item.get("publisher", ""))
            sentiment = item.get("sentiment", "")

            if sentiment and "bull" in sentiment.lower():
                tag = "bullish"
                bullish += 1
            elif sentiment and "bear" in sentiment.lower():
                tag = "bearish"
                bearish += 1
            else:
                tag = "neutral"
                neutral += 1

            headlines.append(f"[{tag}] {title} ({source})")

        # Overall sentiment
        if bullish > bearish:
            summary = f"bullish ({bullish} bull / {bearish} bear / {neutral} neutral)"
        elif bearish > bullish:
            summary = f"bearish ({bearish} bear / {bullish} bull / {neutral} neutral)"
        else:
            summary = f"neutral ({bullish} bull / {bearish} bear / {neutral} neutral)"

        return {
            "headlines": headlines,
            "sentiment_summary": summary,
            "bullish_count": bullish,
            "bearish_count": bearish,
        }
    except Exception as e:
        err_str = str(e)
        if "demo" in err_str.lower() or "simulated" in err_str.lower():
            # News not available in demo mode - graceful degradation
            return {"headlines": [], "sentiment_summary": "N/A (demo mode)"}
        log.warning(f"Failed to fetch news for {symbol}: {e}")
        return {"headlines": [], "sentiment_summary": "fetch failed"}
