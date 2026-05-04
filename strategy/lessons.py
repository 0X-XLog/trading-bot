"""Self-learning module — analyzes trade history and generates lessons."""

from datetime import datetime, timezone

from utils.logger import log
from utils import state


def analyze_and_update(st: dict) -> None:
    """Analyze full trade history and update lessons. Call after each close."""
    history = st.get("history", [])
    if len(history) < 3:
        log.debug("Not enough trades for lessons analysis (<3)")
        return

    try:
        lessons = _compute_lessons(history)
        st["lessons"] = lessons
        log.info(f"[LESSONS] Updated from {lessons['total_trades']} trades | "
                 f"win rate: {lessons['overall_win_rate']:.0%} | "
                 f"rules: {len(lessons['rules'])}")
    except Exception as e:
        log.warning(f"[LESSONS] Analysis failed: {e}")


def _compute_lessons(history: list[dict]) -> dict:
    """Core analysis — confidence tiers, loss patterns, rules."""
    total = len(history)
    wins = [h for h in history if h.get("pnl_pct", 0) > 0]
    overall_win_rate = len(wins) / total if total > 0 else 0

    # 1. Confidence tiers
    confidence_tiers = _analyze_confidence_tiers(history)

    # 2. Market regime performance
    regime_stats = _analyze_regime(history)

    # 3. Source performance (static vs screener)
    source_stats = _analyze_source(history)

    # 4. Loss patterns
    loss_patterns = _find_loss_patterns(history)

    # 5. Drawback lessons (highest_pnl vs final pnl)
    drawback_lessons = _analyze_drawbacks(history)

    # 6. Generate actionable rules
    rules = _generate_rules(confidence_tiers, regime_stats, source_stats,
                             loss_patterns, drawback_lessons)

    return {
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "total_trades": total,
        "overall_win_rate": round(overall_win_rate, 3),
        "confidence_tiers": confidence_tiers,
        "regime_stats": regime_stats,
        "source_stats": source_stats,
        "loss_patterns": loss_patterns,
        "drawback_lessons": drawback_lessons,
        "rules": rules,
    }


def _analyze_confidence_tiers(history: list[dict]) -> dict:
    """Group trades by confidence tier and compute win rates."""
    tiers = {}
    for h in history:
        conf = h.get("open_confidence", 0) or 0
        tier_key = _conf_to_tier(conf)

        if tier_key not in tiers:
            tiers[tier_key] = {"trades": 0, "wins": 0, "win_rate": 0}

        tiers[tier_key]["trades"] += 1
        if h.get("pnl_pct", 0) > 0:
            tiers[tier_key]["wins"] += 1

    for k, v in tiers.items():
        if v["trades"] > 0:
            v["win_rate"] = round(v["wins"] / v["trades"], 3)

    return tiers


def _analyze_regime(history: list[dict]) -> dict:
    """Win rate by market_regime field (trending vs ranging)."""
    regimes = {}
    for h in history:
        regime = h.get("market_regime", "unknown")
        if regime == "unknown":
            continue

        if regime not in regimes:
            regimes[regime] = {"trades": 0, "wins": 0, "win_rate": 0}

        regimes[regime]["trades"] += 1
        if h.get("pnl_pct", 0) > 0:
            regimes[regime]["wins"] += 1

    for k, v in regimes.items():
        if v["trades"] > 0:
            v["win_rate"] = round(v["wins"] / v["trades"], 3)

    return regimes


def _analyze_source(history: list[dict]) -> dict:
    """Win rate by source (static vs screener)."""
    sources = {}
    for h in history:
        src = h.get("source", "unknown")
        if src == "unknown":
            continue

        if src not in sources:
            sources[src] = {"trades": 0, "wins": 0, "win_rate": 0}

        sources[src]["trades"] += 1
        if h.get("pnl_pct", 0) > 0:
            sources[src]["wins"] += 1

    for k, v in sources.items():
        if v["trades"] > 0:
            v["win_rate"] = round(v["wins"] / v["trades"], 3)

    return sources


def _find_loss_patterns(history: list[dict]) -> list[str]:
    """Identify common patterns among losing trades."""
    patterns = []
    losses = [h for h in history if h.get("pnl_pct", 0) <= 0]

    if not losses:
        return patterns

    # Low confidence losses
    low_conf_losses = [h for h in losses if (h.get("open_confidence", 0) or 0) < 80]
    if len(low_conf_losses) >= 2:
        lc_total = len(low_conf_losses)
        lc_rate = len(low_conf_losses) / len(losses) * 100
        patterns.append(
            f"Low confidence (<80%) trades: {lc_rate:.0f}% of losses ({lc_total}/{len(losses)})"
        )

    # Large ATR losses
    high_vol_losses = [h for h in losses if (h.get("vol_regime") or "") == "high"]
    if len(high_vol_losses) >= 2:
        patterns.append(
            f"High volatility losses: {len(high_vol_losses)} trades, consider reducing size"
        )

    # Ranging market losses
    ranging_losses = [h for h in losses if (h.get("market_regime") or "") == "ranging"]
    if len(ranging_losses) >= 2:
        patterns.append(
            f"Ranging market losses: {len(ranging_losses)} trades, avoid or reduce size"
        )

    # Extreme funding rate
    extreme_fr_losses = [h for h in losses if (h.get("indicators_snapshot", {}).get("funding_rate") or 0) > 0.001]
    if len(extreme_fr_losses) >= 2:
        patterns.append(
            f"Extreme funding rate losses: {len(extreme_fr_losses)} trades"
        )

    # Screener coin losses
    screener_losses = [h for h in losses if h.get("source") == "screener"]
    if len(screener_losses) >= 2:
        patterns.append(
            f"Screener coin losses: {len(screener_losses)}, need extra confirmation"
        )

    return patterns


def _analyze_drawbacks(history: list[dict]) -> list[str]:
    """Find trades where profit evaporated (high highest_pnl but low final pnl)."""
    lessons = []
    for h in history:
        highest = h.get("highest_pnl", 0)
        final = h.get("pnl_pct", 0)
        if highest >= 3 and final < highest * 0.3:
            gap = highest - final
            lessons.append(
                f"{h['symbol']}: was up {highest:+.1f}%, closed at {final:+.1f}% "
                f"(gave back {gap:.1f}%)"
            )

    return lessons


def _generate_rules(confidence_tiers: dict, regime_stats: dict,
                    source_stats: dict, loss_patterns: list[str],
                    drawback_lessons: list[str]) -> list[str]:
    """Generate actionable rules from patterns."""
    rules = []

    # Rule: prefer higher confidence
    for tier_key in sorted(confidence_tiers.keys()):
        data = confidence_tiers[tier_key]
        if data.get("trades", 0) >= 3 and data.get("win_rate", 0) < 0.4:
            rules.append(f"Avoid confidence tier {tier_key}%: {data['win_rate']:.0%} win rate")

    # Rule: prefer good tiers
    for tier_key in sorted(confidence_tiers.keys(), reverse=True):
        data = confidence_tiers[tier_key]
        if data.get("trades", 0) >= 3 and data.get("win_rate", 0) >= 0.7:
            low = tier_key.split("-")[0]
            rules.append(f"Prefer confidence >= {low}% (win rate {data['win_rate']:.0%})")
            break

    # Rule: ranging market caution
    ranging = regime_stats.get("ranging", {})
    if ranging.get("trades", 0) >= 3 and ranging.get("win_rate", 0) < 0.4:
        rules.append("In ranging markets, reduce position size or hold")

    # Rule: screener caution
    screener = source_stats.get("screener", {})
    if screener.get("trades", 0) >= 3 and screener.get("win_rate", 0) < 0.4:
        rules.append("Screener coins need higher confidence (85%+) or extra confirmation")

    # Rule: take profit earlier
    if len(drawback_lessons) >= 3:
        rules.append("Take profit earlier — too many trades give back most of their gains")

    return rules


def _conf_to_tier(confidence: float) -> str:
    """Map confidence value to tier key like '80-90'."""
    if confidence >= 90:
        return "90-100"
    if confidence >= 80:
        return "80-90"
    if confidence >= 70:
        return "70-80"
    if confidence >= 60:
        return "60-70"
    return "50-60"


def format_lessons_for_prompt(lessons: dict) -> str:
    """Format lessons dict into a concise prompt section."""
    if not lessons:
        return ""

    total = lessons.get("total_trades", 0)
    wr = lessons.get("overall_win_rate", 0)
    wins_count = int(total * wr)
    text = f"\n\n## Trading Experience & Rules (auto-generated from {total} trades)\n"
    text += f"- Overall win rate: {wr:.0%} ({wins_count}/{total})\n"

    # Confidence calibration
    tiers = lessons.get("confidence_tiers", {})
    if tiers:
        text += "- Confidence calibration:\n"
        for tier_key in sorted(tiers.keys(), reverse=True):
            data = tiers[tier_key]
            if data.get("trades", 0) < 1:
                continue
            wr_t = data["win_rate"]
            trades_t = data["trades"]
            wins_t = data["wins"]
            if wr_t >= 0.65:
                status = "OK"
            elif wr_t < 0.4:
                status = "UNDERPERFORMING - avoid"
            else:
                status = "marginal"
            text += f"  - {tier_key}%: {wr_t:.0%} win rate ({wins_t}/{trades_t}) [{status}]\n"

    # Active rules
    rules = lessons.get("rules", [])
    if rules:
        text += "- Active rules:\n"
        for i, rule in enumerate(rules, 1):
            text += f"  {i}. {rule}\n"

    # Recent drawback lessons
    drawbacks = lessons.get("drawback_lessons", [])
    if drawbacks:
        text += "- Recent profit erosion (learn to take profit earlier):\n"
        for d in drawbacks[-3:]:
            text += f"  - {d}\n"

    return text
