import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    # OKX
    OKX_API_KEY = os.getenv("OKX_API_KEY", "")
    OKX_SECRET_KEY = os.getenv("OKX_SECRET_KEY", "")
    OKX_PASSPHRASE = os.getenv("OKX_PASSPHRASE", "")
    OKX_DEMO = os.getenv("OKX_DEMO", "true").lower() == "true"

    # LLM (OpenAI-compatible API)
    LLM_API_KEY = os.getenv("LLM_API_KEY", "")
    LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://open.bigmodel.cn/api/paas/v4")
    LLM_MODEL = os.getenv("LLM_MODEL", "glm-4-plus")

    # Strategy
    SYMBOLS = os.getenv("SYMBOLS", "BTC-USDT-SWAP").split(",")
    MIN_CONFIDENCE = int(os.getenv("MIN_CONFIDENCE", "80"))
    TIMEFRAMES = os.getenv("TIMEFRAMES", "4H,1H,15m").split(",")
    LEVERAGE = int(os.getenv("LEVERAGE", "5"))
    MAX_POSITION_PCT = float(os.getenv("MAX_POSITION_PCT", "10"))
    DAILY_DRAWDOWN_LIMIT = float(os.getenv("DAILY_DRAWDOWN_LIMIT", "5"))

    # Scheduler
    CHECK_INTERVAL_MINUTES = int(os.getenv("CHECK_INTERVAL_MINUTES", "15"))

    # Screener
    SCREENING_ENABLED = os.getenv("SCREENING_ENABLED", "true").lower() == "true"
    SCREENING_TOP_N = int(os.getenv("SCREENING_TOP_N", "3"))
    SCREENING_MIN_ADX = float(os.getenv("SCREENING_MIN_ADX", "25"))
    SCREENING_MAX_WATCHLIST_AGE_DAYS = int(os.getenv("SCREENING_MAX_WATCHLIST_AGE_DAYS", "2"))
    SCREENING_WEAKENED_THRESHOLD = int(os.getenv("SCREENING_WEAKENED_THRESHOLD", "3"))
    SCREENING_MIN_VOLUME_USD = float(os.getenv("SCREENING_MIN_VOLUME_USD", "5000000"))

    # Stop Loss levels: "profit_pct:lock_pct" pairs
    STOP_LOSS_LEVELS = []
    for pair in os.getenv("STOP_LOSS_LEVELS", "2.2:1,3.5:2,5.5:4,7.5:5.5,10:8").split(","):
        parts = pair.strip().split(":")
        if len(parts) == 2:
            STOP_LOSS_LEVELS.append((float(parts[0]), float(parts[1])))

    # Runtime flags (set by CLI)
    DRY_RUN = False
    DEMO_MODE = False
    LIVE_MODE = False

    @classmethod
    def validate(cls):
        if cls.LIVE_MODE and not cls.OKX_API_KEY:
            raise ValueError("OKX_API_KEY required for live trading")
        if not cls.DRY_RUN and not cls.LLM_API_KEY:
            raise ValueError("LLM_API_KEY required (set for --demo/--live, not needed for --dry-run)")


cfg = Config()
