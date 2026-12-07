import sys
from pathlib import Path

from fastapi.testclient import TestClient

from oni.app import create_app
from oni.mcp import (
    McpClient,
    McpManager,
    McpServerConfig,
    StdioMcpClient,
    adapt_tool,
    schema_args,
)


class FakeClient(McpClient):
    def __init__(self, tools):
        self.tools = tools
        self.calls = []

    def list_tools(self):
        return self.tools

    def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return {"content": [{"type": "text", "text": arguments.get("text", "")}]}


class FakeRegistry:
    def __init__(self):
        self.tools = {}

    def register(self, tool):
        self.tools[tool.name] = tool
        return tool


def test_schema_args_maps_required_optional_and_types():
    schema = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "count": {"type": "integer"},
            "enabled": {"type": "boolean"},
            "items": {"type": "array"},
            "nested": {"type": "object"},
            "ratio": {"type": "number"},
        },
        "required": ["text", "count"],
    }
    assert schema_args(schema) == {
        "text": "string",
        "count": "integer",
        "enabled": "boolean?",
        "items": "array?",
        "nested": "object?",
        "ratio": "number?",
    }
    assert schema_args(None) == {}


def test_stdio_client_round_trip():
    script = Path(__file__).with_name("fake_mcp_server.py")
    client = StdioMcpClient(
        McpServerConfig(name="fake", command=sys.executable, args=(str(script),), timeout=10)
    )
    try:
        info = client.initialize()
        assert info["serverInfo"]["name"] == "fake-mcp"
        tools = client.list_tools()
        assert tools[0]["name"] == "echo"
        result = client.call_tool("echo", {"text": "hello"})
        assert result["content"][0]["text"] == "hello"
    finally:
        client.close()


def test_manager_adapts_tools_and_preserves_security_flags():
    client = FakeClient(
        [
            {
                "name": "echo",
                "description": "Echo",
                "inputSchema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            }
        ]
    )
    manager = McpManager()
    manager.add_client("server", client, McpServerConfig(name="server"))
    registry = FakeRegistry()
    tools = manager.register_tools(registry)
    assert len(tools) == 1
    tool = registry.tools["mcp:server:echo"]
    assert tool.args == {"text": "string"}
    assert tool.action == "mcp.call"
    assert tool.untrusted is True
    assert tool.side_effect is True
    assert tool.reversible is False
    assert tool.handler({"text": "hi"}, {})["content"][0]["text"] == "hi"
    assert client.calls == [("echo", {"text": "hi"})]


def test_manager_filters_tools_by_allowlist():
    client = FakeClient(
        [
            {"name": "echo", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "delete", "inputSchema": {"type": "object", "properties": {}}},
        ]
    )
    manager = McpManager()
    manager.add_client(
        "server",
        client,
        McpServerConfig(name="server", allowed_tools=("echo",)),
    )
    registry = FakeRegistry()
    manager.register_tools(registry)
    assert set(registry.tools) == {"mcp:server:echo"}
    assert manager.public()["servers"][0]["tools"] == ["echo", "delete"]


def test_config_round_trip():
    cfg = McpServerConfig(
        name="server",
        transport="stdio",
        command="python",
        args=("a", "b"),
        env={"A": "1"},
        timeout=5,
        trust="trusted",
        allowed_tools=("echo",),
        enabled=False,
    )
    assert McpServerConfig.from_dict(cfg.to_dict()) == cfg


def test_adapt_tool_rejects_unnamed_tool():
    client = FakeClient([])
    try:
        adapt_tool("server", client, {"description": "bad"})
    except Exception as e:
        assert "no name" in str(e)
    else:
        raise AssertionError("unnamed MCP tool was accepted")


def test_mcp_api_starts_registers_and_stops_stdio_server():
    token = "t" * 32
    app = create_app(":memory:", token=token, run_scheduler=False)
    headers = {"Authorization": f"Bearer {token}"}
    script = Path(__file__).with_name("fake_mcp_server.py")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/mcp/servers",
            headers=headers,
            json={
                "name": "fake",
                "transport": "stdio",
                "command": sys.executable,
                "args": [str(script)],
                "timeout": 10,
            },
        )
        assert response.status_code == 200, response.text
        assert "mcp:fake:echo" in response.json()["tools"]
        listed = client.get("/api/v1/mcp/servers", headers=headers)
        assert listed.status_code == 200
        assert listed.json()["servers"][0]["name"] == "fake"
        removed = client.delete("/api/v1/mcp/servers/fake", headers=headers)
        assert removed.status_code == 200
        assert client.get("/api/v1/mcp/servers", headers=headers).json()["servers"] == []


def test_mcp_server_config_survives_app_restart(tmp_path):
    token = "r" * 32
    headers = {"Authorization": f"Bearer {token}"}
    script = Path(__file__).with_name("fake_mcp_server.py")
    db_path = str(tmp_path / "oni.db")
    artifacts = str(tmp_path / "artifacts")
    payload = {
        "name": "fake",
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(script)],
        "timeout": 10,
    }

    first = create_app(db_path, token=token, artifacts_dir=artifacts, run_scheduler=False)
    with TestClient(first) as client:
        response = client.post("/api/v1/mcp/servers", headers=headers, json=payload)
        assert response.status_code == 200, response.text

    second = create_app(db_path, token=token, artifacts_dir=artifacts, run_scheduler=False)
    with TestClient(second) as client:
        servers = client.get("/api/v1/mcp/servers", headers=headers).json()["servers"]
        assert servers[0]["name"] == "fake"
        assert "echo" in servers[0]["tools"]
        tools = client.get("/api/v1/tools", headers=headers).json()
        assert any(t["name"] == "mcp:fake:echo" for t in tools)
