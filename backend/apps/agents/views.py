"""智能体平台接口：列表/新建/配置/发布/收藏/预览。

三个边界：
1. 读接口不返回密钥原文，只回显掩码；
2. 写接口限负责人 / 管理员 / 验收负责人；草稿只有创建者能在配置页调试；
3. 预览真的发一次请求，配置错当场暴露，而不是等评审跑到一半失败。
"""

import time

from django.db.models import F, Q
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agents import mcp as mcp_mod
from apps.agents import metrics as metrics_mod
from apps.agents import runtime as runtime_mod
from apps.agents import service as agent_service
from apps.agents import spec as spec_mod
from apps.agents.models import Agent, AgentStar, CapabilityModule, PromptTemplate
from apps.agents.serializers import (
    AgentSerializer,
    AgentUpsertSerializer,
    CapabilityModuleSerializer,
    PreviewSerializer,
    PromptTemplateSerializer,
)
from apps.ai_review.providers import ProviderError
from apps.common.exceptions import ApiError
from apps.common.mixins import TeamContextMixin
from apps.common.permissions import IsTeamMember

MANAGE_ROLES = agent_service.MANAGER_ROLES
TAB_VALUES = {"all", "mine", "starred", "archived"}


def _starred_ids(user, team):
    return set(
        AgentStar.objects.filter(user=user, agent__team=team).values_list(
            "agent_id", flat=True
        )
    )


def _counts(team, user):
    base = Agent.objects.filter(team=team)
    return {
        "all": base.exclude(status=Agent.STATUS_ARCHIVED).count(),
        "mine": base.filter(created_by=user).count(),
        "starred": AgentStar.objects.filter(user=user, agent__team=team).count(),
        "archived": base.filter(status=Agent.STATUS_ARCHIVED).count(),
    }


def _serialize(agent, user):
    return AgentSerializer(
        agent, context={"starred_ids": _starred_ids(user, agent.team)}
    ).data


class AgentListCreateView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, membership = self.get_team_context(request)
        params = request.query_params
        tab = (params.get("tab") or "all").strip()
        if tab not in TAB_VALUES:
            tab = "all"
        rows = Agent.objects.filter(team=team).select_related("created_by")
        if tab == "mine":
            rows = rows.filter(created_by=request.user)
        elif tab == "starred":
            rows = rows.filter(stars__user=request.user)
        elif tab == "archived":
            rows = rows.filter(status=Agent.STATUS_ARCHIVED)
        else:
            rows = rows.exclude(status=Agent.STATUS_ARCHIVED)
        keyword = (params.get("q") or "").strip()
        if keyword:
            rows = rows.filter(
                Q(name__icontains=keyword)
                | Q(slug__icontains=keyword)
                | Q(description__icontains=keyword)
            )
        if params.get("kind"):
            rows = rows.filter(kind=params["kind"])
        rows = rows.distinct().order_by("-updated_at")

        return Response(
            {
                "results": [
                    AgentSerializer(
                        row,
                        context={"starred_ids": _starred_ids(request.user, team)},
                    ).data
                    for row in rows
                ],
                "counts": _counts(team, request.user),
                "can_manage": membership.role in MANAGE_ROLES,
                "my_role": membership.role,
                "providers": [
                    {"value": value, "label": label}
                    for value, label in Agent.PROVIDER_CHOICES
                ],
                "kinds": [
                    {"value": value, "label": label}
                    for value, label in Agent.KIND_CHOICES
                ],
                "presets": Agent.PROVIDER_PRESETS,
                "env_fallback": agent_service.env_ready(),
                "env_key_available": bool(agent_service.env_key()),
                # 平台配置面：工具目录、运行时、输出契约与 MCP 入口
                "tools": agent_service.tools_catalog(),
                "tool_packs": agent_service.tool_packs(),
                "runtimes": spec_mod.RUNTIMES,
                "tool_modes": spec_mod.TOOL_MODES,
                "contracts": spec_mod.OUTPUT_CONTRACTS,
                # 场景只是输入建议，允许用户自定义；模板需手动套用
                "scenes": [
                    {
                        "value": item["value"],
                        "label": item["label"],
                        "summary": item["summary"],
                        "prompt_template": spec_mod.prompt_template_for(
                            item["value"]
                        ),
                    }
                    for item in spec_mod.SCENE_PRESETS
                ],
                "default_instructions": spec_mod.BASE_REVIEW_INSTRUCTIONS,
                "mcp_endpoint": runtime_mod.mcp_public_endpoint(),
            }
        )

    def post(self, request, team_id):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        serializer = AgentUpsertSerializer(data=request.data)
        if not serializer.is_valid():
            raise ApiError(
                400, "INVALID_PARAM", "智能体配置不合法", serializer.errors
            )
        data = serializer.validated_data
        if Agent.objects.filter(team=team, name=data["name"]).exists():
            raise ApiError(400, "AGENT_NAME_TAKEN", "该团队已有同名智能体")
        if Agent.objects.filter(team=team, slug=data["slug"]).exists():
            raise ApiError(400, "AGENT_SLUG_TAKEN", "英文名已被占用，换一个")
        agent = Agent(team=team, created_by=request.user)
        _apply(agent, data)
        agent.save()
        return Response(_serialize(agent, request.user), status=201)


def _resolve_modules(team, module_ids):
    """按 id 取团队能力模块并转成 Spec 结构；已停用/已删除的模块静默忽略。"""
    ids = []
    for raw in module_ids or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value and value not in ids:
            ids.append(value)
    if not ids:
        return []
    rows = CapabilityModule.objects.filter(
        team=team, id__in=ids, enabled=True
    )
    by_id = {row.id: row for row in rows}
    return [by_id[item].as_spec_module() for item in ids if item in by_id]


def _apply(agent, data):
    for key in (
        "name",
        "slug",
        "description",
        "tags",
        "business",
        "prompt",
        "kind",
        "provider",
        "base_url",
        "model",
        "params",
        "enabled",
        "is_default",
        "authorizable",
        "note",
        "runtime",
        "platform_endpoint",
    ):
        if key in data:
            setattr(agent, key, data[key])
    if "api_key" in data:
        # 空串 = 不改动；null = 清空
        agent.set_api_key(data["api_key"])
    if "platform_token" in data:
        agent.set_platform_token(data["platform_token"])
    # 规格是行为配置的唯一入口：没传就用现有草稿 + 当前模型列补齐
    spec_raw = data.get("spec")
    if spec_raw is None:
        spec_raw = dict(agent.spec or {})
        model = dict(spec_raw.get("model") or {})
        model.update(
            {
                "provider": agent.provider or "",
                "base_url": agent.base_url or "",
                "model": agent.model or "",
                "temperature": (agent.params or {}).get("temperature", 0.2),
            }
        )
        spec_raw["model"] = model
        # 只有显式改了 prompt 才按「补充要求」重新判定；仅切模块时保留原
        # instructions，避免一次模块勾选把智能体的提示词整体重写
        if "prompt" in data:
            spec_raw.pop("instructions", None)
            if agent.prompt and not spec_raw.get("team_prompt"):
                spec_raw["team_prompt"] = agent.prompt
    # 用户清空指令时，必须把旧 team_prompt 一起清掉，否则会被旧值粘住
    if "prompt" in data:
        if agent.prompt:
            spec_raw["team_prompt"] = agent.prompt
        else:
            spec_raw.pop("team_prompt", None)
    # 能力模块引用：以 module_ids 为准重新解析，模块提示词升级后保存即生效
    modules = None
    if "module_ids" in data:
        modules = _resolve_modules(agent.team, data["module_ids"])
    agent_service.apply_spec_to_agent(agent, spec_raw, modules=modules)


class AgentDetailView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def _get(self, team, agent_id):
        agent = Agent.objects.filter(id=agent_id, team=team).first()
        if agent is None:
            raise ApiError(404, "AGENT_NOT_FOUND", "智能体不存在")
        return agent

    def get(self, request, team_id, agent_id):
        team, _ = self.get_team_context(request)
        return Response(_serialize(self._get(team, agent_id), request.user))

    def patch(self, request, team_id, agent_id):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        agent = self._get(team, agent_id)
        serializer = AgentUpsertSerializer(
            instance=agent, data=request.data, partial=True
        )
        if not serializer.is_valid():
            raise ApiError(
                400, "INVALID_PARAM", "智能体配置不合法", serializer.errors
            )
        data = serializer.validated_data
        name = data.get("name")
        if name and Agent.objects.filter(team=team, name=name).exclude(
            id=agent.id
        ).exists():
            raise ApiError(400, "AGENT_NAME_TAKEN", "该团队已有同名智能体")
        slug = data.get("slug")
        if slug and Agent.objects.filter(team=team, slug=slug).exclude(
            id=agent.id
        ).exists():
            raise ApiError(400, "AGENT_SLUG_TAKEN", "英文名已被占用，换一个")
        _apply(agent, data)
        agent.save()
        return Response(_serialize(agent, request.user))

    def delete(self, request, team_id, agent_id):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        self._get(team, agent_id).delete()
        return Response(status=204)


class AgentPublishView(TeamContextMixin, APIView):
    """发布 / 归档：发布前校验模型与 Key 是否齐备。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, agent_id, action):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        agent = Agent.objects.filter(id=agent_id, team=team).first()
        if agent is None:
            raise ApiError(404, "AGENT_NOT_FOUND", "智能体不存在")
        if action == "publish":
            if (
                agent.provider != Agent.PROVIDER_FIXTURE
                and agent.runtime != Agent.RUNTIME_REMOTE
            ):
                if not agent.model:
                    raise ApiError(400, "AGENT_NOT_READY", "发布前请先填写模型名")
                if not agent_service.effective_key_available(agent):
                    raise ApiError(
                        400,
                        "AGENT_NOT_READY",
                        "没有可用 Key：智能体未填写，环境变量 AI_API_KEY 也为空",
                    )
            if (
                agent.runtime == Agent.RUNTIME_REMOTE
                and not agent.platform_endpoint
            ):
                raise ApiError(
                    400,
                    "AGENT_NOT_READY",
                    "选择外部平台运行时，发布前必须填写平台地址",
                )
            agent_service.apply_spec_to_agent(agent, agent.spec or {})
            agent.save()
            bump = str(request.data.get("bump") or "minor").strip()
            if bump not in ("major", "minor"):
                raise ApiError(400, "INVALID_PARAM", "bump 只能是 major 或 minor")
            raw_major = request.data.get("major")
            raw_minor = request.data.get("minor")
            major = minor = None
            if raw_major not in (None, "") or raw_minor not in (None, ""):
                try:
                    major = int(raw_major)
                    minor = int(raw_minor)
                except (TypeError, ValueError):
                    raise ApiError(
                        400, "INVALID_PARAM", "版本号必须是 1.0 这样的格式"
                    )
            try:
                agent_service.publish(
                    agent,
                    actor=request.user,
                    note=str(request.data.get("note") or "").strip(),
                    bump=bump,
                    major=major,
                    minor=minor,
                )
            except agent_service.VersionConflict as exc:
                raise ApiError(400, "AGENT_VERSION_CONFLICT", str(exc))
        elif action == "archive":
            agent_service.archive(agent)
        elif action == "draft":
            agent.status = Agent.STATUS_DRAFT
            agent.save(update_fields=["status", "updated_at"])
        else:
            raise ApiError(400, "INVALID_PARAM", "未知的发布动作")
        return Response(_serialize(agent, request.user))


class AgentStarView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, agent_id):
        team, _ = self.get_team_context(request)
        agent = Agent.objects.filter(id=agent_id, team=team).first()
        if agent is None:
            raise ApiError(404, "AGENT_NOT_FOUND", "智能体不存在")
        _, created = AgentStar.objects.get_or_create(
            agent=agent, user=request.user
        )
        if created:
            Agent.objects.filter(id=agent.id).update(star_count=F("star_count") + 1)
        agent.refresh_from_db()
        return Response(
            {"starred": True, "star_count": agent.star_count}
        )

    def delete(self, request, team_id, agent_id):
        team, _ = self.get_team_context(request)
        agent = Agent.objects.filter(id=agent_id, team=team).first()
        if agent is None:
            raise ApiError(404, "AGENT_NOT_FOUND", "智能体不存在")
        removed, _ = AgentStar.objects.filter(
            agent=agent, user=request.user
        ).delete()
        if removed:
            Agent.objects.filter(id=agent.id).update(
                star_count=F("star_count") - 1
            )
        agent.refresh_from_db()
        return Response({"starred": False, "star_count": agent.star_count})


class AgentPreviewView(TeamContextMixin, APIView):
    """配置页右侧的预览调试：按当前智能体的 prompt 与模型回一句。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, agent_id):
        team, membership = self.get_team_context(request)
        agent = Agent.objects.filter(id=agent_id, team=team).first()
        if agent is None:
            raise ApiError(404, "AGENT_NOT_FOUND", "智能体不存在")
        if (
            membership.role not in MANAGE_ROLES
            and agent.created_by_id != request.user.id
        ):
            raise ApiError(403, "ROLE_NOT_ALLOWED", "只有创建者或管理员可以调试")
        serializer = PreviewSerializer(data=request.data)
        if not serializer.is_valid():
            raise ApiError(
                400, "INVALID_PARAM", "调试参数不合法", serializer.errors
            )
        started = time.monotonic()
        try:
            reply = agent_service.preview(
                agent, serializer.validated_data.get("message", "")
            )
        except ProviderError as exc:
            raise ApiError(400, "AGENT_TEST_FAILED", str(exc))
        latency = int((time.monotonic() - started) * 1000)
        return Response(
            {
                "ok": True,
                "latency_ms": latency,
                "model": reply["model"],
                "reply": reply["content"][:400],
            }
        )


class AgentVersionListView(TeamContextMixin, APIView):
    """发布历史：每次发布一份不可变快照，供回滚与横向对比。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, agent_id):
        team, _ = self.get_team_context(request)
        agent = Agent.objects.filter(id=agent_id, team=team).first()
        if agent is None:
            raise ApiError(404, "AGENT_NOT_FOUND", "智能体不存在")
        rows = agent.versions.all()[:50]
        return Response(
            {
                "results": [
                    {
                        "id": row.id,
                        "version": row.version,
                        "major": row.major,
                        "minor": row.minor,
                        "label": row.label,
                        "checksum": row.checksum,
                        "note": row.note,
                        "spec": row.spec,
                        "active": row.id == agent.active_version_id,
                        "created_at": row.created_at,
                    }
                    for row in rows
                ]
            }
        )


class AgentManifestView(TeamContextMixin, APIView):
    """导出可移植 manifest：外部智能体平台据此接入，不需要读本系统代码。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, agent_id):
        team, _ = self.get_team_context(request)
        agent = Agent.objects.filter(id=agent_id, team=team).first()
        if agent is None:
            raise ApiError(404, "AGENT_NOT_FOUND", "智能体不存在")
        spec = agent_service.build_spec(agent)
        return Response(
            {
                "manifest_version": 1,
                "agent": {
                    "id": agent.id,
                    "name": agent.name,
                    "slug": agent.slug,
                    "scene": agent.kind,
                    "version": agent.active_version.label
                    if agent.active_version_id
                    else "0.0",
                },
                "spec": spec,
                "mcp": {
                    "transport": "http-jsonrpc",
                    "endpoint": runtime_mod.mcp_public_endpoint(),
                    "auth": "Bearer <run-scoped session token>",
                    "tools": spec_mod.allowed_tools(spec),
                },
            }
        )


class AgentMetricsView(TeamContextMixin, APIView):
    """效果度量：调用量、成功率、耗时、token、工具、人工采纳率。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, agent_id):
        team, _ = self.get_team_context(request)
        agent = Agent.objects.filter(id=agent_id, team=team).first()
        if agent is None:
            raise ApiError(404, "AGENT_NOT_FOUND", "智能体不存在")
        try:
            days = int(request.query_params.get("days") or 30)
        except (TypeError, ValueError):
            days = 30
        return Response(metrics_mod.agent_metrics(agent, days=days))


class AgentInvocationListView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, agent_id):
        team, _ = self.get_team_context(request)
        agent = Agent.objects.filter(id=agent_id, team=team).first()
        if agent is None:
            raise ApiError(404, "AGENT_NOT_FOUND", "智能体不存在")
        rows = agent.invocations.select_related("version")[:50]
        return Response(
            {
                "results": [
                    {
                        "id": row.id,
                        "scene": row.scene,
                        "mode": row.mode,
                        "status": row.status,
                        "verdict": row.verdict,
                        "version": row.version.version if row.version_id else 0,
                        "tokens": row.tokens_total,
                        "steps": row.steps,
                        "tool_calls": row.tool_calls,
                        "duration_ms": row.duration_ms,
                        "cost_estimate": row.cost_estimate,
                        "error": row.error,
                        "created_at": row.created_at,
                    }
                    for row in rows
                ]
            }
        )


class AgentCatalogView(TeamContextMixin, APIView):
    """配置类页面共用的元数据：MCP 接口、能力包、场景与团队能力模块。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, membership = self.get_team_context(request)
        modules = CapabilityModule.objects.filter(team=team, enabled=True)
        return Response(
            {
                "tools": agent_service.tools_catalog(),
                "tool_packs": agent_service.tool_packs(),
                "modules": CapabilityModuleSerializer(modules, many=True).data,
                "scenes": [
                    {
                        "value": item["value"],
                        "label": item["label"],
                        "summary": item["summary"],
                        "prompt_template": spec_mod.prompt_template_for(
                            item["value"]
                        ),
                    }
                    for item in spec_mod.SCENE_PRESETS
                ],
                "contracts": spec_mod.OUTPUT_CONTRACTS,
                "tool_modes": spec_mod.TOOL_MODES,
                "runtimes": spec_mod.RUNTIMES,
                "mcp_endpoint": runtime_mod.mcp_public_endpoint(),
                "can_manage": membership.role in MANAGE_ROLES,
            }
        )


class PromptTemplateListCreateView(TeamContextMixin, APIView):
    """系统提示词模板库：成员可读，负责人可维护。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, membership = self.get_team_context(request)
        rows = PromptTemplate.objects.filter(team=team).select_related("created_by")
        keyword = (request.query_params.get("q") or "").strip()
        if keyword:
            rows = rows.filter(
                Q(name__icontains=keyword)
                | Q(description__icontains=keyword)
                | Q(content__icontains=keyword)
            )
        scene = (request.query_params.get("scene") or "").strip()
        if scene:
            rows = rows.filter(scene=scene)
        return Response(
            {
                "results": PromptTemplateSerializer(rows, many=True).data,
                "can_manage": membership.role in MANAGE_ROLES,
                "scenes": [
                    {
                        "value": item["value"],
                        "label": item["label"],
                        "summary": item["summary"],
                        "prompt_template": spec_mod.prompt_template_for(
                            item["value"]
                        ),
                    }
                    for item in spec_mod.SCENE_PRESETS
                ],
            }
        )

    def post(self, request, team_id):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        serializer = PromptTemplateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ApiError(400, "INVALID_PARAM", "模板配置不合法", serializer.errors)
        name = serializer.validated_data["name"]
        if PromptTemplate.objects.filter(team=team, name=name).exists():
            raise ApiError(400, "PROMPT_TEMPLATE_TAKEN", "该团队已有同名模板")
        row = serializer.save(team=team, created_by=request.user)
        return Response(PromptTemplateSerializer(row).data, status=201)


class PromptTemplateDetailView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def _get(self, team, template_id):
        row = PromptTemplate.objects.filter(id=template_id, team=team).first()
        if row is None:
            raise ApiError(404, "PROMPT_TEMPLATE_NOT_FOUND", "模板不存在")
        return row

    def get(self, request, team_id, template_id):
        team, _ = self.get_team_context(request)
        return Response(
            PromptTemplateSerializer(self._get(team, template_id)).data
        )

    def patch(self, request, team_id, template_id):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        row = self._get(team, template_id)
        serializer = PromptTemplateSerializer(
            instance=row, data=request.data, partial=True
        )
        if not serializer.is_valid():
            raise ApiError(400, "INVALID_PARAM", "模板配置不合法", serializer.errors)
        name = serializer.validated_data.get("name")
        if name and PromptTemplate.objects.filter(team=team, name=name).exclude(
            id=row.id
        ).exists():
            raise ApiError(400, "PROMPT_TEMPLATE_TAKEN", "该团队已有同名模板")
        row = serializer.save()
        return Response(PromptTemplateSerializer(row).data)

    def delete(self, request, team_id, template_id):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        self._get(team, template_id).delete()
        return Response(status=204)


class CapabilityModuleListCreateView(TeamContextMixin, APIView):
    """能力模块：从现有 MCP 接口里选一组，配一段说明，供智能体引用。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, membership = self.get_team_context(request)
        rows = CapabilityModule.objects.filter(team=team).select_related(
            "created_by"
        )
        keyword = (request.query_params.get("q") or "").strip()
        if keyword:
            rows = rows.filter(
                Q(name__icontains=keyword) | Q(summary__icontains=keyword)
            )
        if request.query_params.get("enabled") in ("1", "true"):
            rows = rows.filter(enabled=True)
        kind = (request.query_params.get("kind") or "").strip()
        if kind:
            rows = rows.filter(kind=kind)
        return Response(
            {
                "results": CapabilityModuleSerializer(rows, many=True).data,
                "can_manage": membership.role in MANAGE_ROLES,
                "tool_packs": agent_service.tool_packs(),
                "tools": agent_service.tools_catalog(),
                "kinds": [
                    {"value": value, "label": label}
                    for value, label in CapabilityModule.KIND_CHOICES
                ],
                "mcp_endpoint": runtime_mod.mcp_public_endpoint(),
            }
        )

    def post(self, request, team_id):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        serializer = CapabilityModuleSerializer(data=request.data)
        if not serializer.is_valid():
            raise ApiError(400, "INVALID_PARAM", "模块配置不合法", serializer.errors)
        name = serializer.validated_data["name"]
        if CapabilityModule.objects.filter(team=team, name=name).exists():
            raise ApiError(400, "MODULE_NAME_TAKEN", "该团队已有同名能力模块")
        row = serializer.save(team=team, created_by=request.user)
        return Response(CapabilityModuleSerializer(row).data, status=201)


class CapabilityModuleDetailView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def _get(self, team, module_id):
        row = CapabilityModule.objects.filter(id=module_id, team=team).first()
        if row is None:
            raise ApiError(404, "MODULE_NOT_FOUND", "能力模块不存在")
        return row

    def get(self, request, team_id, module_id):
        team, _ = self.get_team_context(request)
        return Response(CapabilityModuleSerializer(self._get(team, module_id)).data)

    def patch(self, request, team_id, module_id):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        row = self._get(team, module_id)
        serializer = CapabilityModuleSerializer(
            instance=row, data=request.data, partial=True
        )
        if not serializer.is_valid():
            raise ApiError(400, "INVALID_PARAM", "模块配置不合法", serializer.errors)
        name = serializer.validated_data.get("name")
        if name and CapabilityModule.objects.filter(team=team, name=name).exclude(
            id=row.id
        ).exists():
            raise ApiError(400, "MODULE_NAME_TAKEN", "该团队已有同名能力模块")
        row = serializer.save()
        return Response(CapabilityModuleSerializer(row).data)

    def delete(self, request, team_id, module_id):
        team, _ = self.get_team_context(request, required_roles=MANAGE_ROLES)
        self._get(team, module_id).delete()
        return Response(status=204)


class McpEndpointView(APIView):
    """MCP over HTTP：外部智能体平台用运行时会话令牌调用本系统能力。

    这里没有 team_id 路径参数，鉴权完全靠签名令牌：令牌里已经绑定团队、
    变更集与工具白名单，篡改任何一个字段都会验签失败。
    """

    authentication_classes = []
    permission_classes = []

    def post(self, request):
        header = request.META.get("HTTP_AUTHORIZATION") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not token:
            token = str(request.META.get("HTTP_X_MCP_SESSION") or "").strip()
        if not token:
            return Response(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32001, "message": "缺少 MCP 会话令牌"},
                },
                status=401,
            )
        try:
            payload = mcp_mod.load_session(token)
            session = mcp_mod.http_session(payload)
        except Exception as exc:  # noqa: BLE001 - 验签失败统一返回 401
            return Response(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": -32001,
                        "message": f"会话令牌无效或已过期：{type(exc).__name__}",
                    },
                },
                status=401,
            )
        body = request.data
        try:
            result = mcp_mod.dispatch(body, session)
        except mcp_mod.RpcError as exc:
            result = mcp_mod._error(None, exc.code, exc.message, exc.data)
        if result is None:
            return Response(status=204)
        return Response(result)
