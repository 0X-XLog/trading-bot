"""Accumulation radar - detect smart money accumulation patterns via OKX APIs.

Scoring dimensions (0-100 composite):
  1. Dark Flow (0-45): OI changing significantly but price staying flat
  2. Sideways Bonus (0-25): Price in narrow range + dark flow = classic accumulation
  3. Short Fuel (0-20): Negative funding rate = shorts paying = squeeze potential
  4. Market Tier (0-10): Prefer mid-cap over mega-cap or illiquid micro-cap

Strategies:
  - "ambush" (埋伏): Dark flow + sideways → smart money quietly accumulating
  - "chase_long" (追多): OI rising + price rising → confirmed bullish momentum
  - "distribution_warning": OI falling + price flat → potential distribution
"""

import time

from pipeline import layer1_data
from utils.logger import log

# Stablecoins to exclude from screening
STABLECOINS = frozenset({
    "USDT", "USDC", "DAI", "TUSD", "USDD", "FDUSD", "BUSD", "SUSD",
    "UST", "PYUSD", "CRVUSD", "USDP", "GHO", "FRAX", "LUSD", "DOLA",
})


def is_stablecoin(symbol: str) -> bool:
    """Check if a SWAP symbol's base currency is a stablecoin."""
    parts = symbol.split("-")
    return parts[0] in STABLECOINS if parts else False


def _safe_float(val, default=0.0) -> float:
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def run_accumulation_scan() -> list[dict]:
    """Scan for accumulation patterns across SWAP instruments.

    Uses market_filter_oi_change as the primary data source, then enriches
    each candidate with funding rate for short fuel assessment.

    Returns list of candidates sorted by accumulation score, each with:
      symbol, accumulation_score, strategy, dark_flow, sideways, short_fuel, market_tier
    """
    log.info("Running accumulation radar scan...")

    # Fetch candidate pool: instruments with significant OI changes (4H window)
    oi_movers = layer1_data.screen_oi_change(
        instType="SWAP", bar="4H", limit=50, minOiUsd="5000000",
    )

    if not oi_movers:
        log.info("No OI movers found for accumulation scan")
        return []

    # Filter out stablecoins and static symbols
    import config
    static_syms = set(config.cfg.SYMBOLS)
    held = set()
    try:
        from utils import state
        st = state.load()
        held = set(st.get("positions", {}).keys())
    except Exception:
        pass

    candidates = []
    for item in oi_movers:
        sym = item.get("instId", "")
        if not sym or is_stablecoin(sym) or sym in static_syms or sym in held:
            continue
        candidates.append(item)

    if not candidates:
        log.info("No non-stablecoin OI movers for accumulation scan")
        return []

    log.info(f"Accumulation scan: {len(candidates)} candidates (stablecoins excluded)")

    # Score each candidate (with rate limit protection)
    scored = []
    for item in candidates:
        sym = item.get("instId", "")
        result = _score_accumulation(sym, item)
        if result and result["accumulation_score"] > 0:
            scored.append(result)
        time.sleep(0.3)

    # Sort by score descending
    scored.sort(key=lambda x: x["accumulation_score"], reverse=True)

    if scored:
        log.info(f"Accumulation scan found {len(scored)} signals:")
        for s in scored[:5]:
            log.info(f"  [{s['symbol']}] score={s['accumulation_score']:.0f} "
                     f"strategy={s['strategy']} "
                     f"dark_flow={s['dark_flow']['signal']} "
                     f"sideways={s['sideways']['is_sideways']} "
                     f"fuel={s['short_fuel']['fuel_level']}")

    return scored[:10]


def _score_accumulation(symbol: str, oi_mover_data: dict) -> dict | None:
    """Score a single symbol for accumulation patterns.

    Uses data from market_filter_oi_change (already fetched) + one funding rate call.
    """
    # --- Dark Flow Detection (core signal) ---
    oi_delta_pct = _safe_float(oi_mover_data.get("oiDeltaPct"))
    price_chg_24h = _safe_float(oi_mover_data.get("chg24hPct", 0))

    # Approximate 4H price change as 1/6 of 24H change
    price_chg_bar = price_chg_24h / 6.0

    oi_threshold = 3.0   # OI change > 3% is significant
    price_threshold = 1.5  # Price change < 1.5% in same period = "flat"

    if abs(oi_delta_pct) >= oi_threshold:
        if abs(price_chg_bar) <= price_threshold:
            # OI moving but price flat → dark flow
            dark_flow_signal = "bullish_dark_flow" if oi_delta_pct > 0 else "bearish_dark_flow"
        elif oi_delta_pct > 0 and price_chg_bar > price_threshold:
            dark_flow_signal = "momentum_long"
        elif oi_delta_pct < 0 and price_chg_bar < -price_threshold:
            dark_flow_signal = "momentum_short"
        else:
            dark_flow_signal = "divergent"
    else:
        dark_flow_signal = "normal"

    # --- Short Fuel Assessment (funding rate) ---
    funding_data = layer1_data.fetch_funding_rate(symbol)
    fr_val = 0.0
    if funding_data and isinstance(funding_data, dict):
        fr_val = _safe_float(funding_data.get("fundingRate"))

    annualized = abs(fr_val) * 3 * 365 * 100
    if fr_val < -0.0003:
        fuel_level = "high"       # Shorts paying heavily → squeeze fuel
    elif fr_val < -0.0001:
        fuel_level = "moderate"
    elif fr_val > 0.0005:
        fuel_level = "long_heat"  # Longs paying → overheated, risky
    else:
        fuel_level = "neutral"

    # --- Sideways Detection (24h price range as proxy) ---
    is_sideways = abs(price_chg_24h) <= 3.0  # < 3% in 24H = relatively sideways

    # --- Market Tier (volume-based proxy) ---
    vol_24h = _safe_float(oi_mover_data.get("volUsd24h"))
    if vol_24h > 500_000_000:
        market_tier = "large_cap"
    elif vol_24h > 100_000_000:
        market_tier = "mid_cap"
    elif vol_24h > 30_000_000:
        market_tier = "small_cap"
    else:
        market_tier = "micro_cap"

    # --- Composite Scoring ---
    score = 0.0
    strategy = "none"

    # Dark flow score (0-45)
    if dark_flow_signal == "bullish_dark_flow":
        score += 45
        strategy = "ambush"
    elif dark_flow_signal == "momentum_long":
        score += 35
        strategy = "chase_long"
    elif dark_flow_signal == "bearish_dark_flow":
        score += 20
        strategy = "distribution_warning"
    elif dark_flow_signal == "momentum_short":
        score += 15
        strategy = "momentum_short"

    # Sideways bonus (0-25)
    if is_sideways and dark_flow_signal == "bullish_dark_flow":
        score += 25   # Sideways + dark flow = classic accumulation setup
    elif is_sideways and dark_flow_signal == "momentum_long":
        score += 10   # Mild bonus for sideways + momentum
    elif is_sideways:
        score += 5

    # Short fuel bonus (0-20)
    if fuel_level == "high":
        score += 20
    elif fuel_level == "moderate":
        score += 10
    elif fuel_level == "long_heat":
        score -= 10   # Penalize overheated longs

    # Market tier bonus (0-10)
    if market_tier == "mid_cap":
        score += 10
    elif market_tier == "large_cap":
        score += 5
    # small_cap and micro_cap get no bonus (higher risk)

    score = max(0.0, min(100.0, score))

    if score < 30:
        return None  # Not interesting enough

    return {
        "symbol": symbol,
        "accumulation_score": round(score, 1),
        "strategy": strategy,
        "dark_flow": {
            "oi_change_pct": round(oi_delta_pct, 2),
            "price_change_pct": round(price_chg_24h, 2),
            "signal": dark_flow_signal,
        },
        "sideways": {
            "price_chg_24h": round(price_chg_24h, 2),
            "is_sideways": is_sideways,
        },
        "short_fuel": {
            "funding_rate": round(fr_val, 6),
            "annualized_pct": round(annualized, 2),
            "fuel_level": fuel_level,
        },
        "market_tier": market_tier,
        "vol_usd_24h": round(vol_24h, 0),
    }
