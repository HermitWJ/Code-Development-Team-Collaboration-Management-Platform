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

from apps.agents import catalog, spec as spec_mod
from apps.agents.models import Agent, AgentInvocation, AgentVersion, ToolCallLog
from apps.ai_review import config
from apps.ai_review.providers import (
    FixtureProvider,
    OpenAICompatProvider,
    ProviderError,
)
from apps.common.permissions import REVIEWER_ROLES

# 谁能改智能体：与"谁能下评审结论"同一把尺子（含验收负责人）
MANAGER_ROLES = REVIEWER_ROLES


class VersionConflict(Exception):
    """用户指定的版本号不合法或与已有版本冲突。"""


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
    rows = []
    for row in published_agents(team, kind=kind):
        spec = spec_mod.build_effective_spec(row)
        rows.append(
            {
                "id": row.id,
                "name": row.name,
                "slug": row.slug,
                "kind": row.kind,
                "kind_label": spec_mod.scene_label(row.kind),
                "provider": row.provider,
                "provider_label": row.get_provider_display(),
                "model": row.model,
                "description": row.description,
                "tags": row.tags or [],
                "is_default": row.is_default,
                "has_key": row.has_key,
                "key_hint": row.key_hint,
                "use_count": row.use_count,
                "runtime": row.runtime,
                "version": row.active_version.version
                if row.active_version_id
                else 0,
                "version_label": row.active_version.label
                if row.active_version_id
                else "0.0",
                "tools": spec_mod.allowed_tools(spec),
            }
        )
    return rows


def build_spec(agent):
    """运行侧拿规格的唯一入口：版本优先、草稿其次、旧列派生兜底。"""
    return spec_mod.build_effective_spec(agent)


def apply_spec_to_agent(agent, raw_spec, modules=None):
    """把平台提交的规格归一化，并同步旧列（provider/model/prompt）保持兼容。

    modules 是已解析的能力模块快照（来自团队能力模块表）；传 None 表示
    「沿用当前草稿里的模块」，避免只改提示词时把模块清空。
    """
    raw = dict(raw_spec or {})
    # 场景列是权威值：避免只改 kind 时旧 spec.scene 把提示词又拉回旧场景
    raw["scene"] = getattr(agent, "kind", "") or spec_mod.SCENE_CODE_REVIEW
    if modules is not None:
        raw["modules"] = list(modules)
    elif "modules" not in raw:
        raw["modules"] = list((agent.spec or {}).get("modules") or [])
    # 页面上「指令」字段是团队 Prompt 的权威来源：它变了就以它为准，
    # 避免旧 spec 里的 team_prompt 覆盖新输入。
    if getattr(agent, "prompt", ""):
        raw["team_prompt"] = agent.prompt
    model = dict(raw.get("model") or {})
    model.setdefault("provider", agent.provider or "")
    model.setdefault("base_url", agent.base_url or "")
    model.setdefault("model", agent.model or "")
    model.setdefault(
        "temperature", (agent.params or {}).get("temperature", 0.2)
    )
    raw["model"] = model
    normalized = spec_mod.normalize_spec(
        raw,
        scene=getattr(agent, "kind", spec_mod.SCENE_CODE_REVIEW),
        legacy_prompt=getattr(agent, "prompt", "") or "",
    )
    agent.spec = normalized
    # 兼容旧字段：prompt 现在镜像完整系统提示词，旧调用方仍能读到
    agent.prompt = (normalized.get("instructions") or "")[:8000]
    # 服务商不做白名单收敛：自定义服务商只要兼容 OpenAI 协议就能用，
    # 地址与密钥由用户自己填，保存时不改写用户的选择。
    provider = str(model.get("provider") or "").strip()
    if provider:
        agent.provider = provider[:24]
    elif not agent.provider:
        agent.provider = Agent.PROVIDER_OPENAI
    if model.get("base_url"):
        agent.base_url = model["base_url"]
    if model.get("model"):
        agent.model = model["model"]
    params = dict(agent.params or {})
    params["temperature"] = model.get("temperature", 0.2)
    # 单次 HTTP 调用超时跟随规格，避免整轮限时 600s、单请求 60s 就断
    params["timeout"] = int(
        (normalized.get("limits") or {}).get("timeout_seconds") or 300
    )
    agent.params = params
    return normalized


def publish(agent, actor=None, note="", bump=None, major=None, minor=None):
    """发布 = 固化一份不可变规格快照，并把它设为运行版本。

    版本号由用户指定，形如 1.0 / 1.1 / 2.0：
    - 大版本：主版本 +1，次版本归零；
    - 小版本：主版本不变，次版本 +1；
    - 也允许直接填一个更大的版本号（如 1.0 → 1.5）。
    内容与当前版本完全一致且未显式指定新版本时，不制造空版本。
    """
    raw = dict(agent.spec or {})
    raw["scene"] = agent.kind or spec_mod.SCENE_CODE_REVIEW
    if agent.prompt:
        raw["team_prompt"] = agent.prompt
    normalized = spec_mod.normalize_spec(
        raw,
        scene=agent.kind,
        legacy_prompt=agent.prompt or "",
    )
    checksum = spec_mod.spec_checksum(normalized)
    latest = (
        AgentVersion.objects.filter(agent=agent).order_by("-version").first()
    )
    explicit = major is not None and minor is not None
    if explicit:
        try:
            major, minor = int(major), int(minor)
        except (TypeError, ValueError):
            raise VersionConflict("版本号必须是数字，形如 1.0")
    elif latest is None:
        major, minor = 1, 0
    elif bump == "major":
        major, minor = latest.major + 1, 0
    else:
        major, minor = latest.major, latest.minor + 1
    if major < 1 or minor < 0:
        raise VersionConflict("版本号必须形如 1.0，主版本从 1 开始")
    existing = AgentVersion.objects.filter(
        agent=agent, major=major, minor=minor
    ).first()
    if existing is not None:
        if existing.checksum != checksum:
            raise VersionConflict(
                f"版本 v{major}.{minor} 已存在且内容不同，请换一个版本号"
            )
        # 同版本号同内容：幂等成功，不重复建快照
        version = existing
    elif latest is not None and (major, minor) < (latest.major, latest.minor):
        raise VersionConflict(
            f"新版本号必须大于当前版本 v{latest.label}"
        )
    elif latest is not None and latest.checksum == checksum and not explicit:
        # 内容没变：不制造只有版本号变化的空快照
        version = latest
    else:
        version = AgentVersion.objects.create(
            agent=agent,
            version=(latest.version + 1) if latest else 1,
            major=major,
            minor=minor,
            spec=normalized,
            checksum=checksum,
            note=(note or "")[:200],
            created_by=actor,
        )
    agent.spec = normalized
    agent.active_version = version
    agent.status = Agent.STATUS_PUBLISHED
    agent.enabled = True
    agent.published_at = timezone.now()
    agent.save(
        update_fields=[
            "spec",
            "active_version",
            "status",
            "enabled",
            "published_at",
            "updated_at",
        ]
    )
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


def tools_catalog():
    """平台配置页用：所有可授权工具及其作用域与所属能力包。"""
    return [
        {
            "name": item["name"],
            "title": item["title"],
            "description": item["description"],
            "scope": item["scope"],
            "pack": item["pack"],
            "read_only": item["read_only"],
        }
        for item in catalog.TOOL_CATALOG
    ]


def tool_packs():
    """按功能类型聚合的工具包，配置页渲染为折叠卡片。"""
    return catalog.tool_packs()


# ---------------------------------------------------------------------------
# 调用账本：每次运行一条 invocation，工具调用结束后批量落库
# ---------------------------------------------------------------------------


def estimate_cost(spec, tokens_total):
    pricing = (spec or {}).get("pricing") or {}
    # 只有总量时按输出单价保守估算；有输入/输出拆分时按各自单价
    rate = float(pricing.get("output_per_1k") or 0)
    return round(tokens_total / 1000.0 * rate, 6)


def start_invocation(
    agent,
    team,
    *,
    scene,
    change_set=None,
    review_run=None,
    mode="",
    input_summary="",
):
    version = agent.active_version if agent is not None else None
    try:
        return AgentInvocation.objects.create(
            agent=agent,
            version=version,
            team=team,
            scene=(scene or "")[:32],
            mode=(mode or "")[:16],
            status=AgentInvocation.STATUS_RUNNING,
            change_set=change_set,
            review_run=review_run,
            input_summary=(input_summary or "")[:300],
            started_at=timezone.now(),
        )
    except Exception:  # noqa: BLE001 - 账本写失败不能阻断业务
        return None


def finish_invocation(
    invocation,
    *,
    status,
    verdict="",
    tokens_total=0,
    steps=0,
    duration_ms=0,
    error="",
    trace=None,
    tool_rows=None,
    spec=None,
):
    if invocation is None:
        return None
    rows = list(tool_rows or [])
    invocation.status = status
    invocation.verdict = (verdict or "")[:32]
    invocation.tokens_total = int(tokens_total or 0)
    invocation.steps = int(steps or 0)
    invocation.tool_calls = len(rows)
    invocation.duration_ms = int(duration_ms or 0)
    invocation.error = (error or "")[:500]
    invocation.trace = (trace or [])[:200]
    invocation.cost_estimate = estimate_cost(spec or {}, tokens_total)
    invocation.finished_at = timezone.now()
    invocation.save(
        update_fields=[
            "status",
            "verdict",
            "tokens_total",
            "steps",
            "tool_calls",
            "duration_ms",
            "error",
            "trace",
            "cost_estimate",
            "finished_at",
        ]
    )
    if rows:
        try:
            ToolCallLog.objects.bulk_create(
                [
                    ToolCallLog(
                        invocation=invocation,
                        tool=str(row.get("tool") or "")[:64],
                        ok=bool(row.get("ok")),
                        denied=bool(row.get("denied")),
                        latency_ms=int(row.get("latency_ms") or 0),
                        result_bytes=int(row.get("result_bytes") or 0),
                    )
                    for row in rows
                ]
            )
        except Exception:  # noqa: BLE001 - 流水写失败不能覆盖评审结论
            pass
    return invocation


def preview(agent, message):
    """配置页右侧的预览调试：按该智能体的完整指令 + 模型回一句。

    这里不注入变更集上下文，也不执行工具：预览只验证「指令 + 模型」通不通，
    真实工具链路在评审运行时由 MCP 会话承载。
    """
    provider = build_provider(agent, timeout=30)
    spec = build_spec(agent)
    messages = []
    instructions = (spec.get("instructions") or "").strip()
    if instructions:
        messages.append({"role": "system", "content": instructions})
    messages.append({"role": "user", "content": message or "你好"})
    reply = provider.chat(messages, tools=None)
    return {
        "content": (reply.get("content") or "").strip()[:2000],
        "model": agent.model or provider.model,
    }
