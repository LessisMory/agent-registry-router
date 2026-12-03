"""
Option pricers used by the margin engine. Both return the same dict as bs_math.black_scholes.

  LocalPricer    calls the Black-Scholes math in-process (offline tests, no network).
  McpHttpPricer  calls the deployed MCP tool `price_option` (bs-option-pricer on AWS Lambda)
                 over MCP streamable HTTP, stateless JSON mode. Standard library only, so the
                 same code can run inside a SageMaker container later.

Both cache identical requests, because margin scenarios reprice the same option many times.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BS_MATH_DIR = Path(os.environ.get("BS_MATH_DIR", HERE))  # bs_math.py is vendored next to this file
MCP_STATE = HERE.parent / "options_risk_agent" / "mcp_lambda" / "mcp_deploy_state.json"
PROTOCOL_VERSION = "2025-06-18"


def _key(args: dict) -> tuple:
    return tuple(sorted((k, round(v, 10) if isinstance(v, float) else v) for k, v in args.items()))


class _CachedPricer:
    name = "base"

    def __init__(self):
        self.calls = 0          # requests actually sent to the pricer
        self.cache_hits = 0
        self._cache: dict = {}
        self._lock = threading.Lock()

    def _price(self, args: dict) -> dict:
        raise NotImplementedError

    def price(self, args: dict) -> dict:
        k = _key(args)
        with self._lock:
            if k in self._cache:
                self.cache_hits += 1
                return self._cache[k]
        out = self._price(args)
        with self._lock:
            self.calls += 1
            self._cache[k] = out
        return out

    def price_many(self, arg_list: list[dict]) -> list[dict]:
        return [self.price(a) for a in arg_list]


class LocalPricer(_CachedPricer):
    name = "local (in-process Black-Scholes, same math as the MCP tool)"

    def __init__(self):
        super().__init__()
        sys.path.insert(0, str(BS_MATH_DIR))
        from bs_math import black_scholes  # noqa: E402
        self._bs = black_scholes

    def _price(self, args: dict) -> dict:
        return self._bs(**args)


class McpHttpPricer(_CachedPricer):
    """Minimal MCP client: initialize once, then tools/call price_option. Calls run in parallel."""

    def __init__(self, url: str, api_key: str, workers: int = 16, timeout: float = 20.0):
        super().__init__()
        self.url, self.api_key, self.workers, self.timeout = url, api_key, workers, timeout
        self.name = "MCP over HTTPS (bs-option-pricer on AWS Lambda, tool price_option)"
        self._id = 0
        self._initialized = False

    def _post(self, payload: dict):
        req = urllib.request.Request(
            self.url, data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                     "MCP-Protocol-Version": PROTOCOL_VERSION, "x-api-key": self.api_key})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            body = r.read().decode()
            return json.loads(body) if body else None

    def _next_id(self) -> int:
        with self._lock:
            self._id += 1
            return self._id

    def initialize(self) -> dict:
        res = self._post({"jsonrpc": "2.0", "id": self._next_id(), "method": "initialize",
                          "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                     "clientInfo": {"name": "margin-agent", "version": "1.0"}}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True
        return res["result"]

    def _price(self, args: dict) -> dict:
        if not self._initialized:
            self.initialize()
        res = self._post({"jsonrpc": "2.0", "id": self._next_id(), "method": "tools/call",
                          "params": {"name": "price_option", "arguments": args}})
        if "error" in res:
            raise RuntimeError(f"MCP error: {res['error'].get('message')}")
        result = res["result"]
        if result.get("isError"):
            raise RuntimeError(result["content"][0]["text"])
        return result["structuredContent"]

    def price_many(self, arg_list: list[dict]) -> list[dict]:
        if not self._initialized:
            self.initialize()
        with ThreadPoolExecutor(max_workers=self.workers) as ex:
            return list(ex.map(self.price, arg_list))


def make_pricer(mode: str | None = None) -> _CachedPricer:
    """mode: 'local', 'mcp', or None (= mcp if a URL and key are available, else local)."""
    url, key = os.environ.get("MCP_URL"), os.environ.get("MCP_API_KEY")
    if (not url or not key) and MCP_STATE.exists():
        st = json.loads(MCP_STATE.read_text())
        url, key = url or st.get("url"), key or st.get("api_key")
    if mode == "local" or (mode is None and not (url and key)):
        return LocalPricer()
    if not (url and key):
        raise RuntimeError("MCP pricer needs MCP_URL and MCP_API_KEY (or mcp_deploy_state.json)")
    return McpHttpPricer(url, key)
