"""一次 MCP 会话：工具发现、权限校验、执行、审计与幂等。

会话只持有令牌与成员关系，不缓存业务数据；每次调用实时读库，
保证角色降级、需求单被删等变化立即生效。
"""

import hashlib
import json
import time
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError
from django.utils import timezone

from apps.common.exceptions import ApiError
from apps.mcp import registry
from apps.mcp.models import McpIdempotency, McpInvocation
from apps.mcp.scopes import role_allows

DEFAULT_MAX_CALLS = 200
RATE_LIMIT_PER_MINUTE = 120
IDEMPOTENCY_TTL = timedelta(hours=24)


def _json(data):
    return json.dumps(data, ensure_ascii=False, default=str)


def _rate_limited(token_id):
    bucket = int(time.time() // 60)
    key = f"mcp:rate:{token_id}:{bucket}"
    if cache.add(key, 1, timeout=70):
        return False
    try:
        count = cache.incr(key)
    except ValueError:
        return False
    return count > RATE_LIMIT_PER_MINUTE


def _error_payload(exc):
    return {
        "error": {
            "code": exc.code,
            "message": exc.message,
            "detail": exc.detail or {},
        }
    }


class McpSession:
    def __init__(self, token, membership, endpoint_key, client_name="", ip=""):
        self.token = token
        self.membership = membership
        self.team = membership.team
        self.user = token.user
        self.role = membership.role
        self.endpoint_key = endpoint_key
        self.client_name = (client_name or "")[:64]
        self.ip = (ip or "")[:64]
        self.calls = 0

    # -- 权限 -------------------------------------------------------------
    def require_scope(self, scope):
        if scope not in (self.token.scopes or []):
            raise ApiError(
                403,
                "SCOPE_NOT_ALLOWED",
                f"令牌未授权 {scope}",
                {"scope": scope},
            )
        if not role_allows(scope, self.role):
            raise ApiError(
                403,
                "ROLE_NOT_ALLOWED",
                f"当前团队角色不能执行 {scope}",
                {"scope": scope, "role": self.role},
            )

    def require_role(self, roles):
        if self.role not in roles:
            raise ApiError(
                403,
                "ROLE_NOT_ALLOWED",
                "当前团队角色不能执行该操作",
                {"role": self.role},
            )

    # -- 工具发现 ---------------------------------------------------------
    def mcp_tools(self):
        allowed = set(self.token.scopes or [])
        rows = registry.tools_for(self.endpoint_key, self.role)
        return [
            {
                "name": tool["name"],
                "title": tool["title"],
                "description": tool["description"],
                "inputSchema": tool.get("parameters")
                or {"type": "object", "properties": {}},
                "annotations": {"readOnlyHint": bool(tool.get("read_only"))},
            }
            for tool in rows
            if tool["scope"] in allowed
        ]

    # -- 执行 -------------------------------------------------------------
    def call(self, name, arguments):
        started = time.monotonic()
        row = {
            "tool": str(name or "")[:64],
            "ok": False,
            "denied": False,
            "error_code": "",
            "latency_ms": 0,
            "arg_bytes": 0,
            "result_bytes": 0,
        }
        payload = None
        text = ""
        try:
            if self.calls >= DEFAULT_MAX_CALLS:
                raise ApiError(429, "TOOL_BUDGET_EXCEEDED", "本次会话工具调用过多")
            if _rate_limited(self.token.id):
                raise ApiError(429, "RATE_LIMITED", "令牌调用过于频繁，请稍后再试")
            self.calls += 1

            tool = registry.tool_for(self.endpoint_key, row["tool"])
            if tool is None:
                raise ApiError(404, "TOOL_NOT_FOUND", f"未知工具：{row['tool']}")

            args = arguments or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    raise ApiError(400, "INVALID_PARAM", "工具参数不是合法 JSON")
            if not isinstance(args, dict):
                raise ApiError(400, "INVALID_PARAM", "工具参数必须是对象")
            row["arg_bytes"] = len(_json(args).encode("utf-8"))

            if tool["scope"] not in (self.token.scopes or []):
                row["denied"] = True
                raise ApiError(
                    403,
                    "SCOPE_NOT_ALLOWED",
                    f"令牌未授权 {tool['scope']}",
                    {"scope": tool["scope"]},
                )
            if not role_allows(tool["scope"], self.role):
                row["denied"] = True
                raise ApiError(
                    403,
                    "ROLE_NOT_ALLOWED",
                    f"当前团队角色不能执行 {tool['scope']}",
                    {"scope": tool["scope"], "role": self.role},
                )

            payload = tool["handler"](self, args)
            text = _json(payload)
            row["ok"] = True
            row["result_bytes"] = len(text.encode("utf-8"))
            return {"ok": True, "payload": payload, "text": text, "error": None}
        except ApiError as exc:
            row["error_code"] = exc.code
            if exc.code in ("SCOPE_NOT_ALLOWED", "ROLE_NOT_ALLOWED"):
                row["denied"] = True
            payload = _error_payload(exc)
            text = _json(payload)
            row["result_bytes"] = len(text.encode("utf-8"))
            return {"ok": False, "payload": payload, "text": text, "error": exc}
        except Exception as exc:  # noqa: BLE001 - 失败要回给客户端且留审计
            row["error_code"] = "INTERNAL_ERROR"
            payload = {
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "服务端执行失败",
                    "detail": {"type": type(exc).__name__},
                }
            }
            text = _json(payload)
            row["result_bytes"] = len(text.encode("utf-8"))
            return {"ok": False, "payload": payload, "text": text, "error": None}
        finally:
            row["latency_ms"] = int((time.monotonic() - started) * 1000)
            try:
                McpInvocation.objects.create(
                    token=self.token,
                    team_id=self.team.id,
                    user_id=self.user.id,
                    endpoint=self.endpoint_key,
                    **row,
                    client_name=self.client_name,
                    ip=self.ip,
                )
            except Exception:  # noqa: BLE001 - 审计失败不能拖垮工具调用
                pass

    # -- 幂等 -------------------------------------------------------------
    def idempotent(self, tool, key, args, func):
        text_key = str(key or "").strip()
        if not text_key:
            raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "缺少 idempotency_key")
        if len(text_key) > 80:
            raise ApiError(400, "INVALID_PARAM", "idempotency_key 过长")

        canonical = _json(args)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        since = timezone.now() - IDEMPOTENCY_TTL
        existing = McpIdempotency.objects.filter(
            token=self.token,
            tool=tool,
            key=text_key,
            created_at__gte=since,
        ).first()
        if existing is not None:
            if existing.request_digest != digest:
                raise ApiError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "同一个 idempotency_key 被用于不同参数",
                )
            return json.loads(existing.response_json or "{}")

        result = func()
        try:
            McpIdempotency.objects.create(
                token=self.token,
                tool=tool,
                key=text_key,
                request_digest=digest,
                response_json=_json(result),
            )
        except IntegrityError:
            # 并发重放：以先落库的结果为准
            row = McpIdempotency.objects.filter(
                token=self.token, tool=tool, key=text_key
            ).first()
            if row is not None and row.request_digest == digest:
                return json.loads(row.response_json or "{}")
        return result
