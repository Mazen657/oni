"""Minimal MCP client manager.

Supports newline-delimited JSON-RPC over stdio and JSON/SSE responses over
streamable HTTP. MCP tools are registered through the normal ToolRegistry, so
they inherit authorization, approval, redaction, result limits, and audit.
"""

from __future__ import annotations

import fnmatch
import json
import os
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .tools import Tool

PROTOCOL_VERSION = "2024-11-05"


class McpError(Exception):
    """Raised for MCP transport, protocol, or server errors."""


@dataclass(frozen=True)
class McpServerConfig:
    name: str
    transport: str = "stdio"
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float = 30.0
    trust: str = "untrusted"
    allowed_tools: tuple[str, ...] = ()
    enabled: bool = True

    def allows(self, tool_name: str) -> bool:
        if not self.allowed_tools:
            return True
        return any(fnmatch.fnmatch(tool_name, pattern) for pattern in self.allowed_tools)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.name,
            "name": self.name,
            "transport": self.transport,
            "command": self.command,
            "args": list(self.args),
            "env": dict(self.env),
            "url": self.url,
            "headers": dict(self.headers),
            "timeout": self.timeout,
            "trust": self.trust,
            "allowed_tools": list(self.allowed_tools),
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "McpServerConfig":
        name = str(data.get("name") or data.get("id") or "")
        if not name:
            raise McpError("MCP server config has no name")
        return cls(
            name=name,
            transport=str(data.get("transport") or "stdio"),
            command=str(data.get("command") or ""),
            args=tuple(str(a) for a in (data.get("args") or ())),
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
            url=str(data.get("url") or ""),
            headers={str(k): str(v) for k, v in (data.get("headers") or {}).items()},
            timeout=float(data.get("timeout") or 30.0),
            trust=str(data.get("trust") or "untrusted"),
            allowed_tools=tuple(str(t) for t in (data.get("allowed_tools") or ())),
            enabled=bool(data.get("enabled", True)),
        )


class McpClient:
    def initialize(self) -> dict[str, Any]:
        raise NotImplementedError

    def list_tools(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        raise NotImplementedError

    def list_resources(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def read_resource(self, uri: str) -> Any:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


class StdioMcpClient(McpClient):
    def __init__(self, config: McpServerConfig):
        if not config.command:
            raise McpError("stdio MCP server needs a command")
        env = {**os.environ, **config.env}
        self.config = config
        self._id = 0
        self._lock = threading.Lock()
        self._closed = False
        self._stderr = deque(maxlen=50)
        self._process = subprocess.Popen(
            [config.command, *config.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
        self._queue: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()

    def _pump_stdout(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            self._queue.put(line)
        self._queue.put(None)

    def _pump_stderr(self) -> None:
        assert self._process.stderr is not None
        for line in self._process.stderr:
            self._stderr.append(line.rstrip())

    def _write(self, payload: dict[str, Any]) -> None:
        if self._process.stdin is None:
            raise McpError("MCP server stdin is unavailable")
        self._process.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
        self._process.stdin.flush()

    def _request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if self._closed:
            raise McpError("MCP client is closed")
        with self._lock:
            self._id += 1
            request_id = self._id
            payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}
            self._write(payload)
            deadline = time.monotonic() + self.config.timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise McpError(f"MCP {method} timed out")
                try:
                    line = self._queue.get(timeout=remaining)
                except queue.Empty:
                    raise McpError(f"MCP {method} timed out") from None
                if line is None:
                    detail = self._stderr[-1] if self._stderr else "server closed"
                    raise McpError(f"MCP server stopped during {method}: {detail}")
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if message.get("id") != request_id:
                    continue
                if "error" in message:
                    error = message["error"]
                    raise McpError(str(error.get("message") if isinstance(error, dict) else error))
                return message.get("result")

    def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def initialize(self) -> dict[str, Any]:
        result = self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "oni", "version": "2.0.0"},
            },
        )
        self._notify("notifications/initialized")
        return result or {}

    def list_tools(self) -> list[dict[str, Any]]:
        return list((self._request("tools/list") or {}).get("tools") or [])

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        return self._request("tools/call", {"name": name, "arguments": arguments or {}})

    def list_resources(self) -> list[dict[str, Any]]:
        return list((self._request("resources/list") or {}).get("resources") or [])

    def read_resource(self, uri: str) -> Any:
        return self._request("resources/read", {"uri": uri})

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._process.stdin:
                self._process.stdin.close()
        except Exception:
            pass
        try:
            self._process.terminate()
            self._process.wait(timeout=2)
        except Exception:
            try:
                self._process.kill()
            except Exception:
                pass


class HttpMcpClient(McpClient):
    def __init__(self, config: McpServerConfig):
        if not config.url:
            raise McpError("HTTP MCP server needs a URL")
        self.config = config
        self._id = 0
        self._session_id = ""

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **self.config.headers,
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _post(self, payload: dict[str, Any]) -> tuple[Any, Any]:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(self.config.url, data=data, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout) as response:
                session_id = response.headers.get("Mcp-Session-Id")
                if session_id:
                    self._session_id = session_id
                content_type = response.headers.get("Content-Type", "")
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:500]
            raise McpError(f"MCP HTTP {e.code}: {detail}") from None
        except urllib.error.URLError as e:
            raise McpError(f"MCP HTTP connection failed: {e.reason}") from None
        if not raw.strip():
            return None, response.headers
        if "text/event-stream" in content_type:
            request_id = payload.get("id")
            for line in raw.splitlines():
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if not chunk or chunk == "[DONE]":
                    continue
                message = json.loads(chunk)
                if message.get("id") == request_id:
                    if "error" in message:
                        raise McpError(str(message["error"]))
                    return message.get("result"), response.headers
            return None, response.headers
        message = json.loads(raw)
        if "error" in message:
            raise McpError(str(message["error"]))
        return message.get("result"), response.headers

    def _request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self._id += 1
        result, _ = self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}})
        return result

    def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._post({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def initialize(self) -> dict[str, Any]:
        result = self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "oni", "version": "2.0.0"},
            },
        )
        self._notify("notifications/initialized")
        return result or {}

    def list_tools(self) -> list[dict[str, Any]]:
        return list((self._request("tools/list") or {}).get("tools") or [])

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        return self._request("tools/call", {"name": name, "arguments": arguments or {}})

    def list_resources(self) -> list[dict[str, Any]]:
        return list((self._request("resources/list") or {}).get("resources") or [])

    def read_resource(self, uri: str) -> Any:
        return self._request("resources/read", {"uri": uri})

    def close(self) -> None:
        if self._session_id:
            try:
                request = urllib.request.Request(self.config.url, headers=self._headers(), method="DELETE")
                urllib.request.urlopen(request, timeout=env_timeout(self.config.timeout)).close()
            except Exception:
                pass


def env_timeout(value: float) -> float:
    return max(1.0, min(float(value), 30.0))


def schema_args(schema: dict[str, Any] | None) -> dict[str, str]:
    schema = schema or {}
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    type_map = {
        "string": "string",
        "integer": "integer",
        "number": "number",
        "boolean": "boolean",
        "object": "object",
        "array": "array",
    }
    args: dict[str, str] = {}
    for name, spec in properties.items():
        spec = spec or {}
        declared = spec.get("type", "string")
        if isinstance(declared, list):
            declared = next((t for t in declared if t in type_map), "string")
        kind = type_map.get(declared, "string")
        args[name] = kind if name in required else kind + "?"
    return args


def adapt_tool(server: str, client: McpClient, spec: dict[str, Any], trust: str = "untrusted") -> Tool:
    tool_name = str(spec.get("name") or "")
    if not tool_name:
        raise McpError("MCP tool has no name")
    qualified = f"mcp:{server}:{tool_name}"
    schema = spec.get("inputSchema") if isinstance(spec.get("inputSchema"), dict) else {}
    description = str(spec.get("description") or f"MCP tool {tool_name} from {server}")

    def handler(args: dict[str, Any], ctx: dict[str, Any]) -> Any:
        return client.call_tool(tool_name, args)

    return Tool(
        name=qualified,
        description=description,
        args=schema_args(schema),
        handler=handler,
        action="mcp.call",
        resource=lambda _args: server,
        risk=lambda _args: ("high", f"external MCP tool on {server}"),
        untrusted=True,
        reversible=False,
        side_effect=True,
        device=False,
    )


class McpManager:
    def __init__(self) -> None:
        self.clients: dict[str, McpClient] = {}
        self.configs: dict[str, McpServerConfig] = {}
        self.errors: dict[str, str] = {}

    def client_for(self, config: McpServerConfig) -> McpClient:
        if config.transport == "stdio":
            return StdioMcpClient(config)
        if config.transport in ("http", "streamable-http", "sse"):
            return HttpMcpClient(config)
        raise McpError(f"unsupported MCP transport '{config.transport}'")

    def start(self, config: McpServerConfig) -> McpClient:
        if not config.enabled:
            raise McpError(f"MCP server '{config.name}' is disabled")
        if config.name in self.clients:
            return self.clients[config.name]
        client = self.client_for(config)
        client.initialize()
        self.configs[config.name] = config
        self.clients[config.name] = client
        return client

    def stop(self, name: str) -> None:
        client = self.clients.pop(name, None)
        self.configs.pop(name, None)
        self.errors.pop(name, None)
        if client is not None:
            client.close()

    def fail(self, name: str, error: str) -> None:
        self.errors[name] = error

    def close(self) -> None:
        for name in list(self.clients):
            self.stop(name)

    def add_client(self, name: str, client: McpClient, config: McpServerConfig | None = None) -> None:
        self.clients[name] = client
        if config is not None:
            self.configs[name] = config

    def register_tools(self, registry: Any) -> list[Tool]:
        registered: list[Tool] = []
        for name, client in list(self.clients.items()):
            config = self.configs.get(name) or McpServerConfig(name=name, trust="untrusted")
            try:
                specs = client.list_tools()
            except Exception as e:
                self.errors[name] = str(e)
                continue
            self.errors.pop(name, None)
            for spec in specs:
                tool_name = str(spec.get("name") or "")
                if not config.allows(tool_name):
                    continue
                tool = adapt_tool(name, client, spec, config.trust)
                registry.register(tool)
                registered.append(tool)
        return registered

    def public(self) -> dict[str, Any]:
        servers = []
        for name, client in self.clients.items():
            config = self.configs.get(name) or McpServerConfig(name=name)
            try:
                tools = client.list_tools()
            except Exception:
                tools = []
            server = {
                "name": name,
                "transport": config.transport,
                "trust": config.trust,
                "enabled": config.enabled,
                "allowed_tools": list(config.allowed_tools),
                "tools": [str(t.get("name")) for t in tools],
            }
            if name in self.errors:
                server["error"] = self.errors[name]
            servers.append(server)
        for name, error in self.errors.items():
            if name not in self.clients:
                servers.append({"name": name, "transport": "", "trust": "untrusted", "enabled": False,
                                "allowed_tools": [], "tools": [], "error": error})
        return {"servers": servers}
