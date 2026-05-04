"""Signal parsing - extract structured trading signal from LLM response."""

import json
import re
from utils.logger import log


def parse(response_text: str, symbol: str) -> dict | None:
    """
    Parse LLM response into a structured signal dict.
    Returns None if parsing fails.
    """
    if not response_text:
        log.error("Empty LLM response")
        return None

    # Try direct JSON parse
    signal = _try_json_parse(response_text)
    if signal is None:
        # Try extracting JSON from markdown code blocks
        signal = _try_codeblock_parse(response_text)
    if signal is None:
        # Try finding JSON-like structure
        signal = _try_regex_parse(response_text)

    if signal is None:
        log.error(f"Failed to parse LLM response for {symbol}")
        log.debug(f"Raw response: {response_text[:500]}")
        return None

    # Normalize and validate
    signal = _normalize(signal, symbol)
    if not _is_valid(signal):
        log.error(f"Invalid signal structure: {signal}")
        return None

    log.info(f"Parsed signal: {signal.get('action')} @ {signal.get('confidence')}% confidence "
             f"for {symbol} - {signal.get('reasoning', '')}")
    return signal


def _try_json_parse(text: str) -> dict | None:
    try:
        text = text.strip()
        # Remove any leading/trailing non-JSON
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            return json.loads(text[start:end])
    except json.JSONDecodeError:
        pass
    return None


def _try_codeblock_parse(text: str) -> dict | None:
    """Try to extract JSON from ```json ... ``` blocks."""
    patterns = [
        r"```json\s*\n?(.*?)\n?\s*```",
        r"```\s*\n?(.*?)\n?\s*```",
    ]
    for pattern in patterns:
        matches = re.findall(pattern, text, re.DOTALL)
        for match in matches:
            result = _try_json_parse(match)
            if result:
                return result
    return None


def _try_regex_parse(text: str) -> dict | None:
    """Last resort: regex extract key fields."""
    signal = {}
    patterns = {
        "action": r'"action"\s*:\s*"(\w+)"',
        "confidence": r'"confidence"\s*:\s*(\d+)',
        "reasoning": r'"reasoning"\s*:\s*"([^"]+)"',
    }
    for key, pattern in patterns.items():
        match = re.search(pattern, text)
        if match:
            signal[key] = match.group(1) if key != "confidence" else int(match.group(1))

    if "action" in signal:
        return signal
    return None


def _normalize(signal: dict, symbol: str) -> dict:
    """Normalize signal fields."""
    # Always use the correct symbol — LLM sometimes returns wrong one
    signal["symbol"] = symbol
    signal["action"] = str(signal.get("action", "hold")).lower().strip()
    signal["confidence"] = int(signal.get("confidence", 0))

    # Normalize numeric fields
    for field in ("entry_price", "stop_loss_price", "take_profit_price", "position_size_usdt", "risk_reward_ratio"):
        val = signal.get(field)
        if val is not None:
            try:
                signal[field] = float(val)
            except (ValueError, TypeError):
                signal[field] = None
        else:
            signal[field] = None

    return signal


def _is_valid(signal: dict) -> bool:
    valid_actions = ("open_long", "open_short", "close", "hold", "add_long", "add_short")
    return signal.get("action") in valid_actions and signal.get("confidence") is not None
