"""流水线部署 MCP 工具。

执行器、串行锁、日志与回退全部复用 delivery 现有实现；
MCP 只负责参数校验、生产确认与把结果转成紧凑 JSON。
"""

import time

from apps.code.models import CodeBranch
from apps.common.exceptions import ApiError
from apps.common.permissions import MANAGER_ROLES, REVIEWER_ROLES
from apps.delivery import runner
from apps.delivery.models import Deployment, Pipeline

POLL_SECONDS = 2
LOG_PAGE = 200


def _get_pipeline(ctx, pipeline_id):
    try:
        pipeline_id = int(pipeline_id)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "pipeline_id 不合法")
    row = (
        Pipeline.objects.select_related("project", "server")
        .filter(id=pipeline_id, team_id=ctx.team.id)
        .first()
    )
    if row is None:
        raise ApiError(404, "PIPELINE_NOT_FOUND", "流水线不存在")
    return row


def _get_deployment(ctx, deployment_id):
    try:
        deployment_id = int(deployment_id)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "deployment_id 不合法")
    row = (
        Deployment.objects.select_related("pipeline", "pipeline__project", "operator")
        .filter(id=deployment_id, team_id=ctx.team.id)
        .first()
    )
    if row is None:
        raise ApiError(404, "DEPLOYMENT_NOT_FOUND", "部署记录不存在")
    return row


def _pipeline_payload(row):
    return {
        "id": row.id,
        "name": row.name,
        "environment": row.environment,
        "environment_label": row.get_environment_display(),
        "description": row.description,
        "project": (
            {"id": row.project_id, "name": row.project.name}
            if row.project_id
            else None
        ),
        "server": (
            {"id": row.server_id, "name": row.server.name}
            if row.server_id
            else None
        ),
        "default_branch": row.default_branch,
        "production_branch": row.production_branch,
        "allowed_branches": row.allowed_branches or [],
        "allowed_branch_glob": row.allowed_branch_glob or [],
        "stage_count": len(row.stages or []),
        "health_check_url": row.health_check_url,
        "last_status": row.last_status,
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else "",
        "last_operator": row.last_operator,
        "enabled": row.enabled,
    }


def _deployment_payload(row):
    return {
        "id": row.id,
        "pipeline_id": row.pipeline_id,
        "pipeline_name": row.pipeline_name,
        "environment": row.environment,
        "project_name": row.project_name,
        "server_name": row.server_name,
        "executor": row.executor,
        "branch": row.branch,
        "commit_before": row.commit_before,
        "commit_after": row.commit_after,
        "commit_subject": row.commit_subject,
        "status": row.status,
        "status_label": row.get_status_display(),
        "trigger": row.trigger,
        "operator": row.operator_name,
        "stage_states": row.stage_states or [],
        "exit_code": row.exit_code,
        "error_message": row.error_message,
        "note": row.note,
        "log_lines": row.log_lines,
        "rollback_of": row.rollback_of_id,
        "created_at": row.created_at.isoformat(),
        "started_at": row.started_at.isoformat() if row.started_at else "",
        "finished_at": row.finished_at.isoformat() if row.finished_at else "",
        "duration_ms": row.duration_ms,
    }


def _is_production(pipeline, branch):
    return (
        pipeline.environment == Pipeline.ENV_PRODUCTION
        or branch == pipeline.production_branch
    )


def _branch_head(pipeline, branch):
    if pipeline.project_id is None:
        return ""
    row = CodeBranch.objects.filter(
        project_id=pipeline.project_id, name=branch
    ).first()
    return row.head_sha if row else ""


def _preflight(ctx, pipeline, branch):
    blockers = []
    if not pipeline.enabled:
        blockers.append({"code": "PIPELINE_DISABLED", "message": "流水线已停用"})
    if not runner.is_valid_branch(branch):
        blockers.append(
            {"code": "INVALID_BRANCH", "message": "分支名包含非法字符"}
        )
    elif not pipeline.allows_branch(branch):
        blockers.append(
            {
                "code": "BRANCH_NOT_ALLOWED",
                "message": f"分支 {branch} 不在白名单内",
                "allowed": pipeline.branch_whitelist(),
            }
        )
    if not pipeline.stages:
        blockers.append({"code": "NO_STAGES", "message": "流水线没有配置阶段"})
    if pipeline.server_id and not pipeline.server.has_credential:
        blockers.append(
            {
                "code": "SERVER_NO_CREDENTIAL",
                "message": "目标服务器还没有配置私钥或密码",
            }
        )
    busy = Deployment.objects.filter(
        team_id=ctx.team.id, status__in=Deployment.ACTIVE_STATUSES
    ).first()
    if busy is not None:
        blockers.append(
            {
                "code": "DEPLOY_BUSY",
                "message": "已有部署任务在执行",
                "deployment_id": busy.id,
            }
        )

    production = _is_production(pipeline, branch)
    head_warning = ""
    if pipeline.project_id:
        # 预检要按「远端当前 head」算 expected_commit，不能读平台里可能过期的缓存；
        # 同步失败仍降级为已记录值，避免仓库暂时不可达时完全无法部署
        try:
            from apps.code.sync_service import sync_branch

            sync_branch(pipeline.project, branch, source="preflight")
        except Exception as exc:  # noqa: BLE001 - 降级为平台已记录值
            head_warning = f"分支最新提交刷新失败，使用平台已记录的值：{exc}"
    expected_commit = _branch_head(pipeline, branch)
    if production:
        if "deploy:prod" not in (ctx.token.scopes or []):
            blockers.append(
                {
                    "code": "PROD_SCOPE_REQUIRED",
                    "message": "生产部署需要 deploy:prod 令牌",
                }
            )
        if ctx.role not in REVIEWER_ROLES:
            blockers.append(
                {
                    "code": "PROD_ROLE_REQUIRED",
                    "message": "生产部署只允许管理员/验收负责人",
                }
            )
        if not expected_commit:
            blockers.append(
                {
                    "code": "COMMIT_UNKNOWN",
                    "message": "还不知道分支最新提交，请先同步代码工程",
                }
            )
        if head_warning:
            # 生产不能拿缓存 head 赌一把：刷新失败就阻断，避免发出未评审的提交
            blockers.append(
                {
                    "code": "HEAD_REFRESH_FAILED",
                    "message": "分支最新提交刷新失败，生产部署已阻断",
                    "detail": head_warning[:300],
                }
            )
    data = {
        "ok": not blockers,
        "production": production,
        "expected_commit": expected_commit,
        "blockers": blockers,
    }
    if head_warning:
        data["head_warning"] = head_warning
    return data, production, expected_commit


def list_pipelines(ctx, args):
    rows = Pipeline.objects.filter(team_id=ctx.team.id).select_related(
        "project", "server"
    )
    environment = str(args.get("environment") or "").strip()
    if environment:
        rows = rows.filter(environment=environment)
    if args.get("enabled_only") in (True, "true", "1"):
        rows = rows.filter(enabled=True)
    rows = rows.order_by("environment", "name")[:100]
    return {"results": [_pipeline_payload(row) for row in rows]}


def get_pipeline(ctx, args):
    pipeline = _get_pipeline(ctx, args.get("pipeline_id"))
    recent = pipeline.deployments.select_related("operator").order_by("-id")[:5]
    return {
        "pipeline": _pipeline_payload(pipeline),
        "stages": pipeline.stages or [],
        "recent_deployments": [_deployment_payload(row) for row in recent],
    }


def get_deploy_options(ctx, args):
    pipeline = _get_pipeline(ctx, args.get("pipeline_id"))
    names = {}
    if pipeline.project_id:
        for row in CodeBranch.objects.filter(project_id=pipeline.project_id):
            names[row.name] = row.head_sha or ""
    for branch in [
        pipeline.default_branch,
        pipeline.production_branch,
        *pipeline.branch_whitelist(),
    ]:
        if branch:
            names.setdefault(branch, "")
    return {
        "pipeline_id": pipeline.id,
        "default_branch": pipeline.default_branch,
        "production_branch": pipeline.production_branch,
        "allowed": pipeline.branch_whitelist(),
        "allowed_glob": pipeline.allowed_branch_glob or [],
        "results": [
            {
                "name": name,
                "head_sha": head,
                "is_production": name == pipeline.production_branch,
                "is_default": name == pipeline.default_branch,
            }
            for name, head in sorted(names.items())
        ],
    }


def preflight_deploy(ctx, args):
    pipeline = _get_pipeline(ctx, args.get("pipeline_id"))
    branch = str(args.get("branch") or pipeline.default_branch).strip()
    data, _, _ = _preflight(ctx, pipeline, branch)
    return {
        "pipeline": _pipeline_payload(pipeline),
        "branch": branch,
        **data,
        "confirm_hint": (
            f"DEPLOY {pipeline.id} {branch} {data['expected_commit'][:8]}"
            if data["expected_commit"]
            else ""
        ),
    }


def _start(ctx, pipeline, branch, args, production, expected_commit):
    if production:
        ctx.require_scope("deploy:prod")
        ctx.require_role(REVIEWER_ROLES)
        if not expected_commit:
            raise ApiError(
                409,
                "COMMIT_UNKNOWN",
                "生产部署前需要先同步分支最新提交",
            )
        actual_commit = str(args.get("expected_commit") or "").strip()
        if actual_commit[:8] != expected_commit[:8]:
            raise ApiError(
                409,
                "BRANCH_MOVED",
                "分支已变化，请重新预检",
                {"expected_commit": expected_commit},
            )
        expected = f"DEPLOY {pipeline.id} {branch} {expected_commit[:8]}"
        actual = str(args.get("confirm") or "").strip()
        if actual != expected:
            raise ApiError(
                400,
                "CONFIRM_MISMATCH",
                "生产部署需要 confirm 精确回显目标",
                {"expected": expected},
            )
    note = str(args.get("note") or f"MCP {ctx.token.prefix}")[:255]
    return runner.start_deployment(pipeline, branch, ctx.user, note=note)


def run_pipeline(ctx, args):
    key = str(args.get("idempotency_key") or "").strip()
    if not key:
        raise ApiError(
            400,
            "IDEMPOTENCY_KEY_REQUIRED",
            "run_pipeline 必须带 idempotency_key",
        )
    pipeline = _get_pipeline(ctx, args.get("pipeline_id"))
    branch = str(args.get("branch") or pipeline.default_branch).strip()
    payload = {
        "pipeline_id": pipeline.id,
        "branch": branch,
        "expected_commit": str(args.get("expected_commit") or ""),
        "confirm": str(args.get("confirm") or ""),
        "note": str(args.get("note") or ""),
    }

    def _run():
        data, production, expected_commit = _preflight(ctx, pipeline, branch)
        if not data["ok"]:
            raise ApiError(
                409,
                "PREFLIGHT_FAILED",
                "部署预检未通过",
                {"blockers": data["blockers"]},
            )
        deployment = _start(
            ctx, pipeline, branch, args, production, expected_commit
        )
        return {"deployment": _deployment_payload(deployment)}

    return ctx.idempotent("run_pipeline", key, payload, _run)


def deploy_story(ctx, args):
    key = str(args.get("idempotency_key") or "").strip()
    if not key:
        raise ApiError(
            400,
            "IDEMPOTENCY_KEY_REQUIRED",
            "deploy_story 必须带 idempotency_key",
        )
    story_id = args.get("story_id")
    try:
        story_id = int(story_id)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "story_id 不合法")
    from apps.stories.models import Story

    story = (
        Story.objects.select_related("project")
        .filter(id=story_id, team_id=ctx.team.id, is_deleted=False)
        .first()
    )
    if story is None:
        raise ApiError(404, "STORY_NOT_FOUND", "需求单不存在")
    if story.project_id is None:
        raise ApiError(400, "PROJECT_NOT_SET", "需求单还没有绑定项目")
    environment = str(args.get("environment") or "staging").strip()
    rows = list(
        Pipeline.objects.filter(
            team_id=ctx.team.id,
            project_id=story.project_id,
            environment=environment,
            enabled=True,
        )
    )
    if not rows:
        raise ApiError(404, "PIPELINE_NOT_FOUND", "该项目没有对应环境的流水线")
    if len(rows) > 1 and args.get("pipeline_id") in (None, ""):
        raise ApiError(
            400,
            "PIPELINE_AMBIGUOUS",
            "该项目有多条流水线，请指定 pipeline_id",
            {"pipelines": [{"id": row.id, "name": row.name} for row in rows]},
        )
    pipeline = (
        _get_pipeline(ctx, args.get("pipeline_id"))
        if args.get("pipeline_id") not in (None, "")
        else rows[0]
    )
    if pipeline.project_id != story.project_id:
        raise ApiError(
            400,
            "PIPELINE_PROJECT_MISMATCH",
            "指定的流水线不属于该需求单的项目",
        )
    branch = str(args.get("branch") or story.branch_name or pipeline.default_branch)
    payload = {
        "story_id": story.id,
        "pipeline_id": pipeline.id,
        "branch": branch,
        "expected_commit": str(args.get("expected_commit") or ""),
        "confirm": str(args.get("confirm") or ""),
        "environment": environment,
    }

    def _run():
        data, production, expected_commit = _preflight(ctx, pipeline, branch)
        if not data["ok"]:
            raise ApiError(
                409,
                "PREFLIGHT_FAILED",
                "部署预检未通过",
                {"blockers": data["blockers"]},
            )
        deployment = _start(
            ctx, pipeline, branch, args, production, expected_commit
        )
        return {
            "story_no": story.story_no,
            "deployment": _deployment_payload(deployment),
        }

    return ctx.idempotent("deploy_story", key, payload, _run)


def get_deployment(ctx, args):
    deployment = _get_deployment(ctx, args.get("deployment_id"))
    return {"deployment": _deployment_payload(deployment)}


def tail_deployment_log(ctx, args):
    deployment = _get_deployment(ctx, args.get("deployment_id"))
    try:
        offset = max(0, int(args.get("offset") or 0))
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "offset 不合法")
    if args.get("tail") in (True, "true", "1"):
        offset = max(0, runner.read_log(deployment, 0, 0)[2] - LOG_PAGE)
    lines, next_offset, total = runner.read_log(deployment, offset, LOG_PAGE)
    return {
        "deployment_id": deployment.id,
        "status": deployment.status,
        "lines": lines,
        "offset": offset,
        "next_offset": next_offset,
        "total": total,
        "eof": next_offset >= total,
        "running": deployment.is_active,
    }


def wait_deployment(ctx, args):
    deployment = _get_deployment(ctx, args.get("deployment_id"))
    try:
        timeout = int(args.get("timeout_s") or 20)
    except (TypeError, ValueError):
        timeout = 20
    timeout = max(1, min(timeout, 25))
    deadline = time.monotonic() + timeout
    last_stage = deployment.stage_states
    last_status = deployment.status
    while True:
        deployment.refresh_from_db(
            fields=["status", "stage_states", "exit_code", "error_message"]
        )
        if deployment.status != last_status or deployment.stage_states != last_stage:
            return {
                "status": deployment.status,
                "changed": True,
                "deployment": _deployment_payload(deployment),
            }
        if deployment.status not in Deployment.ACTIVE_STATUSES:
            return {
                "status": deployment.status,
                "changed": False,
                "deployment": _deployment_payload(deployment),
            }
        if time.monotonic() >= deadline:
            return {
                "status": deployment.status,
                "changed": False,
                "pending": True,
                "deployment": _deployment_payload(deployment),
            }
        time.sleep(POLL_SECONDS)


def cancel_deployment(ctx, args):
    ctx.require_scope("deploy:run")
    deployment = _get_deployment(ctx, args.get("deployment_id"))
    if (
        deployment.operator_id != ctx.user.id
        and ctx.role not in MANAGER_ROLES
    ):
        raise ApiError(
            403,
            "ROLE_NOT_ALLOWED",
            "只有发起人或团队管理员可以取消",
        )
    if not deployment.is_active:
        raise ApiError(400, "DEPLOY_NOT_ACTIVE", "该部署已结束，不能取消")
    runner.request_cancel(deployment)
    return {
        "deployment_id": deployment.id,
        "status": deployment.status,
        "cancel_requested": True,
    }


def rollback_deployment(ctx, args):
    ctx.require_scope("deploy:run")
    deployment = _get_deployment(ctx, args.get("deployment_id"))
    pipeline = deployment.pipeline
    if pipeline is None:
        raise ApiError(400, "PIPELINE_MISSING", "流水线已删除，无法回退")
    if not pipeline.enabled:
        raise ApiError(400, "PIPELINE_DISABLED", "流水线已停用")
    if deployment.is_active:
        raise ApiError(400, "DEPLOY_BUSY", "该部署还在执行，不能回退")
    if deployment.branch == pipeline.production_branch:
        raise ApiError(400, "ALREADY_STABLE", "这条记录发布的就是生产分支")
    # 回退目标就是生产分支，统一按生产动作校验
    ctx.require_scope("deploy:prod")
    ctx.require_role(REVIEWER_ROLES)
    expected = f"ROLLBACK {deployment.id}"
    if str(args.get("confirm") or "").strip() != expected:
        raise ApiError(
            400,
            "CONFIRM_MISMATCH",
            "生产回退需要 confirm 精确回显目标",
            {"expected": expected},
        )
    rollback = runner.start_deployment(
        pipeline,
        pipeline.production_branch,
        ctx.user,
        trigger=Deployment.TRIGGER_ROLLBACK,
        rollback_of=deployment,
        note=f"MCP 回退自 #{deployment.id}",
    )
    return {
        "rollback_of": deployment.id,
        "deployment": _deployment_payload(rollback),
    }


# ---------------------------------------------------------------------------
# 元数据
# ---------------------------------------------------------------------------

_PID = {"type": "integer", "description": "流水线 ID"}
_DID = {"type": "integer", "description": "部署记录 ID"}

TOOLS = [
    {
        "name": "list_pipelines",
        "title": "列出流水线",
        "description": "列出团队流水线与最近运行状态，可按环境筛选。",
        "scope": "deploy:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "environment": {
                    "type": "string",
                    "description": "production/staging/test",
                },
                "enabled_only": {"type": "boolean"},
            },
        },
        "handler": list_pipelines,
    },
    {
        "name": "get_pipeline",
        "title": "读取流水线",
        "description": "读取阶段、分支白名单、服务器与最近部署。",
        "scope": "deploy:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"pipeline_id": _PID},
            "required": ["pipeline_id"],
        },
        "handler": get_pipeline,
    },
    {
        "name": "get_deploy_options",
        "title": "读取分支候选",
        "description": "返回默认分支、生产分支、白名单与已同步分支的 head。",
        "scope": "deploy:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"pipeline_id": _PID},
            "required": ["pipeline_id"],
        },
        "handler": get_deploy_options,
    },
    {
        "name": "preflight_deploy",
        "title": "部署预检",
        "description": (
            "检查白名单、串行锁、凭据、阶段与生产权限，返回 blockers、"
            "expected_commit 与 confirm 提示。"
        ),
        "scope": "deploy:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "pipeline_id": _PID,
                "branch": {"type": "string"},
            },
            "required": ["pipeline_id"],
        },
        "handler": preflight_deploy,
    },
    {
        "name": "run_pipeline",
        "title": "运行流水线",
        "description": (
            "启动部署。生产环境需要 deploy:prod + 管理员/验收负责人，"
            "并带 expected_commit 与 confirm=\"DEPLOY <pipeline> <branch> <commit8>\"。"
        ),
        "scope": "deploy:run",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "pipeline_id": _PID,
                "branch": {"type": "string"},
                "expected_commit": {"type": "string"},
                "confirm": {"type": "string"},
                "note": {"type": "string"},
                "idempotency_key": {"type": "string"},
            },
            "required": ["pipeline_id", "idempotency_key"],
        },
        "handler": run_pipeline,
    },
    {
        "name": "deploy_story",
        "title": "按需求单部署",
        "description": (
            "用需求单绑定分支，匹配项目下指定环境的流水线并启动部署。"
            "生产规则与 run_pipeline 相同。"
        ),
        "scope": "deploy:run",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "story_id": {"type": "integer"},
                "environment": {
                    "type": "string",
                    "description": "默认 staging",
                },
                "pipeline_id": {"type": "integer"},
                "branch": {"type": "string"},
                "expected_commit": {"type": "string"},
                "confirm": {"type": "string"},
                "idempotency_key": {"type": "string"},
            },
            "required": ["story_id", "idempotency_key"],
        },
        "handler": deploy_story,
    },
    {
        "name": "get_deployment",
        "title": "读取部署",
        "description": "读取部署状态、阶段状态、退出码与提交前后。",
        "scope": "deploy:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"deployment_id": _DID},
            "required": ["deployment_id"],
        },
        "handler": get_deployment,
    },
    {
        "name": "tail_deployment_log",
        "title": "读取部署日志",
        "description": "按 offset 增量读取日志，单次最多 200 行；tail=true 从末尾开始。",
        "scope": "deploy:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "deployment_id": _DID,
                "offset": {"type": "integer"},
                "tail": {"type": "boolean"},
            },
            "required": ["deployment_id"],
        },
        "handler": tail_deployment_log,
    },
    {
        "name": "wait_deployment",
        "title": "等待部署",
        "description": "长轮询状态或阶段变化，单次最长 25 秒，超时返回 pending。",
        "scope": "deploy:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "deployment_id": _DID,
                "timeout_s": {"type": "integer"},
            },
            "required": ["deployment_id"],
        },
        "handler": wait_deployment,
    },
    {
        "name": "cancel_deployment",
        "title": "取消部署",
        "description": "置取消标记，执行器在下一步前检查；仅发起人或管理员。",
        "scope": "deploy:run",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {"deployment_id": _DID},
            "required": ["deployment_id"],
        },
        "handler": cancel_deployment,
    },
    {
        "name": "rollback_deployment",
        "title": "回退部署",
        "description": (
            "回退到生产分支。生产回退需要 deploy:prod + 管理员/验收负责人，"
            "并带 confirm=\"ROLLBACK <deployment_id>\"。"
        ),
        "scope": "deploy:run",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "deployment_id": _DID,
                "confirm": {"type": "string"},
            },
            "required": ["deployment_id"],
        },
        "handler": rollback_deployment,
    },
]

TOOL_BY_NAME = {item["name"]: item for item in TOOLS}
