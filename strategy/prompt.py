"""Prompt engineering - 4-layer structured prompt for LLM."""

import json
import config


OUTPUT_ANCHOR = """You are a systematic crypto trading strategist. Your analysis must be grounded entirely in the data provided below. You must NOT rely on any external knowledge, predictions, or gut feelings.

CRITICAL: You MUST respond with ONLY a valid JSON object matching this exact schema. No markdown, no explanation, no extra text.

```json
{
  "action": "open_long | open_short | close | hold | add_long | add_short",
  "symbol": "BTC-USDT-SWAP",
  "confidence": 0-100,
  "reasoning": "brief 1-2 sentence explanation",
  "entry_price": null or number,
  "stop_loss_price": null or number,
  "take_profit_price": null or number,
  "position_size_usdt": null or number,
  "risk_reward_ratio": null or number
}
```

Rules:
- action "hold" = do nothing, no trade
- action "close" = close existing position
- "add_long"/"add_short" = add to existing position
- confidence < 50 should always result in "hold"
- All price fields are optional (null if not specified, system will use market)
- position_size_usdt: your recommended size, null = use system default
"""

USER_STRATEGY = """## Your Trading Strategy Parameters (Trend-Following)

- Risk tolerance: Conservative. Never risk more than {max_position_pct}% of total capital per trade.
- Leverage: {leverage}x maximum.
- Entry: 4H sets direction, 1H confirms — BOTH must agree on direction. 15m refines entry timing but is NOT required to align. If 4H and 1H agree, consider entering even if 15m disagrees.
- Exit: Use dynamic trailing stop. Close on trend reversal confirmed by EMA cross + MACD divergence.
- Position sizing: Scale with volatility (ATR). Lower size in high volatility.
- Market adaptation: In ranging markets, reduce position size by 50%. In strong trends, allow full size.
- Always set stop loss. Default SL below support (long) or above resistance (short).
- Confidence threshold: confidence must be >= 80 for open_long/open_short. Below 80 = hold.
"""

CORE_ANALYSIS_DATA = """
## Complete Market Analysis Snapshot

### Symbol: {symbol}
### Analysis Time: {timestamp}
### Current Price: ${current_price}

---

### Multi-Timeframe Technical Analysis

{multi_tf_details}

---

### Technical Conclusion (Multi-Timeframe Consensus)
- **Overall Trend**: {trend}
- **Confidence**: {confidence}%
- **Bias**: {bias}

{timeframe_summaries}

---

### Special Data
- **Funding Rate**: {funding_rate}
- **Funding Sentiment**: {sentiment}
- **Open Interest**: {oi}
- **Cross-Asset Alignment**: {correlation}
- **Orderbook**: {orderbook}
- **OI Trend**: {oi_trend}
- **Trade Flow**: {trade_flow}
- **Latest News**: {news}

---

### Global Context
- **Market Regime**: {regime}
- **Volatility Regime**: {vol_regime}
- **Account Balance**: ${balance} USDT
- **Available**: ${available} USDT
- **Current Positions**: {positions}
- **Leverage**: {leverage}x
"""

OUTPUT_REINFORCEMENT = """
---

## RESPONSE REQUIREMENTS (REPEATED)

You MUST output ONLY a valid JSON object. No markdown fences, no commentary, no extra text.
The JSON must have exactly these fields:
action, symbol, confidence, reasoning, entry_price, stop_loss_price, take_profit_price, position_size_usdt, risk_reward_ratio

Valid actions: open_long, open_short, close, hold, add_long, add_short
If confidence is below 50, action MUST be "hold".
If there's no clear edge, action MUST be "hold"."""

CLOSE_POSITION_PROMPT = """## Position Closure Request

You currently hold a position in {symbol}:
- Side: {side}
- Entry Price: {entry_price}
- Current Price: {current_price}
- Unrealized PnL: {pnl_pct}%

Should this position be closed or held? Consider the technical analysis above.
Respond with the same JSON schema. Use action "close" to close, "hold" to keep."""


def build_prompt(snapshot: dict) -> str:
    """Build the complete 4-layer prompt from analysis snapshot."""
    symbol = snapshot["symbol"]
    mtf = snapshot.get("multi_timeframe", {})
    conclusion = snapshot.get("conclusion", {})
    special = snapshot.get("special", {})
    context = snapshot.get("context", {})
    consensus = conclusion.get("consensus", {})
    timeframes = conclusion.get("timeframes", {})

    # Multi-TF details
    tf_details = ""
    for tf, data in mtf.items():
        tf_details += f"#### {tf} Timeframe\n"
        tf_details += f"- Close: ${data.get('close', 'N/A')}\n"
        tf_details += f"- Trend: {data.get('trend', 'unknown')} (Strength: {data.get('trend_strength', 'unknown')})\n"
        tf_details += f"- EMA Alignment: {data.get('ema_alignment', 'unknown')}\n"
        tf_details += f"- RSI: {data.get('rsi', 'N/A')}\n"
        tf_details += f"- BB Zone: {data.get('bb_zone', 'unknown')} (Position: {data.get('bb_position', 'N/A')}%)\n"
        tf_details += f"- MACD: {data.get('macd_signal', 'unknown')}, Momentum: {data.get('macd_momentum', 'unknown')}\n"
        tf_details += f"- Supertrend: {data.get('supertrend', 'unknown')}\n"
        tf_details += f"- ADX: {data.get('adx', 'N/A')}\n"
        tf_details += f"- ATR Volatility: {data.get('atr_pct', 'N/A')}%\n"
        tf_details += f"- Supports: {data.get('supports', [])}\n"
        tf_details += f"- Resistances: {data.get('resistances', [])}\n"
        if data.get("breakout", "none") != "none":
            tf_details += f"- **BREAKOUT DETECTED**: {data.get('breakout')}\n"
        tf_details += "\n"

    # Timeframe summaries
    tf_summaries = ""
    for tf, text in timeframes.items():
        tf_summaries += f"**{tf}**: {text}\n\n"

    # Special data
    fr = special.get("funding_rate", {})
    oi = special.get("open_interest", {})
    corr = special.get("correlation", {})
    corr_text = ", ".join(
        f"{s}: {'aligned' if d.get('aligned') else 'divergent'} ({d.get('change_pct', 0)}%)"
        for s, d in corr.items()
    )

    # Orderbook
    ob = special.get("orderbook", {})
    if ob and ob.get("bid_ask_ratio"):
        ob_text = (f"Bid/Ask ratio {ob['bid_ask_ratio']}, "
                   f"Spread: {ob['spread_pct']}%, "
                   f"Bid wall: {ob.get('bid_wall', 'N/A')} ({ob.get('bid_wall_size', 'N/A')}), "
                   f"Ask wall: {ob.get('ask_wall', 'N/A')} ({ob.get('ask_wall_size', 'N/A')})")
    else:
        ob_text = "N/A"

    # OI Trend
    oit = special.get("oi_trend", {})
    if oit and oit.get("signal"):
        oit_text = (f"OI {oit['oi_change_pct']:+.1f}%, "
                    f"Price {oit['price_change_pct']:+.1f}% "
                    f"— {oit['signal']}")
    else:
        oit_text = "N/A"

    # Trade Flow
    tf_data = special.get("trade_flow", {})
    if tf_data and tf_data.get("buy_sell_ratio"):
        tf_text = (f"Buy/Sell ratio {tf_data['buy_sell_ratio']} ({tf_data.get('pressure', 'unknown')}), "
                   f"Avg size: ${tf_data.get('avg_size_usdt', 0):,.0f} USDT")
    else:
        tf_text = "N/A"

    # News
    news_data = snapshot.get("news", {})
    news_headlines = news_data.get("headlines", [])
    if news_headlines:
        news_text = "\n  ".join(news_headlines)
        news_text += f"\n  Overall: {news_data.get('sentiment_summary', 'unknown')}"
    else:
        news_text = "No recent news"

    account = context.get("account", {})
    regime = context.get("market_regime", {})
    vol = context.get("volatility_regime", {})
    positions_text = ", ".join(account.get("open_positions", ["none"]))

    # Check if we have an existing position for this symbol
    from utils import state as state_mod
    st = state_mod.load()
    existing_pos = st.get("positions", {}).get(symbol)

    prompt = OUTPUT_ANCHOR + "\n\n"
    prompt += USER_STRATEGY.format(
        max_position_pct=config.cfg.MAX_POSITION_PCT,
        leverage=config.cfg.LEVERAGE,
    ) + "\n\n"
    prompt += CORE_ANALYSIS_DATA.format(
        symbol=symbol,
        timestamp=snapshot.get("timestamp", "N/A"),
        current_price=snapshot.get("current_price", "N/A"),
        multi_tf_details=tf_details,
        trend=consensus.get("trend", "unknown"),
        confidence=consensus.get("confidence", 0),
        bias=consensus.get("bias", "unknown"),
        timeframe_summaries=tf_summaries,
        funding_rate=f"{fr.get('current', 0)*100:.4f}% (annualized: {fr.get('annualized_pct', 0):.2f}%)" if fr else "N/A",
        sentiment=special.get("sentiment_proxy", "unknown"),
        oi=f"${oi.get('value', 0):,.0f}" if oi else "N/A",
        correlation=corr_text or "N/A",
        regime=f"{regime.get('regime', 'unknown')} (BTC trend: {regime.get('btc_trend', 'unknown')})",
        vol_regime=f"{vol.get('regime', 'unknown')} (ATR: {vol.get('atr_pct', 'N/A')}%)",
        balance=account.get("total_balance_usdt", 0),
        available=account.get("available_usdt", 0),
        positions=positions_text,
        leverage=config.cfg.LEVERAGE,
        orderbook=ob_text,
        oi_trend=oit_text,
        trade_flow=tf_text,
        news=news_text,
    )

    # Add close position context if applicable
    if existing_pos:
        entry = existing_pos.get("entry_price", 0)
        current = snapshot.get("current_price", 0)
        side = existing_pos.get("side", "unknown")
        if entry and current:
            pnl_pct = ((current - entry) / entry * 100) if side == "long" else ((entry - current) / entry * 100)
            prompt += "\n\n" + CLOSE_POSITION_PROMPT.format(
                symbol=symbol,
                side=side,
                entry_price=entry,
                current_price=current,
                pnl_pct=round(pnl_pct, 2),
            )

    prompt += "\n\n" + OUTPUT_REINFORCEMENT

    # Add trading experience from lessons (auto-analyzed) or fallback to raw history
    lessons = st.get("lessons")
    if lessons and lessons.get("total_trades", 0) >= 3:
        from strategy.lessons import format_lessons_for_prompt
        prompt += format_lessons_for_prompt(lessons)
    else:
        # Fallback: show raw recent history when not enough data for lessons
        history = st.get("history", [])
        if history:
            recent = history[-10:]
            wins = [h for h in recent if h.get("pnl_pct", 0) > 0]
            losses = [h for h in recent if h.get("pnl_pct", 0) <= 0]
            win_rate = len(wins) / len(recent) * 100 if recent else 0

            exp_text = f"\n\n## Your Recent Trading Performance\n"
            exp_text += f"- Last {len(recent)} trades: {len(wins)} wins, {len(losses)} losses, win rate: {win_rate:.0f}%\n"

            for h in recent[-5:]:
                ct = h.get("close_type", "unknown")
                pnl = h.get("pnl_pct", 0)
                reason = h.get("open_reason", "N/A")[:80]
                exp_text += f"- {h['symbol']} {h['side']}: {ct} ({pnl:+.2f}%) — Open: {reason}\n"

            stop_losses = [h for h in recent if h.get("close_type") == "stop_loss"]
            if stop_losses:
                exp_text += "\n**Recent Stop Losses (learn from mistakes):**\n"
                for h in stop_losses[-3:]:
                    pnl = h.get("pnl_pct", 0)
                    hp = h.get("highest_pnl", 0)
                    reason = h.get("open_reason", "N/A")[:100]
                    exp_text += f"- {h['symbol']}: entry reason was \"{reason}\" — "
                    exp_text += f"result: {pnl:+.2f}% (was up {hp:+.1f}% before reversal)\n"

            prompt += exp_text

    return prompt
