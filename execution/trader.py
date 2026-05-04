"""Trade execution via OKX MCP tools."""

from datetime import datetime, timezone

from utils.logger import log
from utils import state
from utils.mcp_client import get_client, extract_data
from pipeline import layer1_data
from strategy import risk
from strategy.lessons import analyze_and_update
import config


def execute(signal: dict) -> bool:
    """Execute a trading signal. Returns True if successful."""
    if config.cfg.DRY_RUN:
        log.info(f"[DRY RUN] Would execute: {signal['action']} for {signal['symbol']}")
        return True

    action = signal["action"]
    symbol = signal["symbol"]

    if action == "hold":
        log.info(f"Hold - no execution needed for {symbol}")
        return True

    try:
        if action in ("open_long", "add_long"):
            return _open_position(symbol, "long", signal)
        elif action in ("open_short", "add_short"):
            return _open_position(symbol, "short", signal)
        elif action == "close":
            return _close_position(symbol, signal)
        else:
            log.warning(f"Unknown action: {action}")
            return False
    except Exception as e:
        log.error(f"Execution failed for {symbol}: {e}")
        return False


def _open_position(symbol: str, side: str, signal: dict) -> bool:
    """Open or add to a position via MCP."""
    client = get_client()

    # Determine size
    atr = _get_atr(symbol)
    max_usdt = risk.get_position_size(symbol, atr)
    requested_size = signal.get("position_size_usdt") or max_usdt
    usdt_amount = min(float(requested_size or 0), max_usdt)

    if usdt_amount <= 0:
        log.warning(f"Position size too small: {usdt_amount}")
        return False

    # Set leverage via MCP
    try:
        wrapper = client.call_tool("swap_set_leverage", {
            "instId": symbol,
            "lever": str(config.cfg.LEVERAGE),
            "mgnMode": "cross",
            "posSide": side,
        })
        log.debug(f"Leverage set: {extract_data(wrapper)}")
    except Exception as e:
        log.warning(f"Failed to set leverage: {e}")

    # Market order via MCP
    order_side = "buy" if side == "long" else "sell"
    log.info(f"Opening {side} position: {symbol} | {usdt_amount:.2f} USDT | {order_side}")

    # Capture market context for self-learning
    ctx = capture_market_context(symbol)
    signal.setdefault("market_regime", ctx.get("market_regime"))
    signal.setdefault("vol_regime", ctx.get("vol_regime"))
    signal.setdefault("indicators_snapshot", ctx.get("indicators_snapshot"))

    try:
        # For small-cap coins, quote_ccy market orders may hit limits.
        # Try quote_ccy first, fallback to contract-based size on error.
        order_args = {
            "instId": symbol,
            "tdMode": "cross",
            "side": order_side,
            "posSide": side,
            "ordType": "market",
            "sz": str(usdt_amount),
            "tgtCcy": "quote_ccy",
        }

        wrapper = client.call_tool("swap_place_order", order_args)
        result = extract_data(wrapper)

        # Check for order size limit error, retry with contract-based size
        s_code = ""
        if isinstance(result, list) and result:
            s_code = result[0].get("sCode", "")
        elif isinstance(result, dict):
            s_code = result.get("sCode", "")

        if s_code == "51202":
            log.warning(f"Order size rejected (51202) for {symbol} — "
                         f"demo mode may not support this contract. Skipping.")
            return False

        if isinstance(result, list) and result:
            order_id = result[0].get("ordId", "unknown")
            order_state = result[0].get("state", "unknown")
            s_code = result[0].get("sCode", "")
            s_msg = result[0].get("sMsg", "")
        elif isinstance(result, dict):
            order_id = result.get("ordId", "unknown")
            order_state = result.get("state", "unknown")
            s_code = result.get("sCode", "")
            s_msg = result.get("sMsg", "")
        else:
            order_id = "unknown"
            order_state = "unknown"
            s_code = ""
            s_msg = ""

        if s_code and s_code != "0":
            raise RuntimeError(f"Order rejected: [{s_code}] {s_msg}")

        log.info(f"Order placed: {order_id} | state: {order_state}")

        # Record in state
        st = state.load()
        ticker = layer1_data.fetch_ticker(symbol)
        entry_price = float(ticker.get("last", 0)) if ticker else 0

        st["positions"][symbol] = {
            "side": side,
            "entry_price": entry_price,
            "highest_pct": 0,
            "stop_loss_price": signal.get("stop_loss_price"),
            "take_profit_price": signal.get("take_profit_price"),
            "sl_algo_id": None,
            "open_reason": signal.get("reasoning", ""),
            "open_confidence": signal.get("confidence", 0),
            "opened_at": datetime.now(timezone.utc).isoformat(),
            "market_regime": signal.get("market_regime"),
            "vol_regime": signal.get("vol_regime"),
            "indicators_snapshot": signal.get("indicators_snapshot"),
            "source": _detect_source(symbol),
        }
        state.save(st)

        # Place initial hard SL on exchange (wider for accumulation)
        from execution.stop_loss import place_initial_sl
        place_initial_sl(symbol, side, entry_price, source=source)

        return True

    except Exception as e:
        log.error(f"Order failed: {e}")
        return False


def _close_position(symbol: str, signal: dict) -> bool:
    """Close existing position via MCP."""
    client = get_client()
    st = state.load()
    pos = st.get("positions", {}).get(symbol)

    if not pos:
        log.info(f"No position to close for {symbol}")
        return True

    side = pos["side"]
    close_side = "sell" if side == "long" else "buy"
    log.info(f"Closing {side} position: {symbol}")

    # Cancel exchange SL before closing
    from execution.stop_loss import cancel_position_sl
    cancel_position_sl(symbol, st)

    try:
        wrapper = client.call_tool("swap_close_position", {
            "instId": symbol,
            "mgnMode": "cross",
            "posSide": side,
        })
        result = extract_data(wrapper)

        log.info(f"Close result: {result}")

        # Record history
        ticker = layer1_data.fetch_ticker(symbol)
        exit_price = float(ticker.get("last", 0)) if ticker else 0
        entry_price = float(pos.get("entry_price", 0))

        if entry_price > 0 and exit_price > 0:
            pnl_pct = ((exit_price - entry_price) / entry_price * 100) if side == "long" \
                else ((entry_price - exit_price) / entry_price * 100)
        else:
            pnl_pct = 0

        state.remove_position(st, symbol)
        state.add_history(st, {
            "symbol": symbol,
            "side": side,
            "entry_price": entry_price,
            "exit_price": exit_price,
            "pnl_pct": round(pnl_pct, 2),
            "highest_pnl": round(float(pos.get("highest_pct", 0)), 2),
            "open_reason": pos.get("open_reason", ""),
            "open_confidence": pos.get("open_confidence", 0),
            "close_reason": signal.get("reasoning", ""),
            "close_type": _classify_close_type(signal, pnl_pct),
            "opened_at": pos.get("opened_at"),
            "closed_at": st["updated_at"],
            "market_regime": pos.get("market_regime"),
            "vol_regime": pos.get("vol_regime"),
            "indicators_snapshot": pos.get("indicators_snapshot"),
            "source": pos.get("source"),
        })
        state.save(st)

        # Update self-learning lessons
        analyze_and_update(st)

        log.info(f"Position closed: {symbol} | PnL: {pnl_pct:.2f}%")
        return True

    except Exception as e:
        log.error(f"Close order failed: {e}")
        return False


def _safe_float(val, default=0.0):
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _get_instrument_info(symbol: str) -> dict | None:
    """Fetch contract specs (ctVal, maxMktSz, etc.) for a SWAP instrument."""
    try:
        client = get_client()
        wrapper = client.call_tool("market_get_instruments", {
            "instType": "SWAP",
            "instId": symbol,
        })
        data = extract_data(wrapper)
        if isinstance(data, list) and data:
            inst = data[0]
            return {
                "ct_val": _safe_float(inst.get("ctVal", 1)),
                "max_mkt_sz": _safe_float(inst.get("maxMktSz", 999999)),
                "max_lmt_amt": _safe_float(inst.get("maxLmtAmt", 0)),
                "lot_sz": _safe_float(inst.get("lotSz", 1)),
            }
        elif isinstance(data, dict):
            return {
                "ct_val": _safe_float(data.get("ctVal", 1)),
                "max_mkt_sz": _safe_float(data.get("maxMktSz", 999999)),
                "max_lmt_amt": _safe_float(data.get("maxLmtAmt", 0)),
                "lot_sz": _safe_float(data.get("lotSz", 1)),
            }
    except Exception as e:
        log.warning(f"Failed to fetch instrument info for {symbol}: {e}")
    return None


def _get_atr(symbol: str) -> float | None:
    """Get current ATR via MCP + pandas-ta."""
    try:
        from pipeline.layer1_data import fetch_ohlcv
        from pipeline.layer2_indicators import compute_indicators, latest_values

        candles = fetch_ohlcv(symbol, "4H", limit=200)
        if candles:
            df = compute_indicators(candles)
            if df is not None:
                row = df.iloc[-1]
                atr = row.get("ATRr_14")
                return float(atr) if atr is not None and hasattr(atr, '__float__') else None
    except Exception:
        pass
    return None


def _classify_close_type(signal: dict, pnl_pct: float) -> str:
    """Classify why a position was closed."""
    reason = signal.get("reasoning", "").lower()
    if "take profit" in reason:
        return "take_profit"
    if "stop loss" in reason:
        return "stop_loss"
    if pnl_pct > 0:
        return "take_profit"
    return "stop_loss"


def _detect_source(symbol: str) -> str:
    """Detect if symbol is from static SYMBOLS list or screener watchlist."""
    if symbol in config.cfg.SYMBOLS:
        return "static"
    st = state.load()
    watchlist = st.get("watchlist", [])
    for w in watchlist:
        if isinstance(w, dict) and w.get("instId") == symbol:
            return "screener"
    return "screener"


def capture_market_context(symbol: str) -> dict:
    """Capture market regime and indicator snapshot for trade recording."""
    try:
        st = state.load()
        snapshot = st.get("last_analysis_snapshot", {})
        context = snapshot.get("context", {}) if snapshot else {}
        regime = context.get("market_regime", {})
        vol = context.get("volatility_regime", {})

        # Capture 4H indicator snapshot
        indicators = {}
        mtf = snapshot.get("multi_timeframe", {}) if snapshot else {}
        tf4h = mtf.get("4H", {})
        if tf4h:
            indicators = {
                "trend": tf4h.get("trend", "unknown"),
                "adx": tf4h.get("adx"),
                "rsi": tf4h.get("rsi"),
                "macd": tf4h.get("macd_signal"),
                "supertrend": tf4h.get("supertrend"),
            }

        special = snapshot.get("special", {}) if snapshot else {}
        fr = special.get("funding_rate", {})
        if fr:
            indicators["funding_rate"] = fr.get("current")

        return {
            "market_regime": regime.get("regime", "unknown"),
            "vol_regime": vol.get("regime", "unknown"),
            "indicators_snapshot": indicators,
        }
    except Exception as e:
        log.warning(f"Failed to capture market context for {symbol}: {e}")
        return {}
