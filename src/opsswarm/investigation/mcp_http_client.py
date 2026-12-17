"""在循环外准备 MCP 短连接依赖，在调用方事件循环内管理会话。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib import import_module

import anyio.to_thread
import httpx2


@asynccontextmanager
async def open_mcp_http_client(
    *, timeout_seconds: float, transport: httpx2.AsyncBaseTransport | None
) -> AsyncIterator[httpx2.AsyncClient]:
    def initialize() -> httpx2.AsyncClient:
        # SDK 首次验证结果时会加载 JSON Schema 资源，默认 HTTP 客户端也会读取 CA。
        import_module("jsonschema")
        return httpx2.AsyncClient(
            timeout=httpx2.Timeout(timeout_seconds), transport=transport, trust_env=False
        )

    client = await anyio.to_thread.run_sync(initialize)
    async with client:
        yield client
