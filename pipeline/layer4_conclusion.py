"""Layer 4: Translate raw multi-timeframe data into conclusive natural language."""

from typing import Optional


def translate_conclusion(structures: dict[str, dict]) -> dict:
    """
    Input: { "4H": layer3_output, "1H": layer3_output, "15m": layer3_output }
    Output: { timeframes: {tf: conclusion_text}, consensus: {trend, confidence, bias} }
    """
    conclusions = {}
    trend_votes = {"bullish": 0, "bearish": 0, "neutral": 0}

    for tf, s in structures.items():
        if "error" in s:
            conclusions[tf] = f"[{tf}] Data insufficient for analysis."
            continue

        parts = []

        # Trend
        trend = s.get("trend", "unknown")
        if trend != "unknown":
            trend_votes[trend] = trend_votes.get(trend, 0) + 1
            strength = s.get("trend_strength", "unknown")
            align = s.get("ema_alignment", "unknown")
            parts.append(f"Trend: {trend} (EMA {align}, ADX strength: {strength})")

        # RSI
        rsi = s.get("rsi")
        if rsi:
            rsi_zone = "overbought" if rsi > 70 else ("oversold" if rsi < 30 else "neutral")
            parts.append(f"RSI: {rsi} ({rsi_zone})")

        # Bollinger
        bb_zone = s.get("bb_zone", "unknown")
        bb_pos = s.get("bb_position")
        if bb_pos is not None:
            parts.append(f"BB position: {bb_pos}% ({bb_zone})")

        # MACD
        macd_signal = s.get("macd_signal", "unknown")
        macd_momentum = s.get("macd_momentum", "unknown")
        parts.append(f"MACD: {macd_signal}, momentum {macd_momentum}")

        # Breakout
        breakout = s.get("breakout", "none")
        if breakout != "none":
            parts.append(f"Breakout detected: {breakout}")

        # Supertrend
        st_dir = s.get("supertrend_direction", "unknown")
        parts.append(f"Supertrend: {st_dir}")

        # Volatility
        atr_pct = s.get("atr_pct")
        if atr_pct:
            parts.append(f"ATR volatility: {atr_pct}%")

        # S/R
        supports = s.get("supports", [])
        resistances = s.get("resistances", [])
        if supports:
            parts.append(f"Supports: {', '.join(str(x) for x in supports)}")
        if resistances:
            parts.append(f"Resistances: {', '.join(str(x) for x in resistances)}")

        conclusions[tf] = f"[{tf}] " + "; ".join(parts)

    # Consensus
    total = sum(trend_votes.values())
    if total > 0:
        dominant = max(trend_votes, key=trend_votes.get)
        confidence = round(trend_votes[dominant] / total * 100, 0)
    else:
        dominant = "neutral"
        confidence = 0

    # Bias: higher timeframe has more weight
    high_tf_trend = structures.get("4H", {}).get("trend", "neutral")
    mid_tf_trend = structures.get("1H", {}).get("trend", "neutral")
    if high_tf_trend == mid_tf_trend and high_tf_trend != "neutral":
        bias = high_tf_trend
        confidence = min(confidence + 15, 95)
    else:
        bias = dominant

    return {
        "timeframes": conclusions,
        "consensus": {
            "trend": dominant,
            "confidence": int(confidence),
            "bias": bias,
        },
    }
