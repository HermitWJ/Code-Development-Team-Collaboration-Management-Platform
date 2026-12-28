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
from apps.delivery import deploy_script, remote
from apps.delivery.models import (
    DeployServer,
    Deployment,
    Pipeline,
    normalize_work_dir,
    work_dir_variants,
)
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


def _stats_map(team_id, project_id=None):
    queryset = Deployment.objects.filter(team_id=team_id)
    if project_id is not None:
        queryset = queryset.filter(project_id=project_id)
    rows = (
        queryset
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


def _busy_pipeline_ids(team_id, project_id=None):
    queryset = Deployment.objects.filter(
        team_id=team_id, status__in=Deployment.ACTIVE_STATUSES
    )
    if project_id is not None:
        queryset = queryset.filter(project_id=project_id)
    return set(queryset.values_list("pipeline_id", flat=True))


def _request_project_id(request):
    raw = request.query_params.get("project_id")
    if raw in (None, ""):
        raw = request.data.get("project_id") if hasattr(request.data, "get") else None
    try:
        return int(raw) if raw not in (None, "") else None
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "project_id 必须是整数")


def _get_pipeline(team_id, pipeline_id, project_id=None):
    queryset = Pipeline.objects.filter(id=pipeline_id, team_id=team_id)
    if project_id is not None:
        queryset = queryset.filter(project_id=project_id)
    pipeline = (
        queryset.select_related("project", "server")
        .first()
    )
    if pipeline is None:
        raise ApiError(404, "PIPELINE_NOT_FOUND", "流水线不存在")
    return pipeline


def _get_deployment(team_id, deployment_id, project_id=None):
    queryset = Deployment.objects.filter(id=deployment_id, team_id=team_id)
    if project_id is not None:
        queryset = queryset.filter(
            Q(project_id=project_id) | Q(project__isnull=True, pipeline__project_id=project_id)
        )
    deployment = (
        queryset.select_related("pipeline", "operator")
        .first()
    )
    if deployment is None:
        raise ApiError(404, "DEPLOYMENT_NOT_FOUND", "部署记录不存在")
    return deployment


def _project_from_payload(request, team, current=None):
    key = "project" if "project" in request.data else "project_id"
    project_id = request.data.get(key)
    if project_id in (None, "", 0, "0"):
        if current is not None and key not in request.data:
            return current
        raise ApiError(400, "PROJECT_REQUIRED", "流水线必须绑定项目，请先选择所属项目")
    from apps.stories.models import Project

    project = Project.objects.filter(id=project_id, team=team).first()
    if project is None:
        raise ApiError(400, "INVALID_PARAM", "项目不存在或不属于当前团队")
    if current is not None and current.id != project.id:
        raise ApiError(
            400,
            "PROJECT_IMMUTABLE",
            "流水线所属项目不可变更，请在目标项目下新建流水线",
        )
    return project


def _body_without_project(request):
    """取出请求体并剔除归属与上下文控制字段，不能交给序列化器全局查。"""
    data = request.data
    payload = data.dict() if hasattr(data, "dict") else dict(data)
    for key in ("project", "project_id", "server", "apply_capabilities", "server_updates"):
        payload.pop(key, None)
    return payload


def _check_work_dir_isolation(team, project, server, work_dir, exclude_id=None):
    """不同项目不得共用同一个检出工作目录，否则 git reset / 构建会互相踩踏。"""
    from django.db.models import Q as _Q

    norm = normalize_work_dir(work_dir)
    queryset = (
        Pipeline.objects.filter(
            team=team, server=server, work_dir__in=work_dir_variants(norm)
        )
        .exclude(pk=exclude_id)
        .filter(~_Q(project=project))
        .only("id", "name", "work_dir")
    )
    conflict = next(
        (row for row in queryset if normalize_work_dir(row.work_dir) == norm),
        None,
    )
    if conflict is not None:
        raise ApiError(
            409,
            "WORK_DIR_CONFLICT",
            f"工作目录 {norm} 已被其它项目流水线「{conflict.name}」使用，请为不同项目使用独立目录",
        )


def _apply_binding_to_stages(stages, server, auto_rollback, auto_rollback_yielded=False):
    binding = ((server.facts or {}).get("deploy_binding") or {}) if server else {}
    caps = binding.get("capabilities") or {}
    rows, rb, _ = deploy_script.apply_capabilities(stages, caps)
    if caps.get("manages_rollback"):
        next_rb = False
        next_yielded = bool(auto_rollback_yielded or auto_rollback)
    elif auto_rollback_yielded:
        next_rb = True
        next_yielded = False
    else:
        next_rb = rb if rb is not None else auto_rollback
        next_yielded = False
    return rows, next_rb, next_yielded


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
    old_facts = server.facts or {}
    new_facts = dict(probe_result.get("facts") or old_facts)
    if old_facts.get("deploy_binding"):
        new_facts["deploy_binding"] = old_facts["deploy_binding"]
    server.facts = new_facts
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
                "id", "name", "environment", "work_dir", "project_id", "deploy_target"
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


class DeployServerDeployPreflightView(TeamContextMixin, APIView):
    """下发部署脚本前的只读探测：回显拓扑、候选目标、已有脚本与冲突。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, server_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        server = _get_server(team.id, server_id)
        try:
            return Response(deploy_script.preflight(server, request.data))
        except remote.RemoteError as exc:
            _mark_server_error(server, exc)
            raise ApiError(400, "DEPLOY_PREFLIGHT_FAILED", str(exc))


class DeployServerUploadSkillView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, server_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        server = _get_server(team.id, server_id)
        try:
            result = remote.upload_skill(server, options=request.data)
        except deploy_script.DeployScriptConflict as exc:
            raise ApiError(409, "DEPLOY_SCRIPT_CONFLICT", str(exc))
        except remote.RemoteError as exc:
            if not request.data.get("action") == "rollback":
                server.last_error = str(exc)[:255]
                server.save(update_fields=["last_error"])
            raise ApiError(400, "SKILL_UPLOAD_FAILED", str(exc))

        if request.data.get("apply_suggestions"):
            allowed_keys = {
                "work_root",
                "web_root",
                "repo_branch",
                "repo_url",
                "service_name",
                "python_bin",
            }
            updates = {
                key: value
                for key, value in dict(request.data.get("server_updates") or {}).items()
                if key in allowed_keys and value not in (None, "")
            }
            if updates:
                ser = DeployServerSerializer(server, data=updates, partial=True)
                ser.is_valid(raise_exception=True)
                server = ser.save()

        server.status = DeployServer.STATUS_ONLINE
        server.last_checked_at = timezone.now()
        server.last_error = ""
        server.save(update_fields=["status", "last_checked_at", "last_error"])
        if request.data.get("apply_suggestions") or request.data.get("action") == "rollback":
            try:
                _refresh_server(server, remote.probe(server))
            except remote.RemoteError:
                pass
        data = DeployServerSerializer(server).data
        return Response({**result, "ok": result.get("ok", True), "server": data})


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
        raw_project_id = request.query_params.get("project_id")
        all_projects = request.query_params.get("all_projects") in ("1", "true", "yes")
        project = None
        rows = Pipeline.objects.filter(team=team).select_related("project", "server")
        project_pk = None
        if raw_project_id not in (None, ""):
            if str(raw_project_id) in ("0", "-1"):
                rows = rows.none()
            else:
                project = self.get_project(team, raw_project_id)
                project_pk = project.id
                rows = rows.filter(project_id=project.id)
        elif not all_projects:
            # 默认不跨项目返回全量列表；显式 all_projects=1 才汇总团队全部流水线
            rows = rows.none()

        rows = rows.order_by("environment", "-enabled", "name")
        context = {
            "stats_map": _stats_map(team.id, project_pk),
            "busy_pipeline_ids": _busy_pipeline_ids(team.id, project_pk),
        }
        data = PipelineSerializer(rows, many=True, context=context).data
        active_q = Deployment.objects.filter(
            team=team, status__in=Deployment.ACTIVE_STATUSES
        )
        if project_pk is not None:
            active_q = active_q.filter(project_id=project_pk)
        elif not all_projects:
            active_q = active_q.none()
        return Response(
            {
                "results": data,
                "summary": {
                    "total": len(data),
                    "enabled": sum(1 for row in data if row["enabled"]),
                    "running": active_q.count(),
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
        payload = _body_without_project(request)
        serializer = PipelineSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        work_dir = serializer.validated_data.get("work_dir") or payload.get("work_dir")
        _check_work_dir_isolation(team, project, server, work_dir)

        stages = serializer.validated_data.get("stages", [])
        auto_rollback = serializer.validated_data.get("auto_rollback", True)
        engine_script = serializer.validated_data.get("engine_script", "")
        binding = ((server.facts or {}).get("deploy_binding") or {}) if server else {}
        if not engine_script and binding.get("script"):
            engine_script = binding["script"]
        stages, auto_rollback, auto_rollback_yielded = _apply_binding_to_stages(
            stages, server, auto_rollback
        )

        save_kwargs = {}
        if "stages" in serializer.validated_data or stages:
            save_kwargs["stages"] = stages
        save_kwargs["auto_rollback"] = auto_rollback
        save_kwargs["auto_rollback_yielded"] = auto_rollback_yielded
        save_kwargs["engine_script"] = engine_script
        pipeline = serializer.save(
            team=team,
            created_by=request.user,
            project=project,
            server=server,
            **save_kwargs,
        )
        return Response(PipelineSerializer(pipeline).data, status=201)


class PipelineDetailView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, pipeline_id):
        team, _ = self.get_team_context(request)
        pipeline = _get_pipeline(
            team.id, pipeline_id, project_id=_request_project_id(request)
        )
        context = {
            "stats_map": _stats_map(team.id, pipeline.project_id),
            "busy_pipeline_ids": _busy_pipeline_ids(team.id, pipeline.project_id),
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
        pipeline = _get_pipeline(
            team.id, pipeline_id, project_id=_request_project_id(request)
        )
        project = (
            _project_from_payload(request, team, current=pipeline.project)
            if ("project" in request.data or "project_id" in request.data)
            else pipeline.project
        )
        server_given, server_payload = _server_from_payload(request, team)
        server = server_payload if server_given else pipeline.server
        serializer = PipelineSerializer(
            pipeline, data=_body_without_project(request), partial=True
        )
        serializer.is_valid(raise_exception=True)
        work_dir = serializer.validated_data.get("work_dir") or pipeline.work_dir
        _check_work_dir_isolation(team, project, server, work_dir, exclude_id=pipeline.id)

        binding = ((server.facts or {}).get("deploy_binding") or {}) if server else {}
        engine_script = serializer.validated_data.get("engine_script", pipeline.engine_script)
        if not engine_script and binding.get("script"):
            engine_script = binding["script"]
        auto_rollback = serializer.validated_data.get("auto_rollback", pipeline.auto_rollback)
        auto_rollback_yielded = pipeline.auto_rollback_yielded
        if serializer.validated_data.get("auto_rollback") is True:
            # 用户显式打开自动回滚，视为手动确认而非引擎让位
            auto_rollback_yielded = False
        stages = serializer.validated_data.get("stages", pipeline.stages or [])
        has_yielded = auto_rollback_yielded or any(
            isinstance(row, dict) and row.get("yielded_by_capability") for row in stages
        )
        apply_caps = (
            bool(request.data.get("apply_capabilities"))
            or "server" in request.data
            or (has_yielded and "stages" in serializer.validated_data)
        )
        if apply_caps:
            stages, auto_rollback, auto_rollback_yielded = _apply_binding_to_stages(
                stages, server, auto_rollback, auto_rollback_yielded
            )

        save_kwargs = {
            "project": project,
            "server": server,
            "engine_script": engine_script,
            "auto_rollback": auto_rollback,
            "auto_rollback_yielded": auto_rollback_yielded,
        }
        if apply_caps or "stages" in serializer.validated_data:
            save_kwargs["stages"] = stages
        pipeline = serializer.save(**save_kwargs)
        return Response(PipelineSerializer(pipeline).data)

    def delete(self, request, team_id, pipeline_id):
        team, _ = self.get_team_context(request, MANAGER_ROLES)
        pipeline = _get_pipeline(
            team.id, pipeline_id, project_id=_request_project_id(request)
        )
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
        pipeline = _get_pipeline(
            team.id, pipeline_id, project_id=_request_project_id(request)
        )
        if not pipeline.project_id:
            raise ApiError(400, "PROJECT_REQUIRED", "流水线未绑定项目，不能发布")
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
        pipeline = _get_pipeline(
            team.id, pipeline_id, project_id=_request_project_id(request)
        )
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
            "pipeline", "operator", "project"
        )
        raw_project_id = request.query_params.get("project_id")
        pipeline_id = request.query_params.get("pipeline_id")
        all_projects = request.query_params.get("all_projects") in ("1", "true", "yes")
        if raw_project_id not in (None, ""):
            if str(raw_project_id) in ("0", "-1"):
                rows = rows.none()
            else:
                project = self.get_project(team, raw_project_id)
                rows = rows.filter(
                    Q(project_id=project.id)
                    | Q(project__isnull=True, pipeline__project_id=project.id)
                )
        elif pipeline_id:
            linked = Pipeline.objects.filter(id=pipeline_id, team=team).first()
            if linked is not None and linked.project_id:
                rows = rows.filter(
                    Q(project_id=linked.project_id)
                    | Q(project__isnull=True, pipeline__project_id=linked.project_id)
                )
        elif not all_projects:
            rows = rows.none()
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
        deployment = _get_deployment(
            team.id, deployment_id, project_id=_request_project_id(request)
        )
        return Response(DeploymentDetailSerializer(deployment).data)


class DeploymentLogView(TeamContextMixin, APIView):
    """增量日志：前端按 next_offset 轮询，不重传已读内容。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, deployment_id):
        team, _ = self.get_team_context(request)
        deployment = _get_deployment(
            team.id, deployment_id, project_id=_request_project_id(request)
        )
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
        deployment = _get_deployment(
            team.id, deployment_id, project_id=_request_project_id(request)
        )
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
        deployment = _get_deployment(
            team.id, deployment_id, project_id=_request_project_id(request)
        )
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
