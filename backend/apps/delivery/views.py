"""交付部署域接口。

- 读：流水线列表/详情、分支候选、部署记录、增量日志；
- 写：流水线增删改（管理者）、触发部署/取消/回退（团队成员，受分支白名单约束）。

请求体永远不能携带命令或工作目录：执行内容只来自服务端流水线配置。
"""

from django.db.models import Avg, Count, Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.code.models import CodeBranch
from apps.common.exceptions import ApiError
from apps.common.mixins import TeamContextMixin
from apps.common.permissions import MANAGER_ROLES, IsTeamMember
from apps.delivery import remote
from apps.delivery.models import DeployServer, Deployment, Pipeline
from apps.delivery.presets import STAGE_PRESETS
from apps.delivery.providers import INSTALL_HINTS, OS_FAMILIES, PROVIDERS
from apps.delivery.runner import read_log, request_cancel, start_deployment
from apps.delivery.serializers import (
    DeployServerSerializer,
    DeploymentDetailSerializer,
    DeploymentListSerializer,
    PipelineSerializer,
)

LOG_PAGE_LIMIT = 800


def _stats_map(team_id):
    rows = (
        Deployment.objects.filter(team_id=team_id)
        .values("pipeline_id")
        .annotate(
            total=Count("id"),
            success=Count("id", filter=Q(status=Deployment.STATUS_SUCCESS)),
            failed=Count(
                "id",
                filter=Q(
                    status__in=[
                        Deployment.STATUS_FAILED,
                        Deployment.STATUS_TIMEOUT,
                        Deployment.STATUS_CANCELED,
                    ]
                ),
            ),
            avg_duration=Avg(
                "duration_ms", filter=Q(status=Deployment.STATUS_SUCCESS)
            ),
        )
    )
    return {
        row["pipeline_id"]: {
            "total": row["total"],
            "success": row["success"],
            "failed": row["failed"],
            "avg_duration_ms": int(row["avg_duration"] or 0),
        }
        for row in rows
    }


def _busy_pipeline_ids(team_id):
    return set(
        Deployment.objects.filter(
            team_id=team_id, status__in=Deployment.ACTIVE_STATUSES
        ).values_list("pipeline_id", flat=True)
    )


def _get_pipeline(team_id, pipeline_id):
    pipeline = (
        Pipeline.objects.filter(id=pipeline_id, team_id=team_id)
        .select_related("project", "server")
        .first()
    )
    if pipeline is None:
        raise ApiError(404, "PIPELINE_NOT_FOUND", "流水线不存在")
    return pipeline


def _get_deployment(team_id, deployment_id):
    deployment = (
        Deployment.objects.filter(id=deployment_id, team_id=team_id)
        .select_related("pipeline", "operator")
        .first()
    )
    if deployment is None:
        raise ApiError(404, "DEPLOYMENT_NOT_FOUND", "部署记录不存在")
    return deployment


def _project_from_payload(request, team):
    project_id = request.data.get("project")
    if project_id in (None, "", 0, "0"):
        return None
    from apps.stories.models import Project

    project = Project.objects.filter(id=project_id, team=team).first()
    if project is None:
        raise ApiError(400, "INVALID_PARAM", "项目不存在或不属于当前团队")
    return project


def _body_without_project(request):
    """取出请求体并剔除 project/server：归属要按团队反查，不能交给序列化器全局查。"""
    data = request.data
    payload = data.dict() if hasattr(data, "dict") else dict(data)
    payload.pop("project", None)
    payload.pop("server", None)
    return payload


def _get_server(team_id, server_id):
    server = DeployServer.objects.filter(id=server_id, team_id=team_id).first()
    if server is None:
        raise ApiError(404, "SERVER_NOT_FOUND", "服务器不存在")
    return server


def _server_from_payload(request, team):
    """返回 (是否显式传了 server, server 对象或 None)。"""
    if "server" not in request.data:
        return False, None
    server_id = request.data.get("server")
    if server_id in (None, "", 0, "0"):
        return True, None
    return True, _get_server(team.id, server_id)


def _server_summary(team_id):
    rows = DeployServer.objects.filter(team_id=team_id)
    return {
        "total": rows.count(),
        "online": rows.filter(status=DeployServer.STATUS_ONLINE).count(),
        "offline": rows.filter(status=DeployServer.STATUS_OFFLINE).count(),
        "unknown": rows.filter(status=DeployServer.STATUS_UNKNOWN).count(),
    }


def _refresh_server(server, probe_result):
    server.status = DeployServer.STATUS_ONLINE
    server.last_checked_at = timezone.now()
    server.last_error = ""
    server.facts = probe_result.get("facts") or server.facts
    detected = probe_result.get("family")
    if detected and server.os_family == DeployServer.OS_AUTO:
        server.os_family = (
            detected if detected in dict(DeployServer.OS_CHOICES) else DeployServer.OS_OTHER
        )
    server.save(
        update_fields=[
            "status",
            "last_checked_at",
            "last_error",
            "facts",
            "os_family",
        ]
    )


def _mark_server_error(server, exc):
    server.status = DeployServer.STATUS_OFFLINE
    server.last_checked_at = timezone.now()
    server.last_error = str(exc)[:255]
    server.save(update_fields=["status", "last_checked_at", "last_error"])


class DeliveryProviderCatalogView(TeamContextMixin, APIView):
    """云厂商与系统预设：只含公开的默认用户/地域/提示，不含任何凭据。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        self.get_team_context(request)
        return Response(
            {
                "providers": PROVIDERS,
                "os_families": OS_FAMILIES,
                "install_hints": INSTALL_HINTS,
            }
        )


class DeliveryBootstrapScriptView(TeamContextMixin, APIView):
    """下载全新服务器初始化脚本，供用户在 SSH 之前手工执行。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        self.get_team_context(request)
        path = remote.local_skill_root() / "scripts" / "bootstrap.sh"
        if not path.is_file():
            raise ApiError(
                404, "BOOTSTRAP_SCRIPT_MISSING", "平台侧找不到初始化脚本"
            )
        response = HttpResponse(
            path.read_bytes(),
            content_type="text/x-shellscript; charset=utf-8",
        )
        response["Content-Disposition"] = (
            'attachment; filename="collab-bootstrap.sh"'
        )
        return response


class DeliveryInstallScriptView(TeamContextMixin, APIView):
    """下载「一键首次部署」脚本（初始化 + 首次发布 + 建管理员）。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        self.get_team_context(request)
        path = remote.local_skill_root() / "scripts" / "install.sh"
        if not path.is_file():
            raise ApiError(
                404, "INSTALL_SCRIPT_MISSING", "平台侧找不到一键部署脚本"
            )
        response = HttpResponse(
            path.read_bytes(),
            content_type="text/x-shellscript; charset=utf-8",
        )
        response["Content-Disposition"] = (
            'attachment; filename="collab-install.sh"'
        )
        return response


class DeliverySkillPackageView(TeamContextMixin, APIView):
    """把整个 Skill 打包成 zip，解压到 ~/.codebuddy/skills/ 即可。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        self.get_team_context(request)
        import io
        import zipfile

        root = remote.local_skill_root()
        if not root.is_dir():
            raise ApiError(404, "SKILL_PACKAGE_MISSING", "平台侧找不到 Skill 目录")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(root.rglob("*")):
                if not path.is_file():
                    continue
                if "__pycache__" in path.parts or path.suffix == ".pyc":
                    continue
                info = zipfile.ZipInfo(
                    f"collab-deploy/{path.relative_to(root).as_posix()}",
                    date_time=(2026, 1, 1, 0, 0, 0),
                )
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (
                    (0o755 if path.suffix == ".sh" else 0o644) << 16
                )
                archive.writestr(info, path.read_bytes())
        response = HttpResponse(buffer.getvalue(), content_type="application/zip")
        response["Content-Disposition"] = (
            'attachment; filename="collab-deploy-skill.zip"'
        )
        return response


class DeployServerListCreateView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, _ = self.get_team_context(request)
        rows = DeployServer.objects.filter(team=team)
        provider = (request.query_params.get("provider") or "").strip()
        if provider:
            rows = rows.filter(provider=provider)
        status = (request.query_params.get("status") or "").strip()
        if status:
            rows = rows.filter(status=status)
        return Response(
            {
                "results": DeployServerSerializer(rows, many=True).data,
                "summary": _server_summary(team.id),
            }
        )

    def post(self, request, team_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        serializer = DeployServerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if DeployServer.objects.filter(
            team=team, name=serializer.validated_data.get("name")
        ).exists():
            raise ApiError(400, "SERVER_NAME_EXISTS", "同名服务器已存在")
        from django.db import IntegrityError

        try:
            server = serializer.save(team=team, created_by=request.user)
        except IntegrityError:
            raise ApiError(400, "SERVER_NAME_EXISTS", "同名服务器已存在")
        return Response(DeployServerSerializer(server).data, status=201)


class DeployServerDetailView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, server_id):
        team, _ = self.get_team_context(request)
        server = _get_server(team.id, server_id)
        data = DeployServerSerializer(server).data
        data["pipelines"] = list(
            Pipeline.objects.filter(server=server).values(
                "id", "name", "environment", "work_dir"
            )
        )
        return Response(data)

    def patch(self, request, team_id, server_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        server = _get_server(team.id, server_id)
        host_changed = (
            "host" in request.data
            and str(request.data.get("host") or "").strip() != server.host
        )
        if "ssh_port" in request.data:
            try:
                if int(request.data.get("ssh_port")) != server.ssh_port:
                    host_changed = True
            except (TypeError, ValueError):
                pass
        serializer = DeployServerSerializer(server, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        if (
            DeployServer.objects.filter(
                team=team, name=serializer.validated_data.get("name", server.name)
            )
            .exclude(pk=server.pk)
            .exists()
        ):
            raise ApiError(400, "SERVER_NAME_EXISTS", "同名服务器已存在")
        server = serializer.save()
        if host_changed:
            server.host_key_fingerprint = ""
            server.status = DeployServer.STATUS_UNKNOWN
            server.facts = {}
            server.save(
                update_fields=["host_key_fingerprint", "status", "facts"]
            )
        return Response(DeployServerSerializer(server).data)

    def delete(self, request, team_id, server_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        server = _get_server(team.id, server_id)
        if server.pipelines.exists():
            raise ApiError(
                409,
                "SERVER_IN_USE",
                "还有流水线绑定这台服务器，请先改绑或删除流水线",
            )
        server.delete()
        return Response(status=204)


class DeployServerTestView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, server_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        server = _get_server(team.id, server_id)
        try:
            result = remote.probe(server)
        except remote.RemoteError as exc:
            _mark_server_error(server, exc)
            raise ApiError(400, "SERVER_UNREACHABLE", str(exc))
        _refresh_server(server, result)
        return Response(
            {
                "ok": not any(
                    item.get("status") == "missing" for item in result["checks"]
                ),
                "fingerprint": result["fingerprint"],
                "family": result["family"],
                "facts": result["facts"],
                "checks": result["checks"],
            }
        )


class DeployServerBootstrapView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, server_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        server = _get_server(team.id, server_id)
        install = bool(request.data.get("install"))
        try:
            result = remote.bootstrap(server, install=install)
        except remote.RemoteError as exc:
            _mark_server_error(server, exc)
            raise ApiError(400, "SERVER_BOOTSTRAP_FAILED", str(exc))
        _refresh_server(server, result)
        return Response({"ok": result["ok"], **result})


class DeployServerUploadSkillView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, server_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        server = _get_server(team.id, server_id)
        try:
            result = remote.upload_skill(server)
        except remote.RemoteError as exc:
            _mark_server_error(server, exc)
            raise ApiError(400, "SKILL_UPLOAD_FAILED", str(exc))
        server.status = DeployServer.STATUS_ONLINE
        server.last_checked_at = timezone.now()
        server.last_error = ""
        server.skill_digest = remote.skill_digest()
        server.save(
            update_fields=["status", "last_checked_at", "last_error", "skill_digest"]
        )
        return Response({"ok": True, **result})


class DeployServerResetFingerprintView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, server_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        server = _get_server(team.id, server_id)
        server.host_key_fingerprint = ""
        server.status = DeployServer.STATUS_UNKNOWN
        server.save(update_fields=["host_key_fingerprint", "status"])
        return Response(DeployServerSerializer(server).data)


class PipelineListCreateView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, _ = self.get_team_context(request)
        rows = Pipeline.objects.filter(team=team).select_related("project", "server")
        project_id = request.query_params.get("project_id")
        if project_id:
            rows = rows.filter(project_id=project_id)
        rows = rows.order_by("environment", "-enabled", "name")
        context = {
            "stats_map": _stats_map(team.id),
            "busy_pipeline_ids": _busy_pipeline_ids(team.id),
        }
        data = PipelineSerializer(rows, many=True, context=context).data
        active = Deployment.objects.filter(
            team=team, status__in=Deployment.ACTIVE_STATUSES
        ).count()
        return Response(
            {
                "results": data,
                "summary": {
                    "total": len(data),
                    "enabled": sum(1 for row in data if row["enabled"]),
                    "running": active,
                    "failed_last": sum(
                        1 for row in data if row["last_status"] == Pipeline.STATUS_FAILED
                    ),
                },
                "stage_presets": STAGE_PRESETS,
            }
        )

    def post(self, request, team_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        project = _project_from_payload(request, team)
        _, server = _server_from_payload(request, team)
        serializer = PipelineSerializer(data=_body_without_project(request))
        serializer.is_valid(raise_exception=True)
        pipeline = serializer.save(
            team=team, created_by=request.user, project=project, server=server
        )
        return Response(PipelineSerializer(pipeline).data, status=201)


class PipelineDetailView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, pipeline_id):
        team, _ = self.get_team_context(request)
        pipeline = _get_pipeline(team.id, pipeline_id)
        context = {
            "stats_map": _stats_map(team.id),
            "busy_pipeline_ids": _busy_pipeline_ids(team.id),
        }
        recent = (
            Deployment.objects.filter(pipeline=pipeline)
            .select_related("pipeline", "operator")
            .order_by("-id")[:5]
        )
        return Response(
            {
                "pipeline": PipelineSerializer(pipeline, context=context).data,
                "recent": DeploymentListSerializer(recent, many=True).data,
            }
        )

    def patch(self, request, team_id, pipeline_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        pipeline = _get_pipeline(team.id, pipeline_id)
        project = (
            _project_from_payload(request, team)
            if "project" in request.data
            else pipeline.project
        )
        server_given, server = _server_from_payload(request, team)
        serializer = PipelineSerializer(
            pipeline, data=_body_without_project(request), partial=True
        )
        serializer.is_valid(raise_exception=True)
        pipeline = serializer.save(
            project=project, server=server if server_given else pipeline.server
        )
        return Response(PipelineSerializer(pipeline).data)

    def delete(self, request, team_id, pipeline_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        pipeline = _get_pipeline(team.id, pipeline_id)
        if Deployment.objects.filter(
            pipeline=pipeline, status__in=Deployment.ACTIVE_STATUSES
        ).exists():
            raise ApiError(409, "DEPLOY_BUSY", "流水线正在部署，不能删除")
        pipeline.delete()
        return Response(status=204)


class PipelineRunView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, pipeline_id):
        team, _ = self.get_team_context(request)
        pipeline = _get_pipeline(team.id, pipeline_id)
        if not pipeline.enabled:
            raise ApiError(400, "PIPELINE_DISABLED", "流水线已停用")
        branch = request.data.get("branch") or pipeline.default_branch
        note = str(request.data.get("note") or "").strip()[:255]
        deployment = start_deployment(
            pipeline, branch, request.user, note=note
        )
        return Response(
            DeploymentDetailSerializer(deployment).data,
            status=202,
        )


class PipelineBranchOptionsView(TeamContextMixin, APIView):
    """分支候选：默认分支 + 生产分支 + 白名单 + 已同步的分支实体。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, pipeline_id):
        team, _ = self.get_team_context(request)
        pipeline = _get_pipeline(team.id, pipeline_id)
        names = {}
        if pipeline.project_id:
            for row in CodeBranch.objects.filter(project_id=pipeline.project_id):
                names[row.name] = row.head_sha or ""
        for branch in [pipeline.default_branch, pipeline.production_branch, *pipeline.branch_whitelist()]:
            if branch:
                names.setdefault(branch, "")
        results = [
            {
                "name": name,
                "head_sha": head,
                "is_production": name == pipeline.production_branch,
                "is_default": name == pipeline.default_branch,
            }
            for name, head in sorted(names.items())
        ]
        return Response(
            {
                "results": results,
                "default_branch": pipeline.default_branch,
                "production_branch": pipeline.production_branch,
                "allowed": pipeline.branch_whitelist(),
                "allowed_glob": pipeline.allowed_branch_glob or [],
            }
        )


class DeploymentListView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, _ = self.get_team_context(request)
        rows = Deployment.objects.filter(team=team).select_related(
            "pipeline", "operator"
        )
        pipeline_id = request.query_params.get("pipeline_id")
        if pipeline_id:
            rows = rows.filter(pipeline_id=pipeline_id)
        status = (request.query_params.get("status") or "").strip()
        if status:
            wanted = [item for item in status.split(",") if item]
            if wanted:
                rows = rows.filter(status__in=wanted)
        branch = (request.query_params.get("branch") or "").strip()
        if branch:
            rows = rows.filter(branch__icontains=branch)
        operator = (request.query_params.get("operator") or "").strip()
        if operator:
            rows = rows.filter(operator_name__icontains=operator)
        days = (request.query_params.get("days") or "").strip()
        if days.isdigit() and int(days) > 0:
            from datetime import timedelta

            rows = rows.filter(
                created_at__gte=timezone.now() - timedelta(days=int(days))
            )

        summary = rows.aggregate(
            total=Count("id"),
            success=Count("id", filter=Q(status=Deployment.STATUS_SUCCESS)),
            failed=Count("id", filter=Q(status=Deployment.STATUS_FAILED)),
            running=Count(
                "id", filter=Q(status__in=Deployment.ACTIVE_STATUSES)
            ),
            avg_duration=Avg(
                "duration_ms", filter=Q(status=Deployment.STATUS_SUCCESS)
            ),
        )
        total = summary["total"] or 0
        success = summary["success"] or 0
        summary["success_rate"] = round(success * 100 / total) if total else None
        summary["avg_duration_ms"] = int(summary.pop("avg_duration") or 0)

        try:
            page = max(1, int(request.query_params.get("page") or 1))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = int(request.query_params.get("page_size") or 20)
        except (TypeError, ValueError):
            page_size = 20
        page_size = max(5, min(page_size, 100))
        start = (page - 1) * page_size
        chunk = rows.order_by("-id")[start : start + page_size]
        return Response(
            {
                "count": total,
                "page": page,
                "page_size": page_size,
                "results": DeploymentListSerializer(chunk, many=True).data,
                "summary": summary,
            }
        )


class DeploymentDetailView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, deployment_id):
        team, _ = self.get_team_context(request)
        deployment = _get_deployment(team.id, deployment_id)
        return Response(DeploymentDetailSerializer(deployment).data)


class DeploymentLogView(TeamContextMixin, APIView):
    """增量日志：前端按 next_offset 轮询，不重传已读内容。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, deployment_id):
        team, _ = self.get_team_context(request)
        deployment = _get_deployment(team.id, deployment_id)
        limit = LOG_PAGE_LIMIT
        if request.query_params.get("tail") in ("1", "true", "yes"):
            total_lines = read_log(deployment, 0, 0)[2]
            offset = max(0, total_lines - limit)
        else:
            try:
                offset = max(0, int(request.query_params.get("offset") or 0))
            except (TypeError, ValueError):
                offset = 0
        lines, next_offset, total = read_log(deployment, offset, limit)
        return Response(
            {
                "deployment": DeploymentDetailSerializer(deployment).data,
                "lines": lines,
                "offset": offset,
                "next_offset": next_offset,
                "total": total,
                "eof": next_offset >= total,
                "running": deployment.is_active,
            }
        )


class DeploymentCancelView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, deployment_id):
        team, membership = self.get_team_context(request)
        deployment = _get_deployment(team.id, deployment_id)
        if (
            deployment.operator_id != request.user.id
            and membership.role not in MANAGER_ROLES
        ):
            raise ApiError(403, "ROLE_NOT_ALLOWED", "只有发起人或团队管理员可以取消")
        request_cancel(deployment)
        return Response(DeploymentDetailSerializer(deployment).data, status=202)


class DeploymentRollbackView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, deployment_id):
        team, _ = self.get_team_context(request)
        deployment = _get_deployment(team.id, deployment_id)
        pipeline = deployment.pipeline
        if pipeline is None:
            raise ApiError(400, "PIPELINE_MISSING", "流水线已删除，无法回退")
        if not pipeline.enabled:
            raise ApiError(400, "PIPELINE_DISABLED", "流水线已停用")
        if deployment.is_active:
            raise ApiError(400, "DEPLOY_BUSY", "该部署还在执行，不能回退")
        if deployment.branch == pipeline.production_branch:
            raise ApiError(400, "ALREADY_STABLE", "这条记录发布的就是生产分支")
        rollback = start_deployment(
            pipeline,
            pipeline.production_branch,
            request.user,
            trigger=Deployment.TRIGGER_ROLLBACK,
            rollback_of=deployment,
            note=f"手动回退自 #{deployment.id}",
        )
        return Response(DeploymentDetailSerializer(rollback).data, status=202)
