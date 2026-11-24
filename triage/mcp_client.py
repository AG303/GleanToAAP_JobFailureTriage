"""Minimal MCP client for the Streamable HTTP transport (JSON-RPC 2.0).

Implements just what the triage agent needs against the AAP 2.6 MCP server:
initialize -> notifications/initialized -> tools/list -> tools/call.

Handles both response styles a Streamable HTTP server may use:
  * application/json   single JSON-RPC response
  * text/event-stream  SSE stream; the matching response is picked by id
and carries the Mcp-Session-Id header returned by initialize on every call.
"""

from __future__ import annotations

import itertools
import json
from typing import Any, Dict, List, Optional

from . import http

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "aap-glean-triage-agent", "version": "0.1.0"}


class McpError(Exception):
    pass


class McpToolError(McpError):
    """tools/call returned isError=true (the AAP API call failed)."""


class McpClient:
    def __init__(self, url: str, token: str, verify_tls: bool = True,
                 ca_file: Optional[str] = None, timeout: float = 60.0):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.ssl = http.make_ssl_context(verify_tls, ca_file) if self.url.startswith("https") else None
        self.session_id: Optional[str] = None
        self.protocol_version = PROTOCOL_VERSION
        self.server_info: Dict[str, Any] = {}
        self._ids = itertools.count(1)
        self._tools: Optional[List[Dict[str, Any]]] = None

    # -- transport -------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        h = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
            h["MCP-Protocol-Version"] = self.protocol_version
        return h

    @staticmethod
    def _parse_sse(text: str, want_id: Any) -> Optional[Dict[str, Any]]:
        data_lines: List[str] = []
        found = None
        for line in text.splitlines() + [""]:
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif line == "" and data_lines:
                try:
                    msg = json.loads("\n".join(data_lines))
                except ValueError:
                    msg = None
                data_lines = []
                if isinstance(msg, dict) and msg.get("id") == want_id:
                    found = msg
        return found

    def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None,
             notification: bool = False) -> Any:
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        msg_id = None
        if not notification:
            msg_id = next(self._ids)
            payload["id"] = msg_id
        try:
            status, headers, text = http.request(
                "POST", self.url, self._headers(), payload, self.timeout, self.ssl)
        except http.HttpError as exc:
            if exc.status == 401:
                raise McpError("AAP MCP server rejected the token (401). Check the PAT and its scope.") from None
            if exc.status == 404 and self.session_id:
                raise McpError("MCP session expired (404). Re-initialize the client.") from None
            raise McpError(str(exc)) from None
        sid = headers.get("mcp-session-id")
        if sid:
            self.session_id = sid
        if notification:
            return None
        ctype = headers.get("content-type", "")
        if "text/event-stream" in ctype:
            msg = self._parse_sse(text, msg_id)
        else:
            try:
                msg = json.loads(text) if text else None
            except ValueError:
                raise McpError(f"Non-JSON response from MCP server: {text[:200]}") from None
            if isinstance(msg, list):  # batched response
                msg = next((m for m in msg if m.get("id") == msg_id), None)
        if not msg:
            raise McpError(f"No JSON-RPC response for {method}")
        if "error" in msg:
            err = msg["error"]
            raise McpError(f"{method} failed: {err.get('code')} {err.get('message')}")
        return msg.get("result")

    # -- protocol --------------------------------------------------------
    def initialize(self) -> Dict[str, Any]:
        result = self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        })
        self.protocol_version = result.get("protocolVersion", PROTOCOL_VERSION)
        self.server_info = result.get("serverInfo", {})
        self._rpc("notifications/initialized", notification=True)
        return result

    def list_tools(self, refresh: bool = False) -> List[Dict[str, Any]]:
        if self._tools is not None and not refresh:
            return self._tools
        if not self.session_id and not self.server_info:
            self.initialize()
        tools: List[Dict[str, Any]] = []
        cursor = None
        for _ in range(50):
            res = self._rpc("tools/list", {"cursor": cursor} if cursor else {})
            tools.extend(res.get("tools", []))
            cursor = res.get("nextCursor")
            if not cursor:
                break
        self._tools = tools
        return tools

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Any:
        """Call a tool and return its decoded payload (JSON if possible, else text)."""
        if not self.session_id and not self.server_info:
            self.initialize()
        res = self._rpc("tools/call", {"name": name, "arguments": arguments}) or {}
        if "structuredContent" in res and res["structuredContent"] is not None:
            payload: Any = res["structuredContent"]
        else:
            texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
            joined = "\n".join(texts)
            try:
                payload = json.loads(joined)
            except ValueError:
                payload = joined
        if res.get("isError"):
            raise McpToolError(f"{name}: {str(payload)[:400]}")
        return payload
