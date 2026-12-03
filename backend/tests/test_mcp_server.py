"""MCP stdio server: protocol handling and shared registry permissions."""
import io
import json

from backend.agent.tools_registry import ToolRegistry
from backend.mcp.server import McpServer, serve
from backend.security.guard import SecurityGuard


def make_server(tmp_path, profile="SAFE"):
    guard = SecurityGuard(profile, str(tmp_path / "audit.log"))
    registry = ToolRegistry(guard, tmp_path / "notes")
    return McpServer(registry)


def test_initialize_and_tools_list(tmp_path):
    server = make_server(tmp_path)
    init = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["protocolVersion"]
    assert init["result"]["serverInfo"]["name"] == "mcp-mas-embodiment"

    listed = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert {"read_file", "search_web", "system_info", "write_note"} <= names
    assert all(tool["inputSchema"]["type"] == "object" for tool in listed["result"]["tools"])


def test_tool_call_success_and_error(tmp_path):
    server = make_server(tmp_path)
    document = tmp_path / "doc.txt"
    document.write_text("первая\nвторая", encoding="utf-8")

    ok = server.handle({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "read_file", "arguments": {"path": str(document), "limit": 1}},
    })
    assert ok["result"]["isError"] is False
    assert json.loads(ok["result"]["content"][0]["text"])["content"] == "первая"

    forbidden = server.handle({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "run_python", "arguments": {"code": "print(1)"}},
    })
    assert forbidden["result"]["isError"] is True


def test_unknown_method_and_bad_params(tmp_path):
    server = make_server(tmp_path)
    missing = server.handle({"jsonrpc": "2.0", "id": 5, "method": "does/not/exist"})
    assert missing["error"]["code"] == -32601

    bad = server.handle({
        "jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"arguments": {}},
    })
    assert bad["error"]["code"] == -32602


def test_stdio_loop_reads_and_writes_json_lines(tmp_path):
    server = make_server(tmp_path)
    requests = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        "not json",
    ])
    out = io.StringIO()
    # Patch the module-level factory so the loop uses the isolated registry.
    import backend.mcp.server as module
    original = module.McpServer
    module.McpServer = lambda: server
    try:
        serve(stdin=io.StringIO(requests), stdout=out)
    finally:
        module.McpServer = original

    lines = [json.loads(line) for line in out.getvalue().strip().splitlines()]
    assert lines[0]["result"]["serverInfo"]["name"] == "mcp-mas-embodiment"
    assert "tools" in lines[1]["result"]
    assert lines[2]["error"]["code"] == -32700
