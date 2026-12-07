from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..mcp import McpError, McpServerConfig


class McpServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    transport: str = "stdio"
    command: str = ""
    args: list[str] = []
    env: dict[str, str] = {}
    url: str = ""
    headers: dict[str, str] = {}
    timeout: float = 30.0
    trust: str = "untrusted"
    allowed_tools: list[str] = []
    enabled: bool = True


def build_mcp_router(mcp, registry, store, client, admin) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/mcp/servers", dependencies=client)
    def mcp_servers():
        data = mcp.public()
        active = {s["name"] for s in data["servers"]}
        for doc in store.all():
            name = doc.get("name") or doc.get("id")
            if name in active:
                continue
            data["servers"].append({
                "name": name,
                "transport": doc.get("transport", "stdio"),
                "trust": doc.get("trust", "untrusted"),
                "enabled": bool(doc.get("enabled", True)),
                "allowed_tools": list(doc.get("allowed_tools") or []),
                "tools": [],
            })
        return data

    @router.post("/mcp/servers", dependencies=admin)
    def mcp_add(b: McpServerIn):
        if b.trust not in ("untrusted", "trusted"):
            raise HTTPException(400, "trust must be untrusted or trusted")
        cfg = McpServerConfig(name=b.name, transport=b.transport, command=b.command, args=tuple(b.args), env=b.env,
                              url=b.url, headers=b.headers, timeout=b.timeout, trust=b.trust,
                              allowed_tools=tuple(b.allowed_tools), enabled=b.enabled)
        if not cfg.enabled:
            store.put(cfg.to_dict())
            return {"server": b.name, "tools": [], "enabled": False}
        try:
            mcp.start(cfg)
            tools = mcp.register_tools(registry)
            store.put(cfg.to_dict())
        except McpError as e:
            mcp.stop(b.name)
            registry.unregister(f"mcp:{b.name}:")
            raise HTTPException(400, str(e)) from None
        return {"server": b.name, "tools": [t.name for t in tools if t.name.startswith(f"mcp:{b.name}:")]}

    @router.delete("/mcp/servers/{name}", dependencies=admin)
    def mcp_remove(name: str):
        mcp.stop(name)
        registry.unregister(f"mcp:{name}:")
        store.delete(name)
        return {"removed": name}

    return router
