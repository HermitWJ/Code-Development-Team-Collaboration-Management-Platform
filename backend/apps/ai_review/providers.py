"""模型客户端：不绑定一家，统一按 OpenAI 兼容协议调用。

- openai：DeepSeek / 混元 / 任何兼容 /chat/completions 的端点；
- fixture：离线确定性桩，只用于本地联调与 CI 烟测，不做任何判断；
- scripted：测试注入一串预设回复。

密钥只从 settings（环境变量）读，不进数据库、不写日志、不回显到接口。
"""

import json
import urllib.error
import urllib.request

from apps.ai_review import config


class ProviderError(Exception):
    """模型不可用或返回不可解析；上层据此把 run 标成失败。"""


class BaseProvider:
    name = "base"
    model = ""

    def chat(self, messages, tools=None):
        raise NotImplementedError


def _parse_openai(payload):
    choice = (payload.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    calls = []
    for index, call in enumerate(message.get("tool_calls") or []):
        function = call.get("function") or {}
        calls.append(
            {
                "id": call.get("id") or f"call_{index}",
                "name": function.get("name") or "",
                "arguments": function.get("arguments") or "{}",
            }
        )
    usage = payload.get("usage") or {}
    return {
        "content": message.get("content") or "",
        "tool_calls": calls,
        "tokens": int(usage.get("total_tokens") or 0),
    }


class OpenAICompatProvider(BaseProvider):
    name = "openai"

    def __init__(
        self,
        base_url=None,
        api_key=None,
        model=None,
        timeout=None,
        temperature=None,
    ):
        self.base_url = (base_url or config.api_base()).rstrip("/")
        self.api_key = api_key or config.api_key()
        self.model = model or config.model_name()
        self.timeout = timeout or config.timeout_seconds()
        self.temperature = (
            config.temperature() if temperature is None else float(temperature)
        )

    def chat(self, messages, tools=None):
        if not self.api_key:
            raise ProviderError(
                "未配置 AI_API_KEY：请在环境变量里设置后重启服务"
            )
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise ProviderError(f"模型接口返回 {exc.code}：{detail}")
        except Exception as exc:  # noqa: BLE001 - 网络/解析错误统一包装
            raise ProviderError(f"调用模型失败：{type(exc).__name__}")
        return _parse_openai(payload)


FIXTURE_PAYLOAD = {
    "summary": "本地桩：未调用真实模型，仅验证链路",
    "requirement_coverage": [],
    "security_check": [
        {"category": "authz", "status": "na", "note": "本地桩未执行"},
        {"category": "xss", "status": "na", "note": "本地桩未执行"},
        {"category": "secret", "status": "na", "note": "本地桩未执行"},
        {"category": "sql", "status": "na", "note": "本地桩未执行"},
        {"category": "path", "status": "na", "note": "本地桩未执行"},
        {"category": "exec", "status": "na", "note": "本地桩未执行"},
    ],
    "issues": [],
    "not_covered": ["本地桩，未做真实评审"],
}


class FixtureProvider(BaseProvider):
    """确定性桩：固定返回一份结构合法的 payload，走完落库与门禁链路。"""

    name = "fixture"
    model = "fixture"

    def chat(self, messages, tools=None):
        return {
            "content": json.dumps(FIXTURE_PAYLOAD, ensure_ascii=False),
            "tool_calls": [],
            "tokens": 0,
        }


class ScriptedProvider(BaseProvider):
    """按预设顺序回放回复，用于单测/烟测断言具体分支。"""

    name = "scripted"
    model = "scripted"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, messages, tools=None):
        self.calls += 1
        if not self.replies:
            raise ProviderError("脚本化模型没有更多回复")
        reply = self.replies.pop(0)
        if isinstance(reply, str):
            reply = {"content": reply, "tool_calls": []}
        reply.setdefault("tool_calls", [])
        reply.setdefault("tokens", 0)
        return reply


def build_provider(name=None, **kwargs):
    name = (name or config.provider_name()).lower()
    if name == "fixture":
        return FixtureProvider()
    if name == "scripted":
        replies = kwargs.get("replies") or []
        return ScriptedProvider(replies)
    if name in ("openai", "deepseek", "hunyuan"):
        return OpenAICompatProvider(**kwargs)
    raise ProviderError(f"未知的 AI_REVIEW_PROVIDER：{name}")


def get_provider():
    return build_provider()
