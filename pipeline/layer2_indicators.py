"""Layer 2: Technical indicators - MCP for major indicators, pandas-ta for ATR/ADX/OBV."""

import pandas as pd
import pandas_ta as ta
from typing import Optional

from pipeline import layer1_data
from utils.logger import log


def compute_indicators(ohlcv: list) -> Optional[pd.DataFrame]:
    """
    Build DataFrame from OHLCV and compute all indicators.
    Major indicators come from MCP (called separately), ATR/ADX/OBV from pandas-ta here.
    OKX MCP candles have 9 columns: [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm].
    """
    if not ohlcv or len(ohlcv) < 50:
        return None

    cols = ["timestamp", "open", "high", "low", "close", "volume",
            "volCcy", "volCcyQuote", "confirm"]
    actual_cols = min(len(cols), len(ohlcv[0])) if ohlcv else 6
    df = pd.DataFrame(ohlcv, columns=cols[:actual_cols])
    df["timestamp"] = pd.to_datetime(pd.to_numeric(df["timestamp"], errors="coerce"), unit="ms")
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.drop_duplicates(subset=["timestamp"]).reset_index(drop=True)
    df = df.set_index("timestamp").sort_index()  # VWAP requires sorted DatetimeIndex

    try:
        # ATR (not available in MCP)
        df.ta.atr(length=14, append=True)

        # ADX (not available in MCP)
        df.ta.adx(length=14, append=True)

        # OBV (not available in MCP)
        df.ta.obv(append=True)

        # VWAP (not available in MCP)
        df.ta.vwap(append=True)
    except Exception as e:
        log.debug(f"pandas-ta computation: {e}")

    return df


def get_mcp_indicators(symbol: str, bar: str) -> dict:
    """
    Fetch all available indicators from MCP for a symbol/timeframe.
    Returns dict with keys like: ema_20, ema_50, ema_200, rsi_14, macd, bb, supertrend
    """
    result = {}

    # EMAs
    for period in [20, 50, 200]:
        ind = layer1_data.get_indicator(symbol, "ema", bar, params=[period])
        if ind and "values" in ind:
            val = ind["values"].get(str(period))
            if val is not None:
                result[f"ema_{period}"] = float(val)

    # RSI
    ind = layer1_data.get_indicator(symbol, "rsi", bar, params=[14])
    if ind and "values" in ind:
        val = ind["values"].get("14")
        if val is not None:
            result["rsi_14"] = float(val)

    # MACD
    ind = layer1_data.get_indicator(symbol, "macd", bar)
    if ind and "values" in ind:
        v = ind["values"]
        result["macd_dif"] = float(v.get("dif", 0))
        result["macd_dea"] = float(v.get("dea", 0))
        result["macd_hist"] = float(v.get("macd", 0))

    # Bollinger Bands
    ind = layer1_data.get_indicator(symbol, "bb", bar, params=[20, 2])
    if ind and "values" in ind:
        v = ind["values"]
        result["bb_upper"] = float(v.get("upper", 0))
        result["bb_mid"] = float(v.get("middle", 0))
        result["bb_lower"] = float(v.get("lower", 0))

    # Supertrend
    ind = layer1_data.get_indicator(symbol, "supertrend", bar)
    if ind and "values" in ind:
        v = ind["values"]
        result["supertrend_value"] = float(v.get("superTrend", 0))
        result["supertrend_direction"] = int(v.get("direction", 0))
        result["supertrend_trend"] = v.get("trend", "unknown")
        result["supertrend_upper"] = float(v.get("upperBand", 0))
        result["supertrend_lower"] = float(v.get("lowerBand", 0))

    return result


def build_indicator_row(ohlcv: list, symbol: str, bar: str) -> dict | None:
    """
    Build a complete indicator row combining MCP indicators + pandas-ta.
    Returns dict with all indicator values for the latest candle.
    """
    # pandas-ta for ATR/ADX/OBV/VWAP
    df = compute_indicators(ohlcv)
    if df is None or df.empty:
        return None

    row = df.iloc[-1]
    result = {"timestamp": row.get("timestamp"), "close": row.get("close")}

    # pandas-ta values
    for col in df.columns:
        if col not in ("timestamp", "open", "high", "low", "close", "volume"):
            val = row.get(col)
            if pd.notna(val):
                result[col] = float(val)

    # MCP values (override/add)
    mcp_ind = get_mcp_indicators(symbol, bar)

    # Map MCP indicators to pandas-ta column names for layer3 compatibility
    name_map = {
        "ema_20": "EMA_20",
        "ema_50": "EMA_50",
        "ema_200": "EMA_200",
        "rsi_14": "RSI_14",
        "macd_hist": "MACDh_12_26_9",
        "macd_dif": "MACDd_12_26_9",
        "macd_dea": "MACDs_12_26_9",
        "bb_upper": "BBU_20_2.0",
        "bb_mid": "BBM_20_2.0",
        "bb_lower": "BBL_20_2.0",
        "supertrend_value": "SUPERT_10_3.0",
    }

    for mcp_key, std_key in name_map.items():
        if mcp_key in mcp_ind:
            result[std_key] = mcp_ind[mcp_key]
            # Also store the MCP value directly
            result[f"mcp_{mcp_key}"] = mcp_ind[mcp_key]

    # Supertrend direction: MCP returns "direction": -1 (bearish) or 1 (bullish)
    if "supertrend_direction" in mcp_ind:
        # Map to pandas-ta convention: SUPERTd = 1 for bullish, -1 for bearish
        result["SUPERTd_10_3.0"] = mcp_ind["supertrend_direction"]

    return result
