"""三个 MCP 端点的 HTTP 入口。

鉴权走个人访问令牌，不参与 DRF 的会话认证，因此也不受 CSRF 限制。
协议错误用 JSON-RPC 标准码；业务错误放在 result.isError 里。
"""

import uuid

from django.http import HttpResponse
from rest_framework.views import APIView

from apps.mcp import registry
from apps.mcp.rpc import dispatch, dump, parse_body
from apps.mcp.session import McpSession
from apps.mcp.tokens import McpAuthError, authenticate


def _rpc_error(message, code=-32001):
    return {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": code, "message": message},
    }


class McpRpcView(APIView):
    authentication_classes = []
    permission_classes = []
    throttle_classes = []
    server_key = ""

    def post(self, request, *args, **kwargs):
        endpoint = registry.endpoint(self.server_key)
        if endpoint is None:
            return HttpResponse(
                dump(_rpc_error("MCP 端点不存在", -32601)),
                status=404,
                content_type="application/json",
            )

        try:
            token, membership = authenticate(request.headers.get("Authorization"))
        except McpAuthError as exc:
            response = HttpResponse(
                dump(_rpc_error(exc.message)),
                status=401,
                content_type="application/json",
            )
            response["WWW-Authenticate"] = "Bearer"
            return response

        try:
            payload = parse_body(request.body)
        except (ValueError, UnicodeDecodeError):
            return HttpResponse(
                dump(_rpc_error("Parse error", -32700)),
                status=400,
                content_type="application/json",
            )

        client_ip = (
            request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip()
            or request.META.get("REMOTE_ADDR", "")
        )
        session = McpSession(
            token,
            membership,
            self.server_key,
            client_name=(
                request.headers.get("X-MCP-Client")
                or request.headers.get("User-Agent")
                or ""
            ),
            ip=client_ip,
        )
        result = dispatch(payload, session)
        if result is None:
            return HttpResponse(status=202)

        response = HttpResponse(
            dump(result),
            status=200,
            content_type="application/json",
        )
        methods = []
        if isinstance(payload, dict):
            methods.append(payload.get("method"))
        elif isinstance(payload, list):
            methods = [item.get("method") for item in payload if isinstance(item, dict)]
        if "initialize" in methods:
            response["Mcp-Session-Id"] = uuid.uuid4().hex
        return response
