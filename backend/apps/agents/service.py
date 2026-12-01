"""Agent 解析、发布状态与模型客户端构建。

解析顺序（代码评审为例）：
1. 调用方显式指定智能体（页面选中的那一个）；
2. 团队该 kind 的默认智能体；
3. 团队该 kind 任一已发布且启用的智能体；
4. 都为空时回落到环境变量配置（兼容老部署），仍为空则明确报"未配置"。

只有「已发布 + 启用」的智能体才会进入场景选择器和运行时解析；
草稿只有创建者能在配置页调试，避免半成品被误用。
"""

from django.utils import timezone

from apps.agents.models import Agent
from apps.ai_review import config
from apps.ai_review.providers import (
    FixtureProvider,
    OpenAICompatProvider,
    ProviderError,
)

# 谁能改智能体：与"谁能下评审结论"同一把尺子（含验收负责人）
MANAGER_ROLES = {"owner", "admin", "acceptor"}


def list_agents(team, kind=None, status=None, only_published=False):
    rows = Agent.objects.filter(team=team)
    if kind:
        rows = rows.filter(kind=kind)
    if status:
        rows = rows.filter(status=status)
    if only_published:
        rows = rows.filter(
            status=Agent.STATUS_PUBLISHED, enabled=True
        )
    return rows


def published_agents(team, kind=None):
    return list_agents(team, kind=kind, only_published=True)


def default_agent(team, kind=Agent.KIND_CODE_REVIEW):
    rows = published_agents(team, kind=kind)
    for row in rows:
        if row.is_default:
            return row
    return rows[0] if rows else None


def resolve_agent(team, agent_id=None, kind=Agent.KIND_CODE_REVIEW):
    if agent_id:
        row = Agent.objects.filter(id=agent_id, team=team).first()
        if row is None:
            raise ProviderError("指定的智能体不存在或不属于该团队")
        if not row.enabled:
            raise ProviderError(f"智能体「{row.name}」已停用")
        if row.status != Agent.STATUS_PUBLISHED:
            raise ProviderError(
                f"智能体「{row.name}」还是草稿，请先发布后再接入"
            )
        return row
    return default_agent(team, kind=kind)


def env_ready():
    """环境变量里是否配了可用的模型凭据（老部署的兜底通道）。"""
    if not config.enabled():
        return False
    if config.provider_name() == "fixture":
        return True
    return bool(config.api_key())


def env_key():
    """环境变量里的兜底 Key：智能体没单独填 Key 时用它调模型。"""
    return config.api_key()


def effective_key_available(agent):
    return bool(agent and agent.has_key) or bool(env_key())


def build_provider(agent, timeout=None):
    if agent is None:
        raise ProviderError("未配置智能体")
    params = agent.params or {}
    if agent.provider == Agent.PROVIDER_FIXTURE:
        return FixtureProvider()
    key = agent.get_api_key() or env_key()
    if not key:
        raise ProviderError(
            f"智能体「{agent.name}」没有填写 API Key，环境变量 AI_API_KEY 也为空"
        )
    return OpenAICompatProvider(
        base_url=agent.resolved_base_url,
        api_key=key,
        model=agent.model or config.model_name(),
        timeout=int(params.get("timeout") or timeout or config.timeout_seconds()),
        temperature=params.get("temperature"),
    )


def capabilities(team, kind=None):
    """给使用方做选择器的清单：只含已发布且启用的智能体。"""
    return [
        {
            "id": row.id,
            "name": row.name,
            "slug": row.slug,
            "kind": row.kind,
            "kind_label": row.get_kind_display(),
            "provider": row.provider,
            "provider_label": row.get_provider_display(),
            "model": row.model,
            "description": row.description,
            "tags": row.tags or [],
            "is_default": row.is_default,
            "has_key": row.has_key,
            "key_hint": row.key_hint,
            "use_count": row.use_count,
        }
        for row in published_agents(team, kind=kind)
    ]


def publish(agent):
    agent.status = Agent.STATUS_PUBLISHED
    agent.enabled = True
    agent.published_at = timezone.now()
    agent.save(update_fields=["status", "enabled", "published_at", "updated_at"])
    return agent


def archive(agent):
    agent.status = Agent.STATUS_ARCHIVED
    agent.is_default = False
    agent.save(update_fields=["status", "is_default", "updated_at"])
    return agent


def mark_used(agent):
    """记录一次真实调用，供卡片上显示使用次数。"""
    if agent is None:
        return
    Agent.objects.filter(id=agent.id).update(use_count=agent.use_count + 1)
    agent.use_count += 1


def preview(agent, message):
    """配置页右侧的预览调试：直接按该智能体的 prompt + 模型回一句。"""
    provider = build_provider(agent, timeout=30)
    messages = []
    if (agent.prompt or "").strip():
        messages.append({"role": "system", "content": agent.prompt.strip()})
    messages.append({"role": "user", "content": message or "你好"})
    reply = provider.chat(messages, tools=None)
    return {
        "content": (reply.get("content") or "").strip()[:2000],
        "model": agent.model or provider.model,
    }
