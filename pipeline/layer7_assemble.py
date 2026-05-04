"""Layer 7: Assemble complete analysis snapshot."""

from datetime import datetime, timezone
from pipeline import layer1_data, layer2_indicators, layer3_structure, layer4_conclusion, layer5_special, layer6_context, layer8_news
from utils.logger import log
import config


def run(symbol: str) -> dict:
    """
    Run full 7-layer pipeline for a symbol.
    Returns complete analysis snapshot dict.
    """
    log.info(f"=== Running pipeline for {symbol} ===")

    # Layer 1: Fetch candle data
    timeframes_ohlcv = {}
    for tf in config.cfg.TIMEFRAMES:
        ohlcv = layer1_data.fetch_ohlcv(symbol, tf)
        if ohlcv:
            timeframes_ohlcv[tf] = ohlcv

    if not timeframes_ohlcv:
        log.error(f"No candle data fetched for {symbol}")
        return {"error": "no_data", "symbol": symbol}

    # Get current price from ticker
    ticker = layer1_data.fetch_ticker(symbol)
    current_price = float(ticker.get("last", 0)) if ticker else None

    # Layer 2+3: Compute indicators and analyze structure per timeframe
    structures = {}
    for tf, ohlcv in timeframes_ohlcv.items():
        ind_row = layer2_indicators.build_indicator_row(ohlcv, symbol, tf)
        if ind_row:
            structures[tf] = layer3_structure.analyze_from_indicators(ind_row, ohlcv)

    # Layer 4: Multi-timeframe conclusion
    conclusion = layer4_conclusion.translate_conclusion(structures)

    # Layer 5: Special data
    special = layer5_special.analyze_special(symbol)

    # Layer 6: Global context
    context = layer6_context.build_context()

    # Layer 8: News sentiment
    news = layer8_news.fetch_coin_news(symbol)

    # Layer 7: Assemble
    snapshot = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "symbol": symbol,
        "current_price": current_price,
        "multi_timeframe": {
            tf: {
                "close": structures.get(tf, {}).get("close"),
                "trend": structures.get(tf, {}).get("trend"),
                "rsi": structures.get(tf, {}).get("rsi"),
                "bb_zone": structures.get(tf, {}).get("bb_zone"),
                "bb_position": structures.get(tf, {}).get("bb_position"),
                "macd_signal": structures.get(tf, {}).get("macd_signal"),
                "macd_momentum": structures.get(tf, {}).get("macd_momentum"),
                "supertrend": structures.get(tf, {}).get("supertrend_direction"),
                "adx": structures.get(tf, {}).get("adx"),
                "trend_strength": structures.get(tf, {}).get("trend_strength"),
                "atr_pct": structures.get(tf, {}).get("atr_pct"),
                "supports": structures.get(tf, {}).get("supports", []),
                "resistances": structures.get(tf, {}).get("resistances", []),
                "breakout": structures.get(tf, {}).get("breakout", "none"),
                "ema_alignment": structures.get(tf, {}).get("ema_alignment"),
            }
            for tf in config.cfg.TIMEFRAMES
        },
        "conclusion": conclusion,
        "special": special,
        "news": news,
        "context": context,
    }

    log.info(f"Pipeline complete for {symbol} | Price: {current_price} | "
             f"Consensus: {conclusion['consensus']['trend']} ({conclusion['consensus']['confidence']}%)")
    return snapshot
