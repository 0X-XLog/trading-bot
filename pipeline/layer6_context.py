"""Layer 6: Global context - market regime, volatility regime, account state."""

from pipeline import layer1_data, layer2_indicators, layer3_structure
from utils import state
import config
from utils.logger import log


def build_context() -> dict:
    """Build global market context."""
    result = {}

    # Market regime based on BTC trend (use MCP indicators)
    btc_structure = None
    try:
        candles = layer1_data.fetch_ohlcv("BTC-USDT-SWAP", "4H", limit=200)
        if candles:
            ind_row = layer2_indicators.build_indicator_row(candles, "BTC-USDT-SWAP", "4H")
            if ind_row:
                btc_structure = layer3_structure.analyze_from_indicators(ind_row, candles)
    except Exception as e:
        log.debug(f"BTC structure analysis failed: {e}")

    if btc_structure and "trend" in btc_structure and btc_structure["trend"] != "unknown":
        trend = btc_structure.get("trend", "neutral")
        result["market_regime"] = {
            "regime": "bull" if trend == "bullish" else ("bear" if trend == "bearish" else "range"),
            "btc_trend": trend,
            "btc_adx": btc_structure.get("adx"),
        }
    else:
        result["market_regime"] = {"regime": "unknown", "btc_trend": "unknown"}

    # Volatility regime
    atr_pct = btc_structure.get("atr_pct") if btc_structure else None
    if atr_pct:
        if atr_pct > 3:
            vol_regime = "high"
        elif atr_pct > 1.5:
            vol_regime = "medium"
        else:
            vol_regime = "low"
        result["volatility_regime"] = {"regime": vol_regime, "atr_pct": atr_pct}
    else:
        result["volatility_regime"] = {"regime": "unknown", "atr_pct": None}

    # Account context
    st = state.load()
    balance = layer1_data.fetch_balance()
    total_usdt = balance.get("USDT", {}).get("total", 0) if balance else 0
    free_usdt = balance.get("USDT", {}).get("free", 0) if balance else 0

    positions = st.get("positions", {})
    result["account"] = {
        "total_balance_usdt": round(float(total_usdt), 2),
        "available_usdt": round(float(free_usdt), 2),
        "open_positions": list(positions.keys()),
        "leverage": config.cfg.LEVERAGE,
    }

    return result
