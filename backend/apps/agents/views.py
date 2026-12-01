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

from apps.agents import service as agent_service
from apps.agents.models import Agent, AgentStar
from apps.agents.serializers import (
    AgentSerializer,
    AgentUpsertSerializer,
    PreviewSerializer,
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
    ):
        if key in data:
            setattr(agent, key, data[key])
    if "api_key" in data:
        # 空串 = 不改动；null = 清空
        agent.set_api_key(data["api_key"])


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
            if agent.provider != Agent.PROVIDER_FIXTURE:
                if not agent.model:
                    raise ApiError(400, "AGENT_NOT_READY", "发布前请先填写模型名")
                if not agent_service.effective_key_available(agent):
                    raise ApiError(
                        400,
                        "AGENT_NOT_READY",
                        "没有可用 Key：智能体未填写，环境变量 AI_API_KEY 也为空",
                    )
            agent_service.publish(agent)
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
