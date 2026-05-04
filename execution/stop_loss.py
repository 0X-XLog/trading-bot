"""Dynamic stop loss - 5-level trailing lock + exchange-side orders."""

from utils.logger import log
from utils import state
from utils.mcp_client import get_client, extract_data
from pipeline import layer1_data
import config


def update_all() -> None:
    """
    Check all open positions, update trailing SL on exchange.
    Detect positions closed by exchange SL orders and clean up state.
    """
    if config.cfg.DRY_RUN:
        log.info("[DRY RUN] Would check stop loss for all positions")
        return

    st = state.load()
    positions = st.get("positions", {})

    if not positions:
        return

    # Fetch all exchange positions once (single API call)
    exchange_positions = _fetch_exchange_positions()

    for symbol, pos in list(positions.items()):
        try:
            _update_stop_loss(symbol, pos, st, exchange_positions)
        except Exception as e:
            log.error(f"Stop loss update failed for {symbol}: {e}")

    state.save(st)


def sync_state_from_exchange(st: dict) -> None:
    """Sync state positions with actual exchange positions on startup."""
    exchange_positions = _fetch_exchange_positions()
    if not exchange_positions:
        return

    synced = False
    for ep in exchange_positions:
        inst_id = ep["instId"]
        pos_side = ep["posSide"]  # "long" or "short"
        key = f"{inst_id}"
        existing = st.get("positions", {}).get(key)

        if not existing:
            log.info(f"[STARTUP] Syncing exchange position: {inst_id} {pos_side}")
            st.setdefault("positions", {})[key] = {
                "side": pos_side,
                "entry_price": float(ep.get("avgPx", 0)),
                "highest_pct": 0,
                "stop_loss_price": None,
                "sl_algo_id": None,
            }
            synced = True

    if synced:
        state.save(st)
        log.info(f"State synced: {len(st.get('positions', {}))} positions from exchange")


def cleanup_orphaned_orders(st: dict) -> None:
    """
    Cancel pending SL algo orders for symbols that have no position on exchange.
    Keeps orders for positions that actually exist (even if state was reset).
    """
    try:
        client = get_client()

        # Get actual positions on exchange
        exchange_positions = _fetch_exchange_positions()
        active_symbols = {p["instId"] for p in exchange_positions}

        # Get pending algo orders
        wrapper = client.call_tool("swap_get_algo_orders", {
            "status": "pending",
            "ordType": "conditional",
        })
        result = extract_data(wrapper)
        if not isinstance(result, list) or not result:
            return

        to_cancel = []
        to_keep = []
        for order in result:
            inst_id = order.get("instId", "")
            algo_id = order.get("algoId")
            if inst_id not in active_symbols:
                to_cancel.append({"algoId": algo_id, "instId": inst_id})
            else:
                to_keep.append(algo_id)

        if to_cancel:
            log.info(f"Cleaning up {len(to_cancel)} orphaned SL orders "
                     f"(no position on exchange)")
            try:
                client.call_tool("swap_cancel_algo_orders", {"orders": to_cancel})
            except Exception as e:
                log.warning(f"Failed to cancel orphaned orders: {e}")

        # Sync kept algo IDs back into state
        if to_keep:
            updated = False
            for order in result:
                inst_id = order.get("instId", "")
                algo_id = order.get("algoId")
                if algo_id and algo_id in set(to_keep):
                    pos = st.get("positions", {}).get(inst_id)
                    if pos and pos.get("sl_algo_id") != algo_id:
                        pos["sl_algo_id"] = algo_id
                        sl_px = order.get("slTriggerPx")
                        if sl_px:
                            pos["stop_loss_price"] = float(sl_px)
                        updated = True
            if updated:
                state.save(st)
    except Exception as e:
        log.warning(f"Failed to cleanup orphaned orders: {e}")


def _fetch_exchange_positions() -> list[dict]:
    """Fetch all SWAP positions from exchange."""
    try:
        client = get_client()
        wrapper = client.call_tool("swap_get_positions", {"instType": "SWAP"})
        result = extract_data(wrapper)
        if isinstance(result, list):
            return result
    except Exception as e:
        log.warning(f"Failed to fetch exchange positions: {e}")
    return []


def _find_exchange_position(symbol: str, side: str,
                             exchange_positions: list[dict]) -> dict | None:
    """Find matching position on exchange."""
    for p in exchange_positions:
        if p.get("instId") == symbol and p.get("posSide") == side and float(p.get("pos", 0)) > 0:
            return p
    return None


def _get_tick_decimals(symbol: str) -> int:
    """Get decimal precision from instrument tick size."""
    try:
        client = get_client()
        wrapper = client.call_tool("market_get_instruments", {
            "instType": "SWAP", "instId": symbol,
        })
        data = extract_data(wrapper)
        inst = (data[0] if isinstance(data, list) and data else data) if isinstance(data, (list, dict)) else None
        if inst:
            tick_sz = str(inst.get("tickSz", "0.01"))
            decimals = len(tick_sz.rstrip("0").split(".")[1]) if "." in tick_sz else 2
            return max(decimals, 2)
    except Exception:
        pass
    return 2


def _place_exchange_sl(symbol: str, side: str, trigger_price: float,
                       pos_size: int) -> str | None:
    """Place a conditional SL order on exchange. Returns algoId or None."""
    client = get_client()
    close_side = "sell" if side == "long" else "buy"
    decimals = _get_tick_decimals(symbol)

    try:
        wrapper = client.call_tool("swap_place_algo_order", {
            "instId": symbol,
            "tdMode": "cross",
            "side": close_side,
            "posSide": side,
            "ordType": "conditional",
            "sz": str(pos_size),
            "slTriggerPx": str(round(trigger_price, decimals)),
            "slOrdPx": "-1",
        })
        result = extract_data(wrapper)
        if isinstance(result, list) and result:
            algo_id = result[0].get("algoId")
            if algo_id:
                log.info(f"[{symbol}] Exchange SL placed: trigger={trigger_price:.2f}, "
                         f"algoId={algo_id}")
                return algo_id
        log.warning(f"[{symbol}] Exchange SL returned no algoId: {result}")
    except Exception as e:
        log.warning(f"[{symbol}] Failed to place exchange SL: {e}")
    return None


def _cancel_exchange_sl(symbol: str, algo_id: str) -> None:
    """Cancel an exchange SL algo order."""
    if not algo_id:
        return
    client = get_client()
    try:
        client.call_tool("swap_cancel_algo_orders", {
            "orders": [{"algoId": algo_id, "instId": symbol}]
        })
        log.info(f"[{symbol}] Exchange SL cancelled: algoId={algo_id}")
    except Exception as e:
        log.warning(f"[{symbol}] Failed to cancel exchange SL {algo_id}: {e}")


def place_initial_sl(symbol: str, side: str, entry_price: float,
                     source: str | None = None) -> None:
    """Place initial hard SL (-3%) on exchange after opening a position."""
    # Fetch actual position size from exchange
    exchange_positions = _fetch_exchange_positions()
    ex_pos = _find_exchange_position(symbol, side, exchange_positions)
    if not ex_pos:
        log.warning(f"[{symbol}] Cannot place initial SL: position not found on exchange")
        return

    pos_size = int(float(ex_pos.get("pos", 0)))

    if side == "long":
        trigger_price = entry_price * 0.97
    else:
        trigger_price = entry_price * 1.03

    algo_id = _place_exchange_sl(symbol, side, trigger_price, pos_size)
    if algo_id:
        st = state.load()
        pos = st.get("positions", {}).get(symbol)
        if pos:
            pos["sl_algo_id"] = algo_id
            pos["stop_loss_price"] = round(trigger_price, 2)
            state.save(st)


def cancel_position_sl(symbol: str, st: dict) -> None:
    """Cancel exchange SL algo order before manually closing a position."""
    pos = st.get("positions", {}).get(symbol)
    if pos and pos.get("sl_algo_id"):
        _cancel_exchange_sl(symbol, pos["sl_algo_id"])
        pos["sl_algo_id"] = None


def _update_stop_loss(symbol: str, pos: dict, st: dict,
                       exchange_positions: list[dict]) -> None:
    """Update stop loss for a single position."""
    # Check if position still exists on exchange
    ex_pos = _find_exchange_position(symbol, pos["side"], exchange_positions)
    if not ex_pos:
        # Position was closed externally (exchange SL triggered)
        log.info(f"[{symbol}] Position closed externally (exchange SL triggered), cleaning up")
        entry = float(pos.get("entry_price", 0))
        ticker = layer1_data.fetch_ticker(symbol)
        exit_price = float(ticker.get("last", 0)) if ticker else entry
        if entry <= 0:
            log.warning(f"[{symbol}] Invalid entry price, skipping cleanup")
            return
        if pos["side"] == "long":
            pnl_pct = (exit_price - entry) / entry * 100
        else:
            pnl_pct = (entry - exit_price) / entry * 100
        state.add_history(st, {
            "symbol": symbol,
            "side": pos["side"],
            "entry_price": entry,
            "exit_price": exit_price,
            "pnl_pct": round(pnl_pct, 2),
            "highest_pnl": round(float(pos.get("highest_pct", 0)), 2),
            "open_reason": pos.get("open_reason", ""),
            "open_confidence": pos.get("open_confidence", 0),
            "close_reason": "Exchange stop loss triggered",
            "close_type": "stop_loss",
            "opened_at": pos.get("opened_at"),
            "closed_at": st["updated_at"],
            "market_regime": pos.get("market_regime"),
            "vol_regime": pos.get("vol_regime"),
            "indicators_snapshot": pos.get("indicators_snapshot"),
            "source": pos.get("source"),
        })
        state.remove_position(st, symbol)

        # Update self-learning lessons
        try:
            from strategy.lessons import analyze_and_update
            analyze_and_update(st)
        except Exception as e:
            log.warning(f"[{symbol}] Failed to update lessons: {e}")

        return

    pos_size = int(float(ex_pos.get("pos", 0)))
    ticker = layer1_data.fetch_ticker(symbol)
    if not ticker:
        log.warning(f"No ticker data for {symbol}, skipping SL update")
        return

    current_price = float(ticker.get("last", 0))
    entry = float(pos.get("entry_price", 0))
    if not current_price or not entry:
        return

    side = pos["side"]

    # Calculate unrealized PnL %
    if side == "long":
        pnl_pct = (current_price - entry) / entry * 100
    else:
        pnl_pct = (entry - current_price) / entry * 100

    # Track highest PnL for trailing
    highest = float(pos.get("highest_pct", 0))
    if pnl_pct > highest:
        pos["highest_pct"] = pnl_pct

    highest = float(pos.get("highest_pct", 0))

    # Check take profit target
    tp_price = pos.get("take_profit_price")
    if tp_price:
        tp_price = float(tp_price)
        if (side == "long" and current_price >= tp_price) or \
           (side == "short" and current_price <= tp_price):
            log.info(f"[{symbol}] TAKE PROFIT triggered @ {current_price} (target: {tp_price})")
            _execute_take_profit(symbol, pos, st, current_price)
            return

    # Determine lock level from configured thresholds
    locked_profit = 0
    for trigger_pct, lock_pct in config.cfg.STOP_LOSS_LEVELS:
        if highest >= trigger_pct:
            locked_profit = lock_pct
        else:
            break

    # Calculate stop loss price
    if locked_profit > 0:
        if side == "long":
            new_sl = entry * (1 + locked_profit / 100)
        else:
            new_sl = entry * (1 - locked_profit / 100)

        decimals = _get_tick_decimals(symbol)
        new_sl = round(new_sl, decimals)
        old_sl = pos.get("stop_loss_price")
        if old_sl is not None:
            old_sl = float(old_sl)

        if old_sl != new_sl:
            log.info(f"[{symbol}] Trailing SL: {old_sl} -> {new_sl} "
                     f"(highest: {highest:.1f}%, locked: {locked_profit}%)")

            # Cancel old exchange SL and place new one
            old_algo_id = pos.get("sl_algo_id")
            if old_algo_id:
                _cancel_exchange_sl(symbol, old_algo_id)

            algo_id = _place_exchange_sl(symbol, side, new_sl, pos_size)
            pos["sl_algo_id"] = algo_id
            pos["stop_loss_price"] = new_sl

        # SL now managed by exchange, no software trigger needed
    else:
        # No lock yet — hard SL (-3%) is already on exchange
        # Software fallback only if exchange SL is missing
        if not pos.get("sl_algo_id"):
            if side == "long" and current_price < entry * 0.97:
                log.warning(f"[{symbol}] HARD STOP LOSS (software fallback) @ {current_price}")
                _execute_stop_loss(symbol, pos, st)
                return
            elif side == "short" and current_price > entry * 1.03:
                log.warning(f"[{symbol}] HARD STOP LOSS (software fallback) @ {current_price}")
                _execute_stop_loss(symbol, pos, st)
                return


def _execute_take_profit(symbol: str, pos: dict, st: dict, current_price: float) -> None:
    """Execute a take profit close."""
    from execution.trader import _close_position

    signal = {
        "symbol": symbol,
        "action": "close",
        "confidence": 100,
        "reasoning": f"Take profit target reached ({pos.get('take_profit_price')}). "
                     f"Exit @ {current_price}, PnL: {float(pos.get('highest_pct', 0)):+.1f}%",
    }
    _close_position(symbol, signal)


def _execute_stop_loss(symbol: str, pos: dict, st: dict) -> None:
    """Execute a stop loss close (software fallback only)."""
    from execution.trader import _close_position

    signal = {
        "symbol": symbol,
        "action": "close",
        "confidence": 100,
        "reasoning": f"Software stop loss triggered. Entry: {pos.get('entry_price')}, "
                     f"Highest PnL: {float(pos.get('highest_pct', 0)):.1f}%",
    }
    _close_position(symbol, signal)
