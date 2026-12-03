"""Minimal MCP (stdio, JSON-RPC 2.0) server exposing the same tool registry.

Tools are the identical validated set used by the agent loop, so an MCP client
gets the same permission checks and audit trail — no second implementation.
"""
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from backend.agent.tools_registry import ToolError, ToolRegistry
from backend.config import config
from backend.security.guard import default_guard

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "mcp-mas-embodiment", "version": "0.1.0"}


def build_registry() -> ToolRegistry:
    notes = Path(config.memory.get_resolved_diary_dir()) / "notes"
    return ToolRegistry(default_guard(), notes)


class McpServer:
    def __init__(self, registry: Optional[ToolRegistry] = None):
        self.registry = registry or build_registry()

    def handle(self, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        request_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}
        try:
            from backend.security.action_log import log_action

            log_action(
                "mcp",
                f"mcp.{method or 'unknown'}",
                actor="mcp",
                details={"rpc_id": request_id, "tool": params.get("name") if isinstance(params, dict) else None},
            )
        except Exception:
            pass

        if method == "initialize":
            return self._ok(request_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            })
        if method in ("notifications/initialized", "initialized"):
            return None
        if method == "ping":
            return self._ok(request_id, {})
        if method == "tools/list":
            return self._ok(request_id, {"tools": self._tools()})
        if method == "tools/call":
            return self._call(request_id, params)
        return self._error(request_id, -32601, "Method not found: %s" % method)

    def _tools(self):
        specs = {spec["function"]["name"]: spec["function"] for spec in self.registry.specs()}
        return [
            {
                "name": name,
                "description": function.get("description", ""),
                "inputSchema": function.get("parameters", {"type": "object", "properties": {}}),
            }
            for name, function in specs.items()
        ]

    def _call(self, request_id, params):
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not name:
            return self._error(request_id, -32602, "Tool name is required")
        try:
            result = asyncio.run(self.registry.execute(name, arguments))
        except ToolError as exc:
            return self._ok(request_id, {
                "content": [{"type": "text", "text": str(exc)}],
                "isError": True,
            })
        except Exception as exc:  # pragma: no cover - defensive
            return self._ok(request_id, {
                "content": [{"type": "text", "text": "Tool failed: %s" % exc}],
                "isError": True,
            })
        return self._ok(request_id, {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
            "isError": False,
        })

    @staticmethod
    def _ok(request_id, result):
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    @staticmethod
    def _error(request_id, code, message):
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def serve(stdin=None, stdout=None) -> None:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    server = McpServer()
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "Parse error"}}
        else:
            if isinstance(request, dict):
                response = server.handle(request)
            else:
                response = {"jsonrpc": "2.0", "id": None,
                            "error": {"code": -32600, "message": "Invalid request"}}
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()


if __name__ == "__main__":
    serve()
