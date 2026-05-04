"""MCP client wrapper - connects to OKX MCP server via stdio."""

import asyncio
import json
import os
import threading
from typing import Any

from mcp.client.stdio import stdio_client, StdioServerParameters
from mcp import ClientSession

import config


class MCPClient:
    def __init__(self):
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session: ClientSession | None = None
        self._stdio_cm = None
        self._session_cm = None

    def connect(self) -> None:
        """Connect to MCP server. Spawns background event loop (blocking)."""
        self._loop = asyncio.new_event_loop()
        t = threading.Thread(target=self._loop.run_forever, daemon=True)
        t.start()
        fut = asyncio.run_coroutine_threadsafe(self._connect(), self._loop)
        fut.result(timeout=30)

    async def _connect(self):
        args = []
        if config.cfg.OKX_DEMO:
            args.append("--demo")
        args.extend(["--modules", "market,swap,account,bot.grid,bot.dca,news"])

        env = {k: v for k, v in os.environ.items()}
        if config.cfg.OKX_API_KEY:
            env["OKX_API_KEY"] = config.cfg.OKX_API_KEY
        if config.cfg.OKX_SECRET_KEY:
            env["OKX_SECRET_KEY"] = config.cfg.OKX_SECRET_KEY
        if config.cfg.OKX_PASSPHRASE:
            env["OKX_PASSPHRASE"] = config.cfg.OKX_PASSPHRASE

        server = StdioServerParameters(
            command="okx-trade-mcp",
            args=args,
            env=env,
        )

        self._stdio_cm = stdio_client(server)
        read, write = await self._stdio_cm.__aenter__()

        self._session = ClientSession(read, write)
        self._session_cm = self._session
        await self._session_cm.__aenter__()
        await self._session.initialize()

    def call_tool(self, name: str, arguments: dict | None = None) -> Any:
        """Call an MCP tool (blocking). Returns parsed JSON."""
        fut = asyncio.run_coroutine_threadsafe(
            self._session.call_tool(name, arguments=arguments or {}),
            self._loop,
        )
        result = fut.result(timeout=30)

        if result.isError:
            texts = [c.text for c in result.content if hasattr(c, "text")]
            raise RuntimeError(f"MCP error [{name}]: {'; '.join(texts)}")

        # Extract text
        text = ""
        for item in result.content:
            if hasattr(item, "text"):
                text += item.text

        try:
            return json.loads(text)
        except (json.JSONDecodeError, TypeError):
            return text

    def close(self) -> None:
        """Stop the background event loop. Daemon thread + subprocess clean up on exit."""
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)


def extract_data(wrapper: dict) -> Any:
    """
    Extract actual data from MCP response wrapper.
    MCP returns: {"tool": "...", "ok": true, "data": {"data": [...], ...}, ...}
    """
    if not isinstance(wrapper, dict):
        return wrapper

    # Check for error in wrapper
    if wrapper.get("error"):
        return None

    data = wrapper.get("data", {})
    if isinstance(data, dict):
        return data.get("data")
    return data


# Global singleton
_client: MCPClient | None = None


def get_client() -> MCPClient:
    global _client
    if _client is None:
        _client = MCPClient()
    return _client
