"""通用智能体运行时：只认规格、工具会话与输出解析器，不认具体场景。

内嵌运行时负责「循环 → 调工具 → 回灌 → 收敛」；外部平台运行时只负责
把 manifest、输入与会话令牌发过去，并把结构化结果收回来。两条路径的
限额、失败语义与审计口径保持一致。
"""

import json
import time
import urllib.error
import urllib.request

from django.conf import settings


class AgentLoopError(Exception):
    """无法收敛（超时/超步数/输出不合法）；上层据此标记调用失败。"""


class RemoteAgentError(Exception):
    """外部平台不可用或返回不合法；不静默退回内嵌。"""


def assistant_message(reply):
    """把 provider 回复转成 OpenAI 兼容的 assistant 消息。"""
    calls = [
        {
            "id": call["id"],
            "type": "function",
            "function": {
                "name": call["name"],
                "arguments": call["arguments"],
            },
        }
        for call in reply.get("tool_calls") or []
    ]
    message = {"role": "assistant", "content": reply.get("content") or ""}
    if calls:
        message["tool_calls"] = calls
    return message


def run_loop(
    provider,
    messages,
    session,
    *,
    limits=None,
    parser=None,
    deadline=None,
    on_step=None,
    correction_text="上一条回复无法解析为 JSON。请只输出合法 JSON，不要任何其它文字。",
):
    """跑一次通用智能体循环。

    返回 dict：payload / tokens / steps / trace。
    parser 为 None 时直接把最终文本作为 payload。
    """
    limits = limits or {}
    max_steps = max(1, int(limits.get("max_steps") or 12))
    token_budget = int(limits.get("token_budget") or 0)
    timeout_seconds = int(limits.get("timeout_seconds") or 600)
    if deadline is None:
        deadline = time.monotonic() + timeout_seconds

    convo = list(messages)
    tools = session.tool_specs() if session is not None else []
    trace = []
    tokens = 0
    steps = 0
    corrected = False

    while True:
        if time.monotonic() > deadline:
            raise AgentLoopError("超出 wall-clock 上限，已中止")
        if token_budget and tokens >= token_budget:
            raise AgentLoopError(f"超出单轮 token 预算（{token_budget}）")
        if steps >= max_steps:
            raise AgentLoopError(f"超过 {max_steps} 步仍未收敛，判定失败")

        # 最后一步强制收口：不再给工具，只要结论
        force_final = bool(tools) and steps >= max_steps - 1
        if force_final:
            convo.append(
                {
                    "role": "user",
                    "content": "已达步数上限，不要再调用工具，立即按约定输出 JSON 结论。",
                }
            )
        reply = provider.chat(convo, tools=None if force_final else (tools or None))
        steps += 1
        tokens += int(reply.get("tokens") or 0)
        calls = reply.get("tool_calls") or []

        if calls and session is not None and not force_final:
            convo.append(assistant_message(reply))
            for call in calls:
                started = time.monotonic()
                output = session.call(call["name"], call["arguments"])
                trace.append(
                    {
                        "step": steps,
                        "tool": call["name"],
                        "args": str(call["arguments"])[:200],
                        "result_chars": len(output),
                        "latency_ms": int(
                            (time.monotonic() - started) * 1000
                        ),
                    }
                )
                convo.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": output,
                    }
                )
            if on_step is not None:
                try:
                    on_step(steps, trace)
                except Exception:  # noqa: BLE001 - 进度上报不影响循环
                    pass
            continue

        content = reply.get("content") or ""
        payload = parser(content) if parser is not None else content
        if payload is not None:
            trace.append({"step": steps, "action": "final"})
            return {
                "payload": payload,
                "tokens": tokens,
                "steps": steps,
                "trace": trace,
            }
        if corrected:
            raise AgentLoopError("模型输出不是合法 JSON，纠正一次后仍失败")
        corrected = True
        trace.append({"step": steps, "action": "bad_json"})
        convo.append(assistant_message(reply))
        convo.append({"role": "user", "content": correction_text})


def mcp_public_endpoint():
    """外部平台回调本系统 MCP 的地址；生产必须在环境变量里配绝对地址。"""
    return (
        str(getattr(settings, "AGENT_MCP_PUBLIC_URL", "") or "").strip()
        or "/api/v1/mcp/"
    )


def invoke_remote(endpoint, token, payload, timeout=600):
    """调用外部智能体平台。

    约定：请求体 {manifest, input, mcp:{endpoint, token}}；平台可以直接
    返回结构化结果，也可以用 {"result": ...} 包一层。
    """
    target = (endpoint or "").strip()
    if not target.startswith(("http://", "https://")):
        raise RemoteAgentError("外部平台地址未配置或不是 http(s) 地址")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        target, data=body, headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RemoteAgentError(f"外部平台返回 {exc.code}：{detail}")
    except Exception as exc:  # noqa: BLE001 - 网络/解析错误统一包装
        raise RemoteAgentError(f"调用外部平台失败：{type(exc).__name__}")
    try:
        data = json.loads(raw)
    except ValueError:
        raise RemoteAgentError("外部平台返回的不是合法 JSON")
    if isinstance(data, dict) and isinstance(data.get("result"), dict):
        data = data["result"]
    if not isinstance(data, dict):
        raise RemoteAgentError("外部平台返回结构不合法")
    return data
