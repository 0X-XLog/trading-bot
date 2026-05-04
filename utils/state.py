import json
import os
from datetime import datetime, timezone
from typing import Any

STATE_FILE = "state.json"


def _default_state() -> dict:
    return {
        "positions": {},          # symbol -> {side, size, entry_price, highest_pct, stop_loss_price}
        "history": [],            # list of closed trade records
        "daily_pnl": 0.0,
        "daily_start_balance": 0.0,
        "peak_balance": 0.0,
        "last_analysis_ts": None,
        "last_analysis_snapshot": None,
        "watchlist": [],          # list of screener candidate dicts
        "last_screening_at": None,  # ISO timestamp of last daily screening
        "lessons": None,             # self-learning lessons dict (generated on close)
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def load() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                data = json.load(f)
            # Merge with defaults for new keys
            default = _default_state()
            for k, v in default.items():
                if k not in data:
                    data[k] = v
            return data
        except (json.JSONDecodeError, IOError):
            pass
    return _default_state()


def save(state: dict) -> None:
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def get_position(state: dict, symbol: str) -> dict | None:
    return state["positions"].get(symbol)


def set_position(state: dict, symbol: str, pos: dict) -> None:
    state["positions"][symbol] = pos


def remove_position(state: dict, symbol: str) -> None:
    state["positions"].pop(symbol, None)


def add_history(state: dict, record: dict) -> None:
    state["history"].append(record)
    # Keep last 500 trades
    if len(state["history"]) > 500:
        state["history"] = state["history"][-500:]


def reset_daily(state: dict, balance: float) -> None:
    state["daily_start_balance"] = balance
    state["daily_pnl"] = 0.0
