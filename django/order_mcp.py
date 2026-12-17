from hmac import compare_digest
from os import environ
from pathlib import Path
from typing import Annotated, Literal

import httpx2 as httpx
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

server = MCPServer("Order History")


class OrderToolResult(BaseModel):
    status: Literal["ok", "not_found", "history_unavailable"]
    order: dict | None = None


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    structured_output=True,
)
async def get_history_order(
    order_no: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,14}$")],
) -> OrderToolResult:
    """按精确订单号读取历史订单详情。"""
    async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
        try:
            response = await client.get(f"http://api:8000/orders/{order_no}")
            if response.status_code == 404:
                return OrderToolResult(status="not_found")
            response.raise_for_status()
            order = response.json()
        except (httpx.HTTPError, ValueError):
            return OrderToolResult(status="history_unavailable")
    return OrderToolResult(status="ok", order=order)


mcp_app = server.streamable_http_app(
    stateless_http=True,
    json_response=True,
    max_request_body_size=4096,
    transport_security=TransportSecuritySettings(
        allowed_hosts=["order-mcp:9000"],
    ),
)
token = Path(environ["HISTORY_MCP_TOKEN_FILE"]).read_bytes().strip()
if not token:
    raise RuntimeError("MCP 内部令牌为空")


async def app(scope, receive, send):
    if scope["type"] == "http":
        authorization = Headers(scope=scope).get("Authorization", "")
        if not compare_digest(authorization.encode(), b"Bearer " + token):
            response = JSONResponse({"detail": "Unauthorized"}, 401)
            return await response(scope, receive, send)
    return await mcp_app(scope, receive, send)
