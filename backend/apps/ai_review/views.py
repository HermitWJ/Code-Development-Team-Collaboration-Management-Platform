"""AI 评审接口：触发一轮评审、读取最近结论与两个汇总面板。

权限与人工评审保持一致：读接口团队成员即可；触发评审限评审角色
（负责人 / 管理员 / 验收负责人），与「谁能下评审结论」同一把尺子。
"""

from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agents import service as agents_service
from apps.agents.models import Agent
from apps.ai_review import config, service
from apps.ai_review.models import AIReviewRun
from apps.ai_review.serializers import AIReviewRunSerializer
from apps.code.models import ChangeSet
from apps.code.review_service import REVIEWER_ROLES
from apps.common.exceptions import ApiError
from apps.common.mixins import TeamContextMixin
from apps.common.permissions import IsTeamMember


def _ai_ready(team):
    """可用性判定：团队里已发布的代码评审智能体优先，环境变量作为兜底。"""
    if not config.enabled():
        return False, "AI 评审未启用", []
    capabilities = agents_service.capabilities(
        team, kind=Agent.KIND_CODE_REVIEW
    )
    if capabilities:
        return True, "", capabilities
    if agents_service.env_ready():
        return True, "", []
    return (
        False,
        "还没有已发布的「代码评审」智能体，请到「智能体平台」新建并发布一个",
        [],
    )


class ChangeSetAIReviewView(TeamContextMixin, APIView):
    """GET 取最近结论与汇总；POST 触发一轮（手动复评）。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def _change_set(self, team, change_set_id):
        change_set = (
            ChangeSet.objects.filter(
                id=change_set_id, project__team=team
            )
            .select_related("project", "story", "assignee")
            .first()
        )
        if change_set is None:
            raise ApiError(404, "CHANGE_SET_NOT_FOUND", "变更集不存在")
        return change_set

    def _payload(self, change_set):
        summary = service.review_summary(change_set)
        latest = service.fail_if_orphaned(summary["latest_run"])
        if latest is not summary["latest_run"]:
            summary["latest_run"] = latest
        ready, reason, agents = _ai_ready(change_set.project.team)
        # 排队超过 90 秒、或运行超过超时时间还没结束：多半是没 worker 或执行被中断
        stalled = bool(latest) and (
            (
                latest.status == AIReviewRun.STATUS_QUEUED
                and (timezone.now() - latest.created_at).total_seconds() > 90
            )
            or (
                latest.status == AIReviewRun.STATUS_RUNNING
                and (
                    timezone.now()
                    - (latest.started_at or latest.created_at)
                ).total_seconds()
                > config.timeout_seconds() + 120
            )
        )
        return {
            "latest": (
                AIReviewRunSerializer(latest).data if latest else None
            ),
            "runs": AIReviewRunSerializer(
                list(change_set.ai_runs.all()[:20]), many=True
            ).data,
            "stale": summary["stale"],
            "stalled": stalled,
            "comments": summary["comments"],
            "commits": summary["commits"],
            "agents": agents,
            "config": {
                "enabled": config.enabled(),
                "ready": ready,
                "reason": reason,
                "provider": config.provider_name(),
                "model": config.model_name(),
                "env_fallback": agents_service.env_ready(),
                "auto_refresh": service.config_auto_refresh(),
                "prompt_version": config.prompt_version(),
            },
        }

    def get(self, request, team_id, change_set_id):
        team, _ = self.get_team_context(request)
        change_set = self._change_set(team, change_set_id)
        return Response(self._payload(change_set))

    def post(self, request, team_id, change_set_id):
        team, membership = self.get_team_context(request)
        if membership.role not in REVIEWER_ROLES:
            raise ApiError(
                403,
                "REVIEWER_ROLE_REQUIRED",
                "只有团队管理员或验收负责人可以触发 AI 评审",
            )
        change_set = self._change_set(team, change_set_id)
        focus = str(request.data.get("focus") or "").strip()[:200]
        force = bool(request.data.get("force"))
        raw_agent = request.data.get("agent_id")
        try:
            agent_id = int(raw_agent) if raw_agent not in (None, "", 0) else None
        except (TypeError, ValueError):
            raise ApiError(400, "INVALID_PARAM", "agent_id 不合法")
        mode = str(request.data.get("mode") or "fast").strip()
        if mode not in (AIReviewRun.MODE_FAST, AIReviewRun.MODE_DEEP):
            raise ApiError(400, "INVALID_PARAM", "mode 只能是 fast 或 deep")
        paths = request.data.get("paths") or []
        if not isinstance(paths, list):
            raise ApiError(400, "INVALID_PARAM", "paths 必须是数组")
        paths = [str(path)[:300] for path in paths][:20]
        if mode == AIReviewRun.MODE_DEEP and not paths:
            raise ApiError(400, "INVALID_PARAM", "深入评审需要指定文件")
        run = service.trigger_review(
            change_set,
            actor=request.user,
            trigger=AIReviewRun.TRIGGER_MANUAL,
            focus=focus,
            force=force,
            agent_id=agent_id,
            mode=mode,
            target_paths=paths,
        )
        data = self._payload(change_set)
        data["triggered"] = AIReviewRunSerializer(run).data
        return Response(data)
