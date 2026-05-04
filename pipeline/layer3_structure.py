"""Layer 3: Market structure analysis - trend, S/R, breakout detection."""

from typing import Optional
import pandas as pd


def analyze_structure(df: Optional[pd.DataFrame]) -> dict:
    """
    Analyze market structure from indicator DataFrame (pandas-ta computed).
    Returns: trend_direction, ema_alignment, bb_position, support_levels, resistance_levels, breakout_status
    """
    if df is None or len(df) < 20:
        return {"error": "insufficient data"}

    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) > 1 else latest
    close = float(latest["close"])

    result = _analyze_row(latest, prev, close)

    # S/R from candle data
    lookback = min(50, len(df))
    recent = df.iloc[-lookback:]
    result["supports"] = _filter_sr(_find_swings(recent["low"].values, direction="low"), close)
    result["resistances"] = _filter_sr(_find_swings(recent["high"].values, direction="high"), close)

    # Breakout from previous row
    prev_bb_upper = prev.get("BBU_20_2.0")
    prev_bb_lower = prev.get("BBL_20_2.0")
    if pd.notna(prev_bb_upper) and pd.notna(prev_bb_lower):
        bb_upper = result.get("_bb_upper")
        bb_lower = result.get("_bb_lower")
        if bb_upper and bb_lower:
            if prev["close"] <= prev_bb_upper and close > bb_upper:
                result["breakout"] = "bullish_bb"
            elif prev["close"] >= prev_bb_lower and close < bb_lower:
                result["breakout"] = "bearish_bb"

    # MACD momentum from previous row
    macd_hist = latest.get("MACDh_12_26_9")
    if pd.notna(macd_hist):
        prev_hist = prev.get("MACDh_12_26_9")
        if pd.notna(prev_hist):
            result["macd_momentum"] = "growing" if macd_hist > prev_hist else "shrinking"

    return result


def analyze_from_indicators(ind: dict, ohlcv: list | None = None) -> dict:
    """
    Analyze market structure from an indicator dict (MCP+pandas-ta hybrid).
    Used when we have indicators from build_indicator_row() but no full DataFrame.
    """
    if not ind:
        return {"error": "no indicators"}

    close = ind.get("close")
    if not close:
        return {"error": "no close price"}

    result = _analyze_dict_row(ind, close)

    # S/R from OHLCV if available
    if ohlcv and len(ohlcv) >= 20:
        lookback = min(50, len(ohlcv))
        recent = ohlcv[-lookback:]
        lows = [float(c[3]) for c in recent if len(c) > 3]
        highs = [float(c[2]) for c in recent if len(c) > 2]
        result["supports"] = _filter_sr(_find_swings(lows, direction="low"), close)
        result["resistances"] = _filter_sr(_find_swings(highs, direction="high"), close)
    else:
        result["supports"] = []
        result["resistances"] = []

    result["breakout"] = "none"
    return result


def _analyze_row(latest, prev, close: float) -> dict:
    """Core analysis from pandas DataFrame row."""
    result = {}

    # EMA alignment
    ema20 = _safe_float(latest.get("EMA_20"))
    ema50 = _safe_float(latest.get("EMA_50"))
    ema200 = _safe_float(latest.get("EMA_200"))

    if all(v is not None for v in [ema20, ema50, ema200]):
        if ema20 > ema50 > ema200:
            result["trend"] = "bullish"
            result["ema_alignment"] = "golden_stack"
        elif ema20 < ema50 < ema200:
            result["trend"] = "bearish"
            result["ema_alignment"] = "death_stack"
        elif ema20 > ema50:
            result["trend"] = "bullish"
            result["ema_alignment"] = "partial_bull"
        elif ema20 < ema50:
            result["trend"] = "bearish"
            result["ema_alignment"] = "partial_bear"
        else:
            result["trend"] = "neutral"
            result["ema_alignment"] = "mixed"
    elif ema20 is not None and ema50 is not None:
        result["trend"] = "bullish" if ema20 > ema50 else ("bearish" if ema20 < ema50 else "neutral")
        result["ema_alignment"] = "short_term"
    else:
        result["trend"] = "unknown"
        result["ema_alignment"] = "unknown"

    # BB
    _add_bb(result, latest.get("BBU_20_2.0"), latest.get("BBL_20_2.0"), latest.get("BBM_20_2.0"), close)

    # RSI
    result["rsi"] = round(_safe_float(latest.get("RSI_14")), 1)

    # ADX
    adx = _safe_float(latest.get("ADX_14"))
    result["adx"] = round(adx, 1) if adx else None
    if result["adx"]:
        result["trend_strength"] = "very_strong" if adx > 50 else ("strong" if adx > 25 else "weak")

    # ATR
    atr = _safe_float(latest.get("ATRr_14"))
    result["atr"] = round(atr, 2) if atr else None
    if atr and close > 0:
        result["atr_pct"] = round(atr / close * 100, 2)

    # Supertrend
    st_dir = _safe_float(latest.get("SUPERTd_10_3.0"))
    result["supertrend_direction"] = "bullish" if st_dir == 1 else "bearish"

    # MACD
    hist = _safe_float(latest.get("MACDh_12_26_9"))
    if hist is not None:
        result["macd_histogram"] = round(hist, 6)
        result["macd_signal"] = "bullish" if hist > 0 else "bearish"
    else:
        result["macd_signal"] = "unknown"

    result["close"] = round(close, 2)
    return result


def _analyze_dict_row(ind: dict, close: float) -> dict:
    """Core analysis from indicator dict (MCP compatible)."""
    result = {}

    # EMA alignment - MCP keys are mapped to pandas-ta names in layer2
    ema20 = _safe_float(ind.get("EMA_20"))
    ema50 = _safe_float(ind.get("EMA_50"))
    ema200 = _safe_float(ind.get("EMA_200"))

    if all(v is not None for v in [ema20, ema50, ema200]):
        if ema20 > ema50 > ema200:
            result["trend"] = "bullish"
            result["ema_alignment"] = "golden_stack"
        elif ema20 < ema50 < ema200:
            result["trend"] = "bearish"
            result["ema_alignment"] = "death_stack"
        elif ema20 > ema50:
            result["trend"] = "bullish"
            result["ema_alignment"] = "partial_bull"
        elif ema20 < ema50:
            result["trend"] = "bearish"
            result["ema_alignment"] = "partial_bear"
        else:
            result["trend"] = "neutral"
            result["ema_alignment"] = "mixed"
    elif ema20 is not None and ema50 is not None:
        result["trend"] = "bullish" if ema20 > ema50 else ("bearish" if ema20 < ema50 else "neutral")
        result["ema_alignment"] = "short_term"
    else:
        result["trend"] = "unknown"
        result["ema_alignment"] = "unknown"

    # BB - use pandas-ta names (mapped from MCP in layer2)
    _add_bb(result, ind.get("BBU_20_2.0"), ind.get("BBL_20_2.0"), ind.get("BBM_20_2.0"), close)

    # RSI
    rsi = _safe_float(ind.get("RSI_14"))
    result["rsi"] = round(rsi, 1) if rsi else None

    # ADX (pandas-ta only)
    adx = _safe_float(ind.get("ADX_14"))
    result["adx"] = round(adx, 1) if adx else None
    if result["adx"]:
        result["trend_strength"] = "very_strong" if adx > 50 else ("strong" if adx > 25 else "weak")

    # ATR (pandas-ta only)
    atr = _safe_float(ind.get("ATRr_14"))
    result["atr"] = round(atr, 2) if atr else None
    if atr and close > 0:
        result["atr_pct"] = round(atr / close * 100, 2)

    # Supertrend
    st_dir = ind.get("SUPERTd_10_3.0")
    if st_dir is not None:
        result["supertrend_direction"] = "bullish" if float(st_dir) == 1 else "bearish"
    else:
        # Fallback to MCP value
        st_trend = ind.get("mcp_supertrend_trend")
        result["supertrend_direction"] = "bullish" if st_trend == "UP" else "bearish"

    # MACD
    hist = _safe_float(ind.get("MACDh_12_26_9"))
    if hist is not None:
        result["macd_histogram"] = round(hist, 6)
        result["macd_signal"] = "bullish" if hist > 0 else "bearish"
    else:
        result["macd_signal"] = "unknown"

    # MACD momentum: DIF vs DEA spread direction
    dif = _safe_float(ind.get("mcp_macd_dif"))
    dea = _safe_float(ind.get("mcp_macd_dea"))
    if dif is not None and dea is not None:
        spread = dif - dea
        result["macd_momentum"] = "growing" if spread > 0 else "shrinking"

    result["close"] = round(close, 2)
    return result


def _add_bb(result: dict, upper, lower, mid, close: float):
    """Add Bollinger Band analysis."""
    bb_upper = _safe_float(upper)
    bb_lower = _safe_float(lower)
    bb_mid = _safe_float(mid)

    result["_bb_upper"] = bb_upper
    result["_bb_lower"] = bb_lower

    if all(v is not None for v in [bb_upper, bb_lower, bb_mid]):
        bb_range = bb_upper - bb_lower
        if bb_range > 0:
            bb_pct = (close - bb_lower) / bb_range * 100
            result["bb_position"] = round(bb_pct, 1)
            result["bb_width"] = round(bb_range / bb_mid * 100, 2)
            if bb_pct > 90:
                result["bb_zone"] = "overbought"
            elif bb_pct > 70:
                result["bb_zone"] = "upper_half"
            elif bb_pct < 10:
                result["bb_zone"] = "oversold"
            elif bb_pct < 30:
                result["bb_zone"] = "lower_half"
            else:
                result["bb_zone"] = "middle"
        else:
            result["bb_position"] = None
            result["bb_zone"] = "unknown"
    else:
        result["bb_position"] = None
        result["bb_zone"] = "unknown"


def _safe_float(val):
    """Convert to float, return None if not possible."""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _filter_sr(swings: list, close: float) -> list:
    """Filter support/resistance levels within 5% of price."""
    filtered = [s for s in swings if s < close * 1.05 and s > close * 0.95]
    return sorted(filtered, reverse=(True))[:3]


def _find_swings(values, window: int = 5, direction: str = "low") -> list:
    """Find swing points in a list of values."""
    swings = []
    for i in range(window, len(values) - window):
        val = values[i]
        is_extreme = True
        for j in range(i - window, i + window + 1):
            if j == i:
                continue
            if direction == "low" and values[j] < val:
                is_extreme = False
                break
            elif direction == "high" and values[j] > val:
                is_extreme = False
                break
        if is_extreme:
            swings.append(round(float(val), 2))
    return swings
