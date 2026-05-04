# 🤖 AI Trading Bot

> **AI-powered crypto trading bot** that uses LLMs to interpret technical analysis and make trading decisions on OKX perpetual swaps.
> 基于大语言模型的加密货币自动交易机器人，通过解读技术分析数据在 OKX 永续合约上进行自动化交易。

---

## ✨ Features / 特性

- 🧠 **LLM-Driven Decisions** — AI interprets pre-analyzed technical data, never raw prices / AI 解读已处理的技术数据，而非直接预测价格
- 📊 **8-Layer Analysis Pipeline** — Comprehensive multi-timeframe analysis (4H/1H/15m) / 全面的多时间维度分析
- 🛡️ **Smart Risk Management** — Daily drawdown circuit breaker, ATR-based position sizing, 5-level trailing lock / 日亏损熔断、ATR仓位计算、5级止盈锁定
- 🔍 **Auto Screener** — Dynamically discovers coins via OI movers + high volume / 通过持仓量异动+高成交量自动筛选币种
- 📰 **News Sentiment** — Fetches coin-specific news via OKX API / 获取币种相关新闻情绪
- 🎓 **Self-Learning** — Analyzes trade history, generates lessons, injects into future prompts / 分析交易历史，自动生成经验教训
- 🔌 **OKX MCP Integration** — All exchange communication via OKX MCP server / 通过 OKX MCP 服务与交易所通信
- 🐳 **Docker Ready** — One-command deployment / 一键部署

---

## 🏗️ Architecture / 架构

```
┌──────────────────────────────────────────────────────────┐
│                    Main Loop (15-30 min)                   │
├──────────────────────────────────────────────────────────┤
│  Circuit Breaker → Screening (4h) → Watchlist → SL Update│
│                          ↓                                │
│  ┌──────────── 8-Layer Pipeline (per symbol) ──────────┐ │
│  │ L1: Data Fetch    (OHLCV, OI, Funding, Balance)     │ │
│  │ L2: Indicators    (12 technical indicators)          │ │
│  │ L3: Structure     (Trend, S/R, Breakout, Supertrend) │ │
│  │ L4: Conclusion    (Multi-TF consensus)               │ │
│  │ L5: Special       (Funding, OI, Fear/Greed, Corr.)  │ │
│  │ L6: Context       (BTC trend, Vol regime, Account)   │ │
│  │ L7: Assembly      (Combine all layers)               │ │
│  │ L8: News          (Coin-specific sentiment)          │ │
│  └──────────────────────────────────────────────────────┘ │
│                          ↓                                │
│  ┌──────────── Strategy Layer ─────────────────────────┐ │
│  │ Prompt Builder → LLM (GLM) → Signal Parser → Risk  │ │
│  │ Position Sizing → Lessons Update                    │ │
│  └──────────────────────────────────────────────────────┘ │
│                          ↓                                │
│  ┌──────────── Execution Layer ────────────────────────┐ │
│  │ Order Placement / Position Close / Stop Loss Update │ │
│  └──────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────┘
```

---

## ⚡ Quick Start / 快速开始

### Prerequisites / 环境要求

- Docker & Docker Compose
- OKX account with API key
- LLM API key (supports any Anthropic-compatible API)

### 1. Clone & Configure / 克隆与配置

```bash
git clone https://github.com/0X-XLog/trading-bot.git
cd trading-bot
cp .env.example .env
```

### 2. Edit `.env` / 编辑环境变量

```env
# OKX API credentials (get from OKX → API → Create API Key)
OKX_API_KEY=your_api_key_here
OKX_SECRET_KEY=your_secret_key_here
OKX_PASSPHRASE=your_passphrase_here
OKX_DEMO=true                    # ⚠️ Start with demo mode!

# LLM Configuration (any Anthropic Messages API compatible provider)
LLM_API_KEY=your_llm_api_key
LLM_BASE_URL=https://open.bigmodel.cn/api/anthropic
LLM_MODEL=glm-5-turbo

# Trading Strategy / 交易策略
SYMBOLS=BTC-USDT-SWAP,ETH-USDT-SWAP
TIMEFRAMES=4H,1H,15m
LEVERAGE=5
MAX_POSITION_PCT=10              # Max 10% of capital per position
DAILY_DRAWDOWN_LIMIT=5           # Stop if daily loss > 5%
CHECK_INTERVAL_MINUTES=30
MIN_CONFIDENCE=80                # LLM confidence threshold (0-100)

# Stop Loss Levels / 止盈锁定 (peak_pnl:locked_profit)
STOP_LOSS_LEVELS=2.2:1,3.5:2,5.5:4,7.5:5.5,10:8

# Screener / 自动筛选
SCREENING_ENABLED=true
SCREENING_TOP_N=3                # Top N coins to watchlist
SCREENING_MIN_ADX=25
SCREENING_MAX_WATCHLIST_AGE_DAYS=7
SCREENING_MIN_VOLUME_USD=5000000
```

### 3. Run with Docker / Docker 启动

```bash
# Build & start (demo mode)
sudo docker compose up -d --build

# View logs / 查看日志
sudo docker logs -f trading-bot

# Stop / 停止
sudo docker compose down
```

### 4. Local Development / 本地开发

```bash
pip install -r requirements.txt

# Dry run — single cycle, no trades, print analysis
python main.py --dry-run --once

# Demo mode — trade on OKX sandbox / OKX 模拟盘交易
python main.py --demo --interval 30

# Live trading / 实盘交易 (CAUTION!)
python main.py --live
```

---

## 📐 Strategy / 策略说明

### Trend Following / 趋势跟随

The bot uses a **conservative trend-following** strategy:
机器人采用**保守的趋势跟随**策略：

- **4H sets direction** — The 4-hour timeframe determines the primary trend / 4小时级别决定主趋势方向
- **1H confirms** — The 1-hour timeframe must agree before any trade / 1小时级别必须确认一致
- **15m refines** — The 15-minute timeframe refines entry timing (advisory only) / 15分钟级别辅助入场时机
- **Minimum confidence: 80%** — LLM must be at least 80% confident to trigger a trade / LLM 置信度需达 80% 以上才触发交易

### Signal Types / 信号类型

| Signal / 信号 | Description / 说明 |
|---|---|
| `open_long` | Open long position / 开多 |
| `open_short` | Open short position / 开空 |
| `add_long` | Add to long position / 加多 |
| `add_short` | Add to short position / 加空 |
| `close` | Close position / 平仓 |
| `hold` | No action / 持有观望 |

### Stop Loss / 止盈锁定

5-level trailing lock mechanism that locks in profits as the position gains:
5级止盈锁定机制，随着浮盈增加逐级锁定利润：

| Peak PnL / 浮盈 | Locked Profit / 锁定利润 |
|---|---|
| ≥ 2.2% | 1% |
| ≥ 3.5% | 2% |
| ≥ 5.5% | 4% |
| ≥ 7.5% | 5.5% |
| ≥ 10% | 8% |

---

## 🧩 Tech Stack / 技术栈

| Component / 组件 | Technology / 技术 |
|---|---|
| Language / 语言 | Python 3.12 |
| Exchange / 交易所 | OKX (USDT-Margined Perpetual SWAP) |
| Communication / 通信 | OKX MCP Server (`@okx_ai/okx-trade-mcp`) |
| LLM / 大模型 | Any Anthropic Messages API compatible (default: GLM) |
| Technical Analysis / 技术指标 | pandas-ta + OKX MCP indicators |
| Deployment / 部署 | Docker + Docker Compose |

---

## 📁 Project Structure / 项目结构

```
trading-bot/
├── main.py              # Entry point & main loop / 入口 & 主循环
├── config.py            # Configuration & env vars / 配置 & 环境变量
├── requirements.txt     # Python dependencies
├── Dockerfile           # Docker image build
├── docker-compose.yml   # Docker Compose config
├── .env.example         # Environment template / 环境变量模板
├── pipeline/            # 8-Layer Analysis Pipeline / 8层分析管线
│   ├── layer1_data.py       # Raw data fetching / 原始数据获取
│   ├── layer2_indicators.py # Technical indicators / 技术指标计算
│   ├── layer3_structure.py  # Market structure / 市场结构分析
│   ├── layer4_conclusion.py # Multi-TF conclusion / 多周期结论
│   ├── layer5_special.py    # Funding, OI, sentiment / 资金费率、持仓量、情绪
│   ├── layer6_context.py    # Global context / 全局上下文
│   ├── layer7_assemble.py   # Assemble all layers / 组装所有层级
│   └── layer8_news.py       # News sentiment / 新闻情绪
├── strategy/            # Strategy & Risk / 策略 & 风控
│   ├── prompt.py           # LLM prompt builder / 提示词构建
│   ├── signal.py           # Signal parser / 信号解析
│   ├── risk.py             # Risk management / 风险管理
│   ├── screener.py         # Dynamic coin screening / 动态币种筛选
│   └── lessons.py          # Self-learning module / 自我学习模块
├── execution/           # Trade Execution / 交易执行
│   ├── trader.py           # Order placement / 下单执行
│   └── stop_loss.py        # Trailing stop loss / 追踪止盈止损
└── utils/               # Utilities / 工具
    ├── mcp_client.py       # OKX MCP client / OKX MCP 客户端
    └── state.py            # State persistence / 状态持久化
```

---

## ⚠️ Disclaimer / 免责声明

> **This bot involves REAL financial risk.** / **本机器人涉及真实财务风险。**
>
> - ⚠️ Always start with `OKX_DEMO=true` (demo mode) / 务必先在模拟盘模式下运行
> - ⚠️ Past performance does not guarantee future results / 历史表现不代表未来收益
> - ⚠️ Use only funds you can afford to lose / 仅使用可承受损失的资金
> - ⚠️ The author is NOT responsible for any financial losses / 作者不对任何财务损失负责
> - ⚠️ This is NOT financial advice / 本项目不构成投资建议

---

## 📄 License / 许可

MIT

---

<div align="center">

**Made with ❤️ by [0X-XLog](https://github.com/0X-XLog)**

⭐ If you find this useful, give it a star! / 觉得有用就点个 Star 吧！

</div>
