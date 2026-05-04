"""Trading Bot - main entry point with APScheduler + OKX MCP."""

import argparse
import sys
import time
from datetime import datetime, timezone

import httpx
import json

import config

cfg = config.cfg
from utils.logger import log
from utils import state
from utils.mcp_client import get_client
from pipeline import layer7_assemble
from strategy import risk, prompt, signal
from strategy import screener
from execution import trader, stop_loss


def parse_args():
    parser = argparse.ArgumentParser(description="AI Trading Bot (MCP)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Analyze only, no trades")
    mode.add_argument("--demo", action="store_true", help="Run on OKX demo/sandbox")
    mode.add_argument("--live", action="store_true", help="Run on live exchange")
    parser.add_argument("--once", action="store_true", help="Run once and exit")
    parser.add_argument("--interval", type=int, default=None, help="Override check interval (minutes)")
    return parser.parse_args()


def run_cycle() -> None:
    """Run one complete analysis-trading cycle."""
    log.info("=" * 60)
    log.info(f"Starting cycle at {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC")

    st = state.load()

    # Step 1: Circuit breaker check
    if risk.check_circuit_breaker():
        log.warning("Circuit breaker active - skipping this cycle")
        return

    # Step 2: Daily screening (once per day)
    if screener.should_run_daily(st):
        log.info("Running daily coin screening...")
        screener.run_daily_screening(st)
        state.save(st)

    # Step 3: Update watchlist status (every cycle)
    screener.update_watchlist_status(st)
    screener.clean_watchlist(st)
    state.save(st)

    # Step 4: Update dynamic stop losses
    stop_loss.update_all()

    # Step 5: Build symbol list = SYMBOLS + active watchlist
    symbols = list(cfg.SYMBOLS)
    watchlist_syms = screener.get_watchlist_symbols(st)
    if watchlist_syms:
        log.info(f"Watchlist symbols for this cycle: {watchlist_syms}")
        symbols.extend(watchlist_syms)

    # Step 6: Run pipeline for each symbol
    for symbol in symbols:
        log.info(f"--- Processing {symbol} ---")

        # Run 7-layer pipeline
        snapshot = layer7_assemble.run(symbol)
        if "error" in snapshot:
            log.error(f"Pipeline failed for {symbol}: {snapshot['error']}")
            continue

        # Save snapshot timestamp
        st["last_analysis_ts"] = snapshot["timestamp"]
        st["last_analysis_snapshot"] = {symbol: snapshot}

        if cfg.DRY_RUN:
            _print_dry_run(snapshot)
            continue

        # Step 7: Build prompt and call LLM
        llm_signal = _get_llm_signal(snapshot)
        if llm_signal is None:
            log.error(f"LLM returned no valid signal for {symbol}")
            continue

        # Source detection (screener vs static)
        if snapshot.get("accumulation"):
            llm_signal["source"] = "screener"

        # Step 8: Risk validation
        is_valid, reason = risk.validate_signal(llm_signal)
        if not is_valid:
            log.info(f"Signal rejected for {symbol}: {reason}")
            continue

        # Step 9: Execute
        success = trader.execute(llm_signal)
        if success:
            log.info(f"Signal executed successfully for {symbol}")
        else:
            log.error(f"Signal execution failed for {symbol}")

    # Step 10: Save state (reload to pick up any changes made by trader)
    st = state.load()
    state.save(st)
    log.info("Cycle complete")


def _get_llm_signal(snapshot: dict) -> dict | None:
    """Build prompt, call LLM, parse response."""
    prompt_text = prompt.build_prompt(snapshot)

    # Log key special data for debugging
    special = snapshot.get("special", {})
    news = snapshot.get("news", {})
    sym = snapshot["symbol"]
    log.info(f"[{sym}] Special: ob={special.get('orderbook', {})}, "
             f"oi_trend={special.get('oi_trend', {})}, "
             f"trade_flow={special.get('trade_flow', {})}, "
             f"news={news.get('sentiment_summary', 'N/A')}")

    try:
        log.info(f"Calling LLM ({cfg.LLM_MODEL})...")
        headers = {
            "x-api-key": cfg.LLM_API_KEY,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": cfg.LLM_MODEL,
            "max_tokens": 1024,
            "temperature": 0,
            "messages": [{"role": "user", "content": prompt_text}],
        }
        with httpx.Client(timeout=120) as client:
            resp = client.post(
                f"{cfg.LLM_BASE_URL}/v1/messages",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()

        # Extract text from Anthropic response format
        texts = [b["text"] for b in data.get("content", []) if b.get("type") == "text"]
        response_text = "\n".join(texts)
        log.debug(f"LLM response: {response_text[:300]}")

        return signal.parse(response_text, snapshot["symbol"])

    except Exception as e:
        log.error(f"LLM call failed: {e}")
        return None


def _print_dry_run(snapshot: dict) -> None:
    """Print analysis summary in dry-run mode."""
    sym = snapshot["symbol"]
    price = snapshot.get("current_price", "N/A")
    consensus = snapshot.get("conclusion", {}).get("consensus", {})

    print(f"\n{'='*60}")
    print(f"  DRY RUN ANALYSIS: {sym}")
    print(f"{'='*60}")
    print(f"  Price: ${price}")
    print(f"  Trend: {consensus.get('trend', 'N/A')}")
    print(f"  Confidence: {consensus.get('confidence', 'N/A')}%")
    print(f"  Bias: {consensus.get('bias', 'N/A')}")

    mtf = snapshot.get("multi_timeframe", {})
    for tf, data in mtf.items():
        print(f"\n  [{tf}]")
        print(f"    Close: ${data.get('close', 'N/A')}")
        print(f"    Trend: {data.get('trend', 'N/A')} ({data.get('trend_strength', 'N/A')})")
        print(f"    RSI: {data.get('rsi', 'N/A')}")
        print(f"    BB: {data.get('bb_zone', 'N/A')} ({data.get('bb_position', 'N/A')}%)")
        print(f"    MACD: {data.get('macd_signal', 'N/A')} ({data.get('macd_momentum', 'N/A')})")
        print(f"    Supertrend: {data.get('supertrend', 'N/A')}")

    special = snapshot.get("special", {})
    fr = special.get("funding_rate", {})
    if fr:
        print(f"\n  Funding Rate: {fr.get('current', 0)*100:.4f}%")
    print(f"  Sentiment: {special.get('sentiment_proxy', 'N/A')}")

    ctx = snapshot.get("context", {})
    regime = ctx.get("market_regime", {})
    print(f"  Market Regime: {regime.get('regime', 'N/A')}")
    print(f"{'='*60}\n")


def main():
    args = parse_args()

    # Set runtime mode
    if args.dry_run:
        config.Config.DRY_RUN = True
        log.info("Mode: DRY RUN (analyze only, no trades)")
    elif args.demo:
        config.Config.DEMO_MODE = True
        config.Config.OKX_DEMO = True
        log.info("Mode: DEMO (sandbox trading)")
    elif args.live:
        config.Config.LIVE_MODE = True
        config.Config.OKX_DEMO = False
        log.info("Mode: LIVE TRADING")
    else:
        config.Config.DRY_RUN = True
        log.info("Mode: DRY RUN (default - use --demo or --live)")

    interval = args.interval or cfg.CHECK_INTERVAL_MINUTES

    # Validate config
    try:
        cfg.validate()
    except ValueError as e:
        log.error(f"Config validation failed: {e}")
        sys.exit(1)

    # Initialize MCP client
    log.info("Connecting to OKX MCP server...")
    mcp = get_client()
    try:
        mcp.connect()
        log.info("MCP server connected successfully")
    except Exception as e:
        log.error(f"Failed to connect to MCP server: {e}")
        log.error("Make sure okx-trade-mcp is installed: npm install -g @okx_ai/okx-trade-mcp")
        sys.exit(1)

    # Initialize state
    st = state.load()
    if not st.get("daily_start_balance"):
        from pipeline import layer1_data
        bal = layer1_data.fetch_balance()
        total = float(bal.get("USDT", {}).get("total", 0))
        state.reset_daily(st, total)
        state.save(st)

    # Sync state with exchange positions (handles restart/state loss)
    if not config.cfg.DRY_RUN:
        from execution.stop_loss import sync_state_from_exchange
        sync_state_from_exchange(st)

    # Clean up orphaned SL algo orders from previous runs
    if not config.cfg.DRY_RUN:
        from execution.stop_loss import cleanup_orphaned_orders
        cleanup_orphaned_orders(st)

    log.info(f"Symbols: {cfg.SYMBOLS}")
    log.info(f"Timeframes: {cfg.TIMEFRAMES}")
    log.info(f"Leverage: {cfg.LEVERAGE}x")
    log.info(f"Check interval: {interval} min")
    log.info(f"Screening: enabled={cfg.SCREENING_ENABLED}, top_n={cfg.SCREENING_TOP_N}, "
             f"min_adx={cfg.SCREENING_MIN_ADX}")

    if args.once:
        run_cycle()
        mcp.close()
        return

    # Scheduled mode
    from apscheduler.schedulers.background import BackgroundScheduler

    scheduler = BackgroundScheduler()
    scheduler.add_job(run_cycle, "interval", minutes=interval, id="trading_cycle")
    scheduler.start()

    log.info(f"Scheduler started. Running every {interval} minutes. Press Ctrl+C to stop.")

    # Run immediately on start
    run_cycle()

    try:
        while True:
            time.sleep(60)
    except (KeyboardInterrupt, SystemExit):
        log.info("Shutting down...")
        mcp.close()
        scheduler.shutdown()


if __name__ == "__main__":
    main()
