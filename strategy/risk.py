"""Risk management module - circuit breaker, VaR, position sizing."""

from utils import state
from utils.logger import log
from pipeline import layer1_data
import config


def check_circuit_breaker() -> bool:
    """
    Check if daily drawdown exceeds limit.
    Returns True if trading should be HALTED (circuit breaker triggered).
    """
    st = state.load()
    limit = config.cfg.DAILY_DRAWDOWN_LIMIT

    daily_start = st.get("daily_start_balance", 0)
    if daily_start <= 0:
        return False

    balance = layer1_data.fetch_balance()
    current_total = float(balance.get("USDT", {}).get("total", 0))
    if current_total <= 0:
        return False

    drawdown_pct = (daily_start - current_total) / daily_start * 100
    log.info(f"Daily drawdown check: {drawdown_pct:.2f}% (limit: {limit}%)")

    if drawdown_pct >= limit:
        log.warning(f"CIRCUIT BREAKER TRIGGERED: drawdown {drawdown_pct:.2f}% >= {limit}%")
        return True

    return False


def get_position_size(symbol: str, atr: float | None) -> float:
    """
    Calculate safe position size based on risk parameters.
    Returns max USDT amount to risk on this trade.
    """
    balance = layer1_data.fetch_balance()
    total_usdt = float(balance.get("USDT", {}).get("total", 0))
    if total_usdt <= 0:
        return 0

    max_pct = config.cfg.MAX_POSITION_PCT / 100.0
    max_amount = total_usdt * max_pct

    # Adjust by ATR volatility: higher volatility = smaller position
    if atr and atr > 0:
        ticker = layer1_data.fetch_ticker(symbol)
        if ticker:
            price = ticker.get("last", 0)
            if price > 0:
                atr_pct = atr / price
                # Normalize: target ~2% ATR, scale inversely
                vol_factor = max(0.3, min(2.0 / max(atr_pct * 100, 0.1), 1.0))
                max_amount *= vol_factor

    log.info(f"Position sizing: total={total_usdt:.2f}, max_amount={max_amount:.2f}")
    return round(max_amount, 2)


def validate_signal(signal: dict) -> tuple[bool, str]:
    """
    Validate a trading signal against risk rules.
    Returns (is_valid, reason).
    """
    if not signal:
        return False, "empty signal"

    action = signal.get("action")
    if action not in ("open_long", "open_short", "close", "hold", "add_long", "add_short"):
        return False, f"invalid action: {action}"

    if action == "hold":
        return True, "hold - no action needed"

    # Check max open positions
    st = state.load()
    positions = st.get("positions", {})
    symbol = signal.get("symbol", "")

    if action in ("open_long", "open_short") and symbol in positions:
        return False, f"already have position in {symbol}"

    if action in ("add_long", "add_short") and symbol not in positions:
        return False, f"no existing position to add to in {symbol}"

    # Max concurrent open positions
    MAX_POSITIONS = 3
    open_count = len([s for s, p in positions.items() if p.get("side")])
    if action in ("open_long", "open_short") and open_count >= MAX_POSITIONS:
        return False, f"max {MAX_POSITIONS} positions already open ({open_count})"

    # Check confidence threshold (with dynamic calibration from lessons)
    confidence = signal.get("confidence", 0)
    if action != "close":
        calibrated_min = config.cfg.MIN_CONFIDENCE
        lessons = st.get("lessons", {})
        if lessons:
            tiers = lessons.get("confidence_tiers", {})
            for tier, data in tiers.items():
                if data.get("trades", 0) >= 3 and data.get("win_rate", 1) < 0.4:
                    tier_low = int(tier.split("-")[0])
                    if tier_low >= calibrated_min:
                        calibrated_min = tier_low + 5
                        log.info(f"Dynamic confidence bump: "
                                 f"{config.cfg.MIN_CONFIDENCE}% -> {calibrated_min}% "
                                 f"(tier {tier} win rate {data['win_rate']:.0%})")
                        break

        if confidence < calibrated_min:
            return False, f"low confidence ({confidence}%), below {calibrated_min}% threshold"

    return True, "ok"
