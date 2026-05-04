# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Local development (requires: pip install -r requirements.txt)
python main.py --dry-run --once        # Single analysis cycle, no trades, print snapshot
python main.py --demo --once           # Single cycle on OKX demo/sandbox
python main.py --demo --interval 30    # Scheduled mode, demo, every 30 min
python main.py --live                  # Live trading (default interval from .env)

# Docker
cd /opt/web-cluster/trading-bot && sudo docker compose up -d --build
sudo docker logs -f trading-bot        # Follow logs
sudo docker compose down               # Stop and remove
sudo docker restart trading-bot        # Restart (keeps state)
```

## Architecture

AI-powered crypto trading bot. The LLM does not predict prices — it interprets pre-filtered technical data and decides on trade actions.

### Data Flow (per cycle)

```
Circuit Breaker → Daily Screening (if >4h) → Watchlist Status Update → Stop Loss Update
    → [per symbol (SYMBOLS + watchlist): 8-Layer Pipeline → LLM → Signal Parse → Risk Validate → Execute]
    → Clean expired watchlist → State Persist
```

### OKX MCP Integration (`utils/mcp_client.py`)

All exchange communication goes through the OKX MCP server (`okx-trade-mcp` npm package) via stdio transport. The `MCPClient` class:
- Spawns the MCP server as a subprocess
- Runs an asyncio event loop in a background daemon thread
- Bridges sync↔async via `run_coroutine_threadsafe`
- `call_tool(name, arguments)` returns parsed JSON
- `extract_data(wrapper)` unwraps the MCP response envelope: `wrapper["data"]["data"]`

OKX candle format (9 columns): `[ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]`

Balance response structure: `data[0]["details"][0]["ccy"]` (per-currency breakdown inside `details`, not at top level).

### LLM Integration (`main.py`)

Uses **Anthropic Messages API** format via `httpx` (not OpenAI SDK). Endpoint: `LLM_BASE_URL` + `/v1/messages`. Auth header: `x-api-key`. Current setup uses Zhipu GLM-5-Turbo through the Anthropic-compatible endpoint (`https://open.bigmodel.cn/api/anthropic`). Config via env vars: `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`.

**Important**: Zhipu's paid plans (包月/包年) only work on the Anthropic endpoint (`/api/anthropic`), NOT the OpenAI-compatible endpoint (`/api/paas/v4`). Free models like `glm-4-flash` work on both endpoints.

### Eight-Layer Analysis Pipeline (`pipeline/`)

Each layer is a pure function: raw data in, structured conclusion out. Only Layer 1 touches the exchange.

1. **layer1_data** — MCP fetches OHLCV (4H/1H/15m), funding rate, OI, balance, positions, tickers, indicators. Also exposes `screen_oi_change()` and `screen_by_filter()` for the screener.
2. **layer2_indicators** — Hybrid: MCP for EMA/RSI/MACD/BB/Supertrend (8 indicators), pandas-ta for ATR/ADX/OBV/VWAP (4 missing from MCP).
3. **layer3_structure** — Trend direction/alignment, BB position, swing S/R levels, breakout status, supertrend direction. Two entry points: `analyze_structure(df)` and `analyze_from_indicators(ind, ohlcv)`.
4. **layer4_conclusion** — Translates per-timeframe data into natural language conclusions, computes multi-TF consensus (trend + confidence + bias).
5. **layer5_special** — Funding rate, OI, fear/greed proxy, cross-asset correlation (ETH, SOL), orderbook depth, OI trend, trade flow.
6. **layer6_context** — Global market regime (BTC 4H trend), volatility regime, account state.
7. **layer7_assemble** — Orchestrates layers 1-6 (+ layer8 news) into a single snapshot dict.
8. **layer8_news** — Fetches coin-specific news sentiment from OKX news API.

### Strategy: Trend-Following

All symbols (fixed + watchlist) use the same conservative trend-following strategy:
- **4H sets direction, 1H confirms** — both must agree. 15m refines entry timing but is NOT required to align.
- Confidence threshold: `MIN_CONFIDENCE` (default 80%)
- Uses `USER_STRATEGY` prompt template

### Strategy Layer (`strategy/`)

- **risk.py** — Daily drawdown circuit breaker (`DAILY_DRAWDOWN_LIMIT`%), ATR-adjusted position sizing (`MAX_POSITION_PCT`% of capital), signal validation, max 3 concurrent positions (`MAX_POSITIONS`). **Adaptive confidence**: dynamically bumps `MIN_CONFIDENCE` by +5% if a confidence tier shows <40% win rate.
- **prompt.py** — Four-part prompt: OUTPUT_ANCHOR → USER_STRATEGY → CORE_ANALYSIS_DATA → OUTPUT_REINFORCEMENT. Includes self-learning lessons section and close-position context when holding.
- **lessons.py** — Self-learning module. `analyze_and_update(st)` called after every position close. Computes confidence-tier win rates, regime stats, loss patterns, profit erosion lessons, and actionable rules injected into future prompts.
- **signal.py** — Three-stage LLM response parser: direct JSON → codeblock extraction → regex fallback. Actions: `open_long`, `open_short`, `add_long`, `add_short`, `close`, `hold`. **Critical**: `_normalize()` forcefully overrides symbol — LLM sometimes returns wrong symbol in JSON.
- **screener.py** — Dynamic coin screening every 4 hours. Sources from OI movers + high-volume SWAPs. Scores on ADX, RSI, Supertrend, funding rate, OI change. Top N to watchlist. Re-checks ADX each cycle; 3 consecutive weakened or max age → expired. Filters stablecoins and symbols already in `SYMBOLS` or held positions.

### Execution Layer (`execution/`)

- **trader.py** — MCP `swap_place_order` / `swap_close_position` with `tgtCcy: "quote_ccy"`, `tdMode: "cross"`. Account is in hedge mode — `posSide` required on all swap orders. Uses `swap_set_leverage` before opening. Handles 51202 errors (demo mode contract not supported) gracefully. On open: records full metadata (market_regime, vol_regime, indicators_snapshot, source). On close: records history, calls `lessons.analyze_and_update(st)`.
- **stop_loss.py** — 5-level trailing lock with exchange-side algo orders. Uses `_get_tick_decimals()` to dynamically determine SL price precision from the instrument's tick size (critical for low-priced coins like DOGE ~$0.09 where rounding to 2 decimals would place SL above current price). On open: hard SL (-3%). On each cycle: trailing update. Detects exchange-triggered closes. Also provides `sync_state_from_exchange()` and `cleanup_orphaned_orders()` for startup recovery.

### Stop Loss Levels (`STOP_LOSS_LEVELS`)

| Peak PnL | Locked Profit |
|----------|--------------|
| ≥2.2%    | 1%           |
| ≥3.5%    | 2%           |
| ≥5.5%    | 4%           |
| ≥7.5%    | 5.5%         |
| ≥10%     | 8%           |

### State Persistence (`utils/state.py`)

JSON file (`state.json`) survives restarts. Tracks: open positions (with full metadata), trade history (last 500), daily PnL/start balance, watchlist, `lessons`. Mounted as Docker volume. New keys auto-merged from defaults on load.

### Configuration (`config.py` + `.env`)

All tunables via environment variables. CLI flags set **class-level** attributes: `config.Config.DRY_RUN = True` (not `config.cfg.DRY_RUN` — classmethod `validate()` reads `cls.*`).

Key env vars: `SYMBOLS`, `MIN_CONFIDENCE`, `TIMEFRAMES`, `LEVERAGE`, `MAX_POSITION_PCT`, `DAILY_DRAWDOWN_LIMIT`, `CHECK_INTERVAL_MINUTES`, `SCREENING_*`, `STOP_LOSS_LEVELS`, `LLM_*`, `OKX_*`.

## Common Pitfalls

- **String values from exchange/JSON**: MCP responses and `state.json` load all numeric fields as strings. Always `float()` cast values before arithmetic.

- **MCP error wrapping**: OKX MCP wraps failed orders as `ok: true` even when exchange rejected. Always check `sCode` — `sCode: "0"` means success, anything else is an error.

- **State save race condition**: `trader.py` saves state (new position) via `state.load()` + `state.save()`, but `main.py` holds a stale `st` dict. End of `run_cycle()` must reload state before final save.

- **LLM wrong symbol**: LLM sometimes returns a different symbol in JSON than the one being analyzed. `signal.py` `_normalize()` forcefully overrides `signal["symbol"] = symbol` to prevent cross-contamination.

- **Stop loss precision for low-priced coins**: Must use instrument tick size for SL price rounding, not hardcoded 2 decimals. DOGE at $0.098 rounded to 2 decimals = $0.10 (above price).

- **Demo mode 51202**: Some small-cap SWAP contracts reject market orders in demo mode. Bot catches this and skips gracefully.

- **MCP modules**: `mcp_client.py` launches with `--modules market,swap,account,bot.grid,bot.dca,news`. Add new module names for additional MCP tools.

- **Zhipu API endpoint**: Paid plans only work on `/api/anthropic` (Anthropic Messages format), NOT `/api/paas/v4` (OpenAI format). Free models like `glm-4-flash` work on both.

## Key Design Decisions

- **LLM-agnostic**: Anthropic Messages API format via httpx allows swapping providers. Zhipu paid plans use their Anthropic-compatible endpoint.
- **No prediction by LLM**: LLM only sees processed technical conclusions, never raw price data.
- **Single strategy**: All symbols use conservative trend-following. 4H + 1H must align; 15m is advisory only.
- **OKX SWAP only**: USDT-margined perpetual swaps with cross margin mode. Account in hedge mode — `posSide` required on all order calls.
- **Pipeline is stateless**: Layers 1-6 have no side effects. Only Layer 7, strategy, and execution layers mutate state.
- **Self-learning feedback loop**: Trade history → lessons.py → prompt injection + adaptive confidence thresholds. Fully automatic.
- **Screener decouples discovery from entry**: Finds and tracks candidates; existing pipeline + LLM decides when to open. Watchlist coins run through same 8-layer pipeline.

## Dead Code

- **`strategy/accumulation.py`** — Accumulation radar module, no longer imported anywhere. Safe to delete.
