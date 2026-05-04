"""Daily dynamic coin screening and watchlist tracking."""

import time
from datetime import datetime, timezone, timedelta

import config
from utils.logger import log
from pipeline import layer1_data


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_float(val, default=0.0) -> float:
    """Safely parse a float from MCP indicator values."""
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


# ---------------------------------------------------------------------------
# Decide whether daily screening should run
# ---------------------------------------------------------------------------

def should_run_daily(st: dict) -> bool:
    """Return True if screening has not run in the last 24 hours (or never)."""
    if not config.cfg.SCREENING_ENABLED:
        return False

    last = st.get("last_screening_at")
    if not last:
        return True

    try:
        last_dt = datetime.fromisoformat(last)
    except (ValueError, TypeError):
        return True

    return (datetime.now(timezone.utc) - last_dt) >= timedelta(hours=4)


# ---------------------------------------------------------------------------
# Main daily screening flow
# ---------------------------------------------------------------------------

def run_daily_screening(st: dict) -> list[str]:
    """Run the full screening pipeline and update the watchlist.

    Returns the list of symbols added to the watchlist.
    """
    log.info("Starting daily coin screening...")

    # 1. Gather candidates from two sources
    oi_movers = _fetch_oi_movers()
    volume_leaders = _fetch_volume_leaders()

    # 2. Merge and deduplicate
    seen = set()
    candidates = []
    for item in oi_movers + volume_leaders:
        sym = item.get("instId", "")
        if sym and sym not in seen:
            seen.add(sym)
            candidates.append(item)

    # Exclude already-held positions
    held = set(st.get("positions", {}).keys())
    candidates = [c for c in candidates if c.get("instId", "") not in held]

    # Also exclude static SYMBOLS
    static_syms = set(config.cfg.SYMBOLS)
    candidates = [c for c in candidates if c.get("instId", "") not in static_syms]

    # Limit candidates to check (rate limit protection)
    candidates = candidates[:15]

    if not candidates:
        log.info("No screening candidates found")
        st["last_screening_at"] = datetime.now(timezone.utc).isoformat()
        return []

    log.info(f"Screening {len(candidates)} candidates: "
             f"{[c.get('instId') for c in candidates[:5]]}...")

    # 3. Fetch indicators and score each candidate
    scored = []
    for item in candidates:
        sym = item.get("instId", "")
        result = _evaluate_candidate(sym, item)
        if result:
            scored.append(result)
        time.sleep(0.5)  # rate limit protection

    # 4. Sort by score descending, take top N
    scored.sort(key=lambda x: x["score"], reverse=True)
    top_n = config.cfg.SCREENING_TOP_N
    top_candidates = scored[:top_n]

    # 5. Build new watchlist from trend-screened candidates
    now = datetime.now(timezone.utc).isoformat()
    new_watchlist = []
    added_symbols = set()

    for entry in top_candidates:
        watchlist_entry = {
            "symbol": entry["symbol"],
            "added_at": now,
            "score": entry["score"],
            "indicators": entry["indicators"],
            "status": "tracking",
            "consecutive_weakened": 0,
            "last_checked": now,
        }
        new_watchlist.append(watchlist_entry)
        added_symbols.add(entry["symbol"])
        log.info(f"  [{entry['symbol']}] score={entry['score']:.0f}  "
                 f"ADX={entry['indicators'].get('adx', 'N/A')}  "
                 f"RSI={entry['indicators'].get('rsi', 'N/A')}  "
                 f"ST={entry['indicators'].get('supertrend', 'N/A')}  "
                 f"FR={entry['indicators'].get('funding_rate', 'N/A')}  "
                 f"OI_chg={entry['indicators'].get('oi_change_pct', 'N/A')}")

    if not added_symbols:
        log.info("No candidates met the minimum criteria (ADX >= %.0f)",
                 config.cfg.SCREENING_MIN_ADX)

    # Preserve existing watchlist entries (up to MAX_WATCHLIST_SIZE total)
    MAX_WATCHLIST_SIZE = 6
    for entry in st.get("watchlist", []):
        if (entry["symbol"] not in added_symbols
                and entry["status"] == "tracking"
                and len(new_watchlist) < MAX_WATCHLIST_SIZE):
            new_watchlist.append(entry)

    st["watchlist"] = new_watchlist
    st["last_screening_at"] = now

    log.info(f"Screening complete. Watchlist: {[e['symbol'] for e in new_watchlist]}")
    return list(added_symbols)


# ---------------------------------------------------------------------------
# Candidate evaluation
# ---------------------------------------------------------------------------

def _fetch_oi_movers(limit: int = 30) -> list:
    """Fetch SWAP instruments with significant OI changes (1H bar)."""
    try:
        data = layer1_data.screen_oi_change(instType="SWAP", bar="1H", limit=limit)
        return data if isinstance(data, list) else []
    except Exception as e:
        log.error(f"Failed to fetch OI movers: {e}")
        return []


def _fetch_volume_leaders(limit: int = 30) -> list:
    """Fetch high-volume SWAP instruments."""
    try:
        data = layer1_data.screen_by_filter(
            instType="SWAP",
            minVolUsd24h="50000000",
            sortBy="volUsd24h",
            limit=limit,
        )
        return data if isinstance(data, list) else []
    except Exception as e:
        log.error(f"Failed to fetch volume leaders: {e}")
        return []


def _evaluate_candidate(symbol: str, market_data: dict) -> dict | None:
    """Fetch indicators for a candidate and compute its score.

    Returns a dict with symbol, score, and indicators, or None if data unavailable.
    """
    # Liquidity filter: skip low-volume instruments
    vol_usd_24h = _parse_float(market_data.get("volUsd24h"))
    if vol_usd_24h < config.cfg.SCREENING_MIN_VOLUME_USD:
        log.debug(f"[{symbol}] Skipping - low volume: {vol_usd_24h:,.0f} USD < {config.cfg.SCREENING_MIN_VOLUME_USD:,.0f}")
        return None

    # Fetch daily indicators
    adx_data = layer1_data.get_indicator(symbol, "adx", "1Dutc")
    rsi_data = layer1_data.get_indicator(symbol, "rsi", "1Dutc")
    st_data = layer1_data.get_indicator(symbol, "supertrend", "1Dutc")

    # Fetch funding rate
    fr_data = layer1_data.fetch_funding_rate(symbol)

    # Extract values
    adx_val = None
    if adx_data and isinstance(adx_data, dict):
        vals = adx_data.get("values", {})
        adx_val = _parse_float(vals.get("1") or vals.get("14") or vals.get(list(vals.keys())[0]) if vals else None)

    rsi_val = None
    if rsi_data and isinstance(rsi_data, dict):
        vals = rsi_data.get("values", {})
        rsi_val = _parse_float(vals.get("1") or vals.get("14") or vals.get(list(vals.keys())[0]) if vals else None)

    supertrend_dir = None
    if st_data and isinstance(st_data, dict):
        vals = st_data.get("values", {})
        # Supertrend returns direction info in values
        if vals:
            st_val = list(vals.values())[0] if vals else None
            if st_val is not None:
                st_str = str(st_val).lower()
                if "bull" in st_str or "up" in st_str:
                    supertrend_dir = "bullish"
                elif "bear" in st_str or "down" in st_str:
                    supertrend_dir = "bearish"
                else:
                    supertrend_dir = "neutral"

    funding_rate = None
    if fr_data and isinstance(fr_data, dict):
        funding_rate = _parse_float(fr_data.get("fundingRate"))

    # OI change from market_data
    oi_change_pct = _parse_float(market_data.get("oiDeltaPct"))

    # If essential data is missing, skip
    if adx_val is None:
        log.debug(f"[{symbol}] Skipping - ADX data unavailable")
        return None

    indicators = {
        "adx": round(adx_val, 2),
        "rsi": round(rsi_val, 2) if rsi_val is not None else None,
        "supertrend": supertrend_dir,
        "funding_rate": funding_rate,
        "oi_change_pct": round(oi_change_pct, 2) if oi_change_pct else None,
        "vol_usd_24h": vol_usd_24h,
    }

    score = _score_candidate(indicators)

    return {
        "symbol": symbol,
        "score": score,
        "indicators": indicators,
    }


def _score_candidate(indicators: dict) -> float:
    """Score a candidate based on its indicators.

    Min threshold: ADX must be >= SCREENING_MIN_ADX (default 25).
    If ADX is below threshold, score = 0 regardless of other factors.
    """
    adx = indicators.get("adx", 0)
    min_adx = config.cfg.SCREENING_MIN_ADX

    # Hard requirement: ADX must be above threshold
    if adx < min_adx:
        return 0.0

    score = 0.0

    # ADX scoring (trend strength)
    if adx >= 40:
        score += 40
    elif adx >= 25:
        score += 30

    # RSI scoring (avoid overbought/oversold)
    rsi = indicators.get("rsi")
    if rsi is not None:
        if 35 <= rsi <= 65:
            score += 20
        elif (20 <= rsi < 35) or (65 < rsi <= 80):
            score += 10

    # Supertrend direction (clear trend signal)
    st = indicators.get("supertrend")
    if st in ("bullish", "bearish"):
        score += 20

    # Funding rate (not too extreme)
    fr = indicators.get("funding_rate")
    if fr is not None:
        # Annualized funding = 3 * 8h * rate * 365
        annualized = abs(fr) * 3 * 365 * 100
        if annualized <= 5:
            score += 15
        elif annualized > 30:
            score -= 20

    # OI change (momentum confirmation)
    oi_chg = indicators.get("oi_change_pct")
    if oi_chg is not None and abs(oi_chg) >= 3:
        score += 10

    return max(0.0, score)


# ---------------------------------------------------------------------------
# Watchlist management (called every cycle)
# ---------------------------------------------------------------------------

def get_watchlist_symbols(st: dict) -> list[str]:
    """Return symbols with status 'tracking' from the watchlist."""
    return [
        entry["symbol"]
        for entry in st.get("watchlist", [])
        if entry.get("status") == "tracking"
    ]


def update_watchlist_status(st: dict) -> None:
    """Re-check watchlist entries and update their status.

    - If still meets min criteria: reset consecutive_weakened counter
    - If weakened: increment consecutive_weakened
    - If consecutive_weakened >= threshold: mark as 'expired'
    """
    if not config.cfg.SCREENING_ENABLED:
        return

    watchlist = st.get("watchlist", [])
    if not watchlist:
        return

    now = datetime.now(timezone.utc)
    threshold = config.cfg.SCREENING_WEAKENED_THRESHOLD
    max_age_days = config.cfg.SCREENING_MAX_WATCHLIST_AGE_DAYS

    for entry in watchlist:
        if entry.get("status") != "tracking":
            continue

        symbol = entry["symbol"]

        # Check max age
        try:
            added_dt = datetime.fromisoformat(entry.get("added_at", now.isoformat()))
            age_days = (now - added_dt).days
        except (ValueError, TypeError):
            age_days = 0

        if age_days >= max_age_days:
            log.info(f"[Watchlist] {symbol} expired (on list for {age_days} days)")
            entry["status"] = "expired"
            entry["last_checked"] = now.isoformat()
            continue

        # Re-check ADX (lightweight check, one indicator only)
        adx_data = layer1_data.get_indicator(symbol, "adx", "1Dutc")
        adx_val = None
        if adx_data and isinstance(adx_data, dict):
            vals = adx_data.get("values", {})
            adx_val = _parse_float(
                vals.get("1") or vals.get("14") or
                (vals.get(list(vals.keys())[0]) if vals else None)
            )

        entry["last_checked"] = now.isoformat()

        if adx_val is not None and adx_val >= config.cfg.SCREENING_MIN_ADX:
            entry["consecutive_weakened"] = 0
            # Update stored ADX value
            entry["indicators"]["adx"] = round(adx_val, 2)
        else:
            entry["consecutive_weakened"] = entry.get("consecutive_weakened", 0) + 1
            log.debug(f"[Watchlist] {symbol} weakened ({entry['consecutive_weakened']}/{threshold})")

        if entry["consecutive_weakened"] >= threshold:
            log.info(f"[Watchlist] {symbol} removed (weakened {entry['consecutive_weakened']} consecutive times)")
            entry["status"] = "expired"

        time.sleep(0.3)  # light rate limit protection


def clean_watchlist(st: dict) -> None:
    """Remove expired/watched entries from the watchlist to keep it clean."""
    st["watchlist"] = [
        entry for entry in st.get("watchlist", [])
        if entry.get("status") == "tracking"
    ]
