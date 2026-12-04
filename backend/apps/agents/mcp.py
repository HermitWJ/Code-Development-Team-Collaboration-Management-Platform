"""MCP 能力层：把后端能力按协议暴露给任意智能体运行时。

两条入口共用同一个 ToolSession：
- 内嵌运行时直接调用 `ToolSession.call`（进程内，零序列化开销）；
- 外部智能体平台走 HTTP JSON-RPC，`/api/v1/mcp/` 用会话令牌换取同一个会话。

三个护栏：
1. 工具白名单：只有 Spec 授权的工具才会出现在 tools/list，也才允许被调用；
2. 预算：每轮工具调用次数上限，超限返回错误文本而不是继续读；
3. 只读与路径黑名单：不提供写操作，敏感路径在会话层再挡一次。
"""

import json
import threading
import time
import uuid
from collections import OrderedDict

from django.core import signing

from apps.agents import catalog, spec as spec_mod

SESSION_SALT = "collab.agent.mcp.session"
SESSION_MAX_AGE = 24 * 3600
DEFAULT_MAX_CALLS = 8
MAX_CACHED_SESSIONS = 32
MAX_CACHED_CONTEXTS = 8

_HTTP_SESSIONS = OrderedDict()
_CONTEXT_CACHE = OrderedDict()
_LOCK = threading.Lock()


def _json(data):
    return json.dumps(data, ensure_ascii=False)[:6000]


def _is_error_text(text):
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return False
    return isinstance(payload, dict) and "error" in payload


def _denied_path(path, deny_paths):
    text = f"/{path}".replace("\\", "/").lower()
    return any(str(marker).lower() in text for marker in deny_paths or [])


class ToolSession:
    """绑定一次运行的上下文与预算；内嵌与 HTTP 两种入口共用。

    ctx 可以延迟加载：initialize / tools/list 不需要读仓库，只有真正
    调工具时才构建上下文，避免一次列工具就付出拉 diff 的代价。
    """

    def __init__(
        self,
        ctx,
        spec=None,
        allow=None,
        max_calls=None,
        on_call=None,
        ctx_loader=None,
    ):
        self._ctx = ctx
        self._ctx_loader = ctx_loader
        self.spec = spec or {}
        self.allow = (
            list(allow)
            if allow is not None
            else spec_mod.allowed_tools(self.spec)
        )
        tools = (self.spec or {}).get("tools") or {}
        self.max_calls = (
            int(max_calls)
            if max_calls is not None
            else int(tools.get("max_calls") or DEFAULT_MAX_CALLS)
        )
        self.deny_paths = list(
            ((self.spec or {}).get("guardrails") or {}).get("deny_paths")
            or spec_mod.MANDATORY_DENY_PATHS
        )
        self.on_call = on_call
        self.calls = []
        self.count = 0
        self._box = None

    @property
    def ctx(self):
        if self._ctx is None and self._ctx_loader is not None:
            self._ctx = self._ctx_loader()
        return self._ctx

    # -- 工具清单 ---------------------------------------------------------
    def tool_specs(self):
        """OpenAI tools 格式；调用方据此决定要不要给模型工具。"""
        return catalog.tool_specs(self.allow)

    def mcp_tools(self):
        return catalog.mcp_tools(self.allow)

    # -- 执行 -------------------------------------------------------------
    def _toolbox(self):
        if self._box is None:
            # 延迟导入：避免 agents 与 ai_review 在模块加载期互相引用
            from apps.ai_review.tools import ToolBox

            self._box = ToolBox(self.ctx)
        return self._box

    def call(self, name, arguments):
        started = time.monotonic()
        row = {
            "tool": str(name or ""),
            "ok": False,
            "denied": False,
            "latency_ms": 0,
            "result_bytes": 0,
        }
        try:
            if row["tool"] not in self.allow:
                row["denied"] = True
                return _json({"error": f"工具 {name} 未授权给该智能体"})
            if self.count >= self.max_calls:
                return _json(
                    {"error": f"本轮工具调用已达上限（{self.max_calls}）"}
                )
            args = arguments or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    return _json({"error": "工具参数不是合法 JSON"})
            if not isinstance(args, dict):
                return _json({"error": "工具参数必须是对象"})
            path = args.get("path")
            if path and _denied_path(path, self.deny_paths):
                row["denied"] = True
                return _json({"error": "该路径不允许读取"})
            self.count += 1
            output = self._toolbox().call(row["tool"], args)
            row["ok"] = not _is_error_text(output)
            row["result_bytes"] = len(output)
            return output
        except Exception as exc:  # noqa: BLE001 - 工具失败要回灌给模型
            return _json({"error": f"{type(exc).__name__}: {exc}"})
        finally:
            row["latency_ms"] = int((time.monotonic() - started) * 1000)
            self.calls.append(row)
            if self.on_call is not None:
                try:
                    self.on_call(dict(row))
                except Exception:  # noqa: BLE001 - 审计失败不影响工具结果
                    pass

    # -- 聚合 -------------------------------------------------------------
    def summary(self):
        by_tool = {}
        for row in self.calls:
            item = by_tool.setdefault(
                row["tool"], {"tool": row["tool"], "calls": 0, "errors": 0}
            )
            item["calls"] += 1
            if not row["ok"]:
                item["errors"] += 1
        return {
            "calls": len(self.calls),
            "denied": sum(1 for row in self.calls if row["denied"]),
            "by_tool": list(by_tool.values()),
        }


# ---------------------------------------------------------------------------
# 会话令牌：外部平台拿它调用 /api/v1/mcp/
# ---------------------------------------------------------------------------


def mint_session(
    *,
    team_id,
    agent_id,
    change_set_id,
    scene,
    invocation_id=None,
    allow=None,
    max_calls=DEFAULT_MAX_CALLS,
    base_sha="",
    ttl=900,
):
    """签发一个只读、短时、绑定单个变更集的 MCP 会话令牌。"""
    now = int(time.time())
    payload = {
        "sid": uuid.uuid4().hex,
        "team_id": int(team_id),
        "agent_id": int(agent_id) if agent_id else None,
        "scene": str(scene or "")[:32],
        "change_set_id": int(change_set_id) if change_set_id else None,
        "invocation_id": int(invocation_id) if invocation_id else None,
        "allow": list(allow or []),
        "max_calls": int(max_calls),
        "base_sha": str(base_sha or "")[:64],
        "iat": now,
        "exp": now + int(ttl),
    }
    return signing.dumps(payload, salt=SESSION_SALT, compress=True)


def load_session(token):
    payload = signing.loads(token, salt=SESSION_SALT, max_age=SESSION_MAX_AGE)
    if int(payload.get("exp") or 0) < int(time.time()):
        raise signing.SignatureExpired("MCP 会话已过期")
    return payload


def _log_http_call(payload, row):
    """HTTP 入口的调用流水：外部平台没有结束回调，只能逐次落库。"""
    invocation_id = payload.get("invocation_id")
    if not invocation_id:
        return
    try:
        from apps.agents.models import ToolCallLog

        ToolCallLog.objects.create(
            invocation_id=invocation_id,
            tool=row["tool"][:64],
            ok=bool(row["ok"]),
            denied=bool(row["denied"]),
            latency_ms=int(row["latency_ms"]),
            result_bytes=int(row["result_bytes"]),
        )
    except Exception:  # noqa: BLE001 - 审计写失败不能拖垮工具调用
        return


def _build_context(payload):
    from apps.code.models import ChangeSet

    change_set = (
        ChangeSet.objects.select_related("project", "story")
        .filter(
            id=payload.get("change_set_id"),
            project__team_id=payload.get("team_id"),
        )
        .first()
    )
    if change_set is None:
        raise LookupError("变更集不存在或不属于该团队")
    # head 变化后必须重建上下文，不能复用旧 diff
    key = (change_set.id, change_set.head_sha, payload.get("base_sha") or "")
    with _LOCK:
        cached = _CONTEXT_CACHE.get(key)
        if cached is not None:
            _CONTEXT_CACHE.move_to_end(key)
            return cached
    from apps.ai_review.context import build_context

    ctx = build_context(change_set, base_sha=payload.get("base_sha") or None)
    with _LOCK:
        _CONTEXT_CACHE[key] = ctx
        while len(_CONTEXT_CACHE) > MAX_CACHED_CONTEXTS:
            _CONTEXT_CACHE.popitem(last=False)
    return ctx


def http_session(payload):
    """按 sid 复用会话，保证工具调用计数跨请求累计。"""
    sid = payload.get("sid") or ""
    with _LOCK:
        existing = _HTTP_SESSIONS.get(sid)
        if existing is not None:
            _HTTP_SESSIONS.move_to_end(sid)
            return existing
    session = ToolSession(
        None,
        spec={
            "tools": {
                "mode": "auto",
                "allow": payload.get("allow") or [],
                "max_calls": payload.get("max_calls") or DEFAULT_MAX_CALLS,
            }
        },
        allow=payload.get("allow") or [],
        max_calls=payload.get("max_calls") or DEFAULT_MAX_CALLS,
        on_call=lambda row: _log_http_call(payload, row),
        ctx_loader=lambda: _build_context(payload),
    )
    with _LOCK:
        _HTTP_SESSIONS[sid] = session
        while len(_HTTP_SESSIONS) > MAX_CACHED_SESSIONS:
            _HTTP_SESSIONS.popitem(last=False)
    return session


# ---------------------------------------------------------------------------
# JSON-RPC 2.0
# ---------------------------------------------------------------------------


class RpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _result(rpc_id, result):
    return {"jsonrpc": "2.0", "id": rpc_id, "result": result}


def _error(rpc_id, code, message, data=None):
    row = {"code": code, "message": message}
    if data is not None:
        row["data"] = data
    return {"jsonrpc": "2.0", "id": rpc_id, "error": row}


def handle_rpc(payload, session):
    """处理单条 JSON-RPC 请求；返回 dict，通知类消息返回 None。"""
    if not isinstance(payload, dict):
        return _error(None, -32600, "Invalid Request")
    rpc_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        return _error(rpc_id, -32602, "params 必须是对象")

    if method == "initialize":
        return _result(
            rpc_id,
            {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "collab-agent-mcp", "version": "1.0"},
                "capabilities": {"tools": {"listChanged": False}},
            },
        )
    if method == "ping":
        return _result(rpc_id, {})
    if method == "tools/list":
        return _result(rpc_id, {"tools": session.mcp_tools()})
    if method == "tools/call":
        name = str(params.get("name") or "").strip()
        if not name:
            return _error(rpc_id, -32602, "缺少工具名")
        text = session.call(name, params.get("arguments") or {})
        return _result(
            rpc_id,
            {
                "content": [{"type": "text", "text": text}],
                "isError": _is_error_text(text),
            },
        )
    if method == "notifications/initialized":
        return None
    return _error(rpc_id, -32601, f"未知方法：{method}")


def dispatch(payload, session):
    """支持单条与批量请求；批量里全是通知时返回 None。"""
    if isinstance(payload, list):
        results = [handle_rpc(item, session) for item in payload]
        results = [item for item in results if item is not None]
        return results or None
    return handle_rpc(payload, session)


def parse_rpc_body(body):
    if not body:
        raise RpcError(-32700, "Parse error")
    try:
        return json.loads(body)
    except ValueError:
        raise RpcError(-32700, "Parse error")
