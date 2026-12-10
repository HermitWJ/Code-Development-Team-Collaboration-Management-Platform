"""需求单 MCP 工具。

每个工具只做三件事：校验参数、调用 stories 服务、返回紧凑 JSON。
角色、状态机、发号、乐观锁全部复用页面同一套实现，MCP 不另写规则。
"""

import base64

from django.core.cache import cache
from django.db.models import Q
from django.utils.dateparse import parse_datetime

from apps.code import git_ops
from apps.code.models import CodeBranch
from apps.common.exceptions import ApiError
from apps.common.permissions import MANAGER_ROLES, OWNER_ROLES, REVIEWER_ROLES
from apps.stories.models import BranchCommit, Project, Story, StoryTransition
from apps.stories.serializers import (
    StoryCreateSerializer,
    StorySerializer,
    StoryUpdateSerializer,
)
from apps.stories.services import (
    create_story,
    delete_story,
    perform_transition,
    resolve_branch_fields,
    update_story,
)
from apps.stories.state_machine import available_actions
from apps.teams.serializers import user_brief

STORY_STATUSES = {value for value, _ in Story.STATUS_CHOICES}
# 建单时的分支决策：existing=沿用现有分支，new=刚创建的新分支，none=不绑定
BRANCH_DECISIONS = {"existing", "new", "none"}
# 分支探测放在建单同步路径里：超时要短，结果短缓存，失败降级为不校验
BRANCH_PROBE_TIMEOUT = 6
BRANCH_CACHE_SECONDS = 60


def _project_brief(project):
    if project is None:
        return None
    return {
        "id": project.id,
        "name": project.name,
        "slug": project.slug,
        "main_branch": project.main_branch,
        "repo_url": project.repo_url,
    }


def _story_brief(story):
    return {
        "id": story.id,
        "story_no": story.story_no,
        "title": story.title,
        "type": story.type,
        "status": story.status,
        "status_label": story.get_status_display(),
        "priority": story.priority,
        "priority_label": story.get_priority_display(),
        "project": _project_brief(story.project),
        "assignee": user_brief(story.assignee),
        "version": story.version,
        "updated_at": story.updated_at.isoformat() if story.updated_at else "",
    }


def _get_story(ctx, story_id):
    try:
        story_id = int(story_id)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "story_id 不合法")
    story = (
        Story.objects.select_related("project", "assignee", "creator")
        .filter(id=story_id, team_id=ctx.team.id, is_deleted=False)
        .first()
    )
    if story is None:
        raise ApiError(404, "STORY_NOT_FOUND", "需求单不存在")
    return story


def _get_project(ctx, value):
    try:
        project_id = int(value)
    except (TypeError, ValueError):
        raise ApiError(
            400, "PROJECT_REQUIRED", "请先确定项目 project_id（可调用 list_projects）"
        )
    project = Project.objects.filter(id=project_id, team_id=ctx.team.id).first()
    if project is None:
        raise ApiError(404, "PROJECT_NOT_FOUND", "项目不存在")
    return project


def _bound_story_map(project):
    rows = (
        Story.objects.filter(
            team_id=project.team_id, project=project, is_deleted=False
        )
        .exclude(branch_name="")
        .values_list("branch_name", "story_no")
    )
    result = {}
    for branch, story_no in rows:
        result.setdefault(branch, []).append(story_no)
    return result


def _branch_cache_key(project):
    return (
        f"mcp:branches:{project.team_id}:{project.id}:"
        f"{project.clone_url or project.repo_url}"
    )


def _remote_branches_cached(project):
    """远端分支短缓存：一次建单不该被网络探测拖慢，失败也只缓存一小会儿。"""
    if not (project.clone_url or project.repo_url):
        return [], ""
    key = _branch_cache_key(project)
    cached = cache.get(key)
    if cached is not None:
        return cached
    rows = []
    warning = ""
    try:
        rows = git_ops.remote_branches(
            git_ops.clone_url_of(project),
            timeout=BRANCH_PROBE_TIMEOUT,
            attempts=1,
        )
    except ApiError as exc:
        warning = exc.message
    payload = (rows, warning)
    cache.set(key, payload, BRANCH_CACHE_SECONDS)
    return payload


def _project_branches(project):
    """项目分支清单：远端为准，仓库不可达时退回平台已记录的分支。

    返回 (rows, main_branch, warning)。远端不可达只给 warning，不阻断
    建单——分支校验会因此降级为「不校验」，而不是误拒。
    """
    main = project.main_branch or "main"
    rows = []
    seen = set()

    def push(name, sha="", source=""):
        if not name or name in seen:
            return
        seen.add(name)
        rows.append({"name": name, "sha": sha or "", "source": source})

    remote, warning = _remote_branches_cached(project)
    for item in remote:
        push(item["name"], item.get("sha"), "remote")
    for item in CodeBranch.objects.filter(project=project).order_by("name"):
        push(item.name, item.head_sha, "platform")
    push(main, "", "project")

    bound = _bound_story_map(project)
    for item in rows:
        item["stories"] = bound.get(item["name"], [])
    rows.sort(key=lambda row: (row["name"] != main, row["name"]))
    return rows, main, warning


def _resolve_branch_decision(ctx, payload):
    """建单前强制显式确认开发分支。

    服务端无法替 AI 向用户提问，但可以拒绝「没说用哪条分支」的建单请求：
    模型第一次调用会被挡回，再按错误提示列分支、问用户、重新调用。
    """
    project_id = payload.get("project_id")
    if project_id in (None, ""):
        payload.pop("branch_decision", None)
        if str(payload.get("branch_name") or "").strip():
            raise ApiError(
                400,
                "PROJECT_REQUIRED",
                "绑定开发分支前请先指定 project_id，并确认分支属于该项目",
            )
        return None
    project = _get_project(ctx, project_id)
    decision = str(payload.pop("branch_decision", "") or "").strip().lower()
    branch = str(payload.get("branch_name") or "").strip()

    if decision not in BRANCH_DECISIONS:
        raise ApiError(
            400,
            "BRANCH_DECISION_REQUIRED",
            "创建需求单前必须先向用户确认开发分支：调用 list_project_branches "
            "展示现有分支，用户要新分支时先调用 create_story_branch，确认后带 "
            "branch_decision 重新调用 create_story。",
            {
                "project": _project_brief(project),
                "branch_decision": ["existing", "new", "none"],
            },
        )
    if decision == "none":
        if branch:
            raise ApiError(
                400,
                "BRANCH_DECISION_CONFLICT",
                "branch_decision=none 时不接受 branch_name：请改选 existing/new，"
                "或清空 branch_name",
                {"branch_name": branch},
            )
        payload["branch_name"] = ""
        return project
    if not branch:
        raise ApiError(
            400, "BRANCH_NAME_REQUIRED", "已选择开发分支，但 branch_name 为空"
        )

    names = None
    rows, _main, warning = _project_branches(project)
    if not warning:
        names = {row["name"] for row in rows}
    if names is not None and branch not in names:
        if decision == "new":
            raise ApiError(
                400,
                "BRANCH_NOT_CREATED",
                f"分支 {branch} 还不存在，请先调用 create_story_branch 创建",
                {"branch": branch, "next_tool": "create_story_branch"},
            )
        raise ApiError(
            400,
            "BRANCH_NOT_FOUND",
            f"项目里没有分支 {branch}，请让用户重新选择",
            {"branch": branch, "branches": sorted(names)},
        )
    return project


def _serializer_errors(serializer):
    raise ApiError(400, "INVALID_PARAM", "参数不合法", serializer.errors)


def _detail(story, ctx):
    payload = dict(
        StorySerializer(
            story, context={"role": ctx.role, "user_id": ctx.user.id}
        ).data
    )
    transitions = (
        StoryTransition.objects.filter(story=story)
        .select_related("operator")
        .order_by("-id")[:30]
    )
    payload["transitions"] = [
        {
            "id": row.id,
            "from_status": row.from_status,
            "to_status": row.to_status,
            "operator": user_brief(row.operator),
            "remark": row.remark,
            "created_at": row.created_at.isoformat(),
        }
        for row in transitions
    ]
    change_sets = story.change_sets.order_by("-id")[:10]
    payload["change_sets"] = [
        {
            "id": row.id,
            "branch_name": row.branch_name,
            "base_branch": row.base_branch,
            "status": row.status,
            "status_label": row.get_status_display(),
            "head_sha": row.head_sha,
            "head_short_sha": row.head_sha[:8] if row.head_sha else "",
            "files_changed": row.files_changed,
        }
        for row in change_sets
    ]
    payload["commit_count"] = BranchCommit.objects.filter(story=story).count()
    from apps.code.review_service import gate_for_story

    payload["code_review_gate"] = gate_for_story(story)
    return payload


def _encode_cursor(story):
    raw = f"{story.updated_at.isoformat()}|{story.id}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        padded = text + "=" * (-len(text) % 4)
        raw = base64.urlsafe_b64decode(padded).decode("utf-8")
        time_text, id_text = raw.split("|", 1)
        updated_at = parse_datetime(time_text)
        if updated_at is None:
            raise ValueError("bad datetime")
        return updated_at, int(id_text)
    except (ValueError, TypeError):
        raise ApiError(400, "INVALID_CURSOR", "cursor 不合法，请从上一页返回值原样带回")


def _can_edit(story, ctx):
    return (
        ctx.role in MANAGER_ROLES
        or ctx.user.id in (story.creator_id, story.assignee_id)
    )


# ---------------------------------------------------------------------------
# 只读
# ---------------------------------------------------------------------------


def list_projects(ctx, args):
    rows = Project.objects.filter(team=ctx.team).order_by("id")
    return {
        "results": [_project_brief(row) for row in rows],
        "total": len(rows),
    }


def list_project_branches(ctx, args):
    """列出项目现有分支，供建单前让用户选择开发分支。"""
    value = args.get("project_id")
    if value in (None, ""):
        projects = list(
            Project.objects.filter(team=ctx.team).order_by("id")[:10]
        )
        if not projects:
            raise ApiError(404, "PROJECT_NOT_FOUND", "团队还没有项目")
        if len(projects) > 1:
            raise ApiError(
                400,
                "PROJECT_REQUIRED",
                "请指定 project_id",
                {"projects": [_project_brief(row) for row in projects]},
            )
        project = projects[0]
    else:
        project = _get_project(ctx, value)

    rows, main, warning = _project_branches(project)
    payload = {
        "project": _project_brief(project),
        "main_branch": main,
        "branches": rows,
    }
    if warning:
        payload["warning"] = warning
    return payload


def list_stories(ctx, args):
    status = str(args.get("status") or "").strip()
    if status and status not in STORY_STATUSES:
        raise ApiError(400, "INVALID_PARAM", "status 不合法")

    try:
        limit = int(args.get("limit") or 20)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "limit 不合法")
    limit = max(1, min(limit, 50))
    rows = Story.objects.filter(team_id=ctx.team.id, is_deleted=False).select_related(
        "project", "assignee"
    )
    if status:
        rows = rows.filter(status=status)

    assignee = args.get("assignee_id")
    if assignee == "me":
        rows = rows.filter(assignee_id=ctx.user.id)
    elif assignee not in (None, ""):
        try:
            rows = rows.filter(assignee_id=int(assignee))
        except (TypeError, ValueError):
            raise ApiError(400, "INVALID_PARAM", "assignee_id 不合法")

    project_id = args.get("project_id")
    if project_id not in (None, ""):
        try:
            rows = rows.filter(project_id=int(project_id))
        except (TypeError, ValueError):
            raise ApiError(400, "INVALID_PARAM", "project_id 不合法")

    keyword = str(args.get("q") or "").strip()
    if keyword:
        rows = rows.filter(
            Q(title__icontains=keyword)
            | Q(story_no__icontains=keyword)
            | Q(description__icontains=keyword)
        )

    since = str(args.get("updated_since") or "").strip()
    if since:
        since_dt = parse_datetime(since)
        if since_dt is None:
            raise ApiError(400, "INVALID_PARAM", "updated_since 需为 ISO 8601 时间")
        rows = rows.filter(updated_at__gte=since_dt)

    cursor = _decode_cursor(args.get("cursor"))
    if cursor is not None:
        updated_at, last_id = cursor
        rows = rows.filter(
            Q(updated_at__lt=updated_at)
            | Q(updated_at=updated_at, id__lt=last_id)
        )

    fetched = list(rows.order_by("-updated_at", "-id")[: limit + 1])
    has_more = len(fetched) > limit
    page = fetched[:limit]
    next_cursor = _encode_cursor(page[-1]) if has_more and page else ""
    return {
        "results": [_story_brief(row) for row in page],
        "total": len(page),
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


def get_story(ctx, args):
    story = _get_story(ctx, args.get("story_id"))
    return {"story": _detail(story, ctx)}


def get_story_timeline(ctx, args):
    story = _get_story(ctx, args.get("story_id"))
    rows = (
        StoryTransition.objects.filter(story=story)
        .select_related("operator")
        .order_by("-id")[:100]
    )
    return {
        "story_no": story.story_no,
        "transitions": [
            {
                "id": row.id,
                "from_status": row.from_status,
                "to_status": row.to_status,
                "operator": user_brief(row.operator),
                "remark": row.remark,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
    }


def get_story_gate(ctx, args):
    story = _get_story(ctx, args.get("story_id"))
    from apps.code.review_service import gate_for_story

    return {
        "story_no": story.story_no,
        "status": story.status,
        "gate": gate_for_story(story),
    }


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------


def create_story_tool(ctx, args):
    key = str(args.get("idempotency_key") or "").strip()
    if not key:
        raise ApiError(
            400,
            "IDEMPOTENCY_KEY_REQUIRED",
            "create_story 必须带 idempotency_key（建议 UUID）",
        )
    payload = dict(args)
    payload.pop("idempotency_key", None)
    payload.setdefault("type", "feat")
    # 外部 AI 默认按 Markdown 书写说明；页面富文本需显式传 description_format=html
    payload.setdefault("description_format", "markdown")

    def _run():
        # 有项目就必须带 branch_decision；没确认分支的建单会被挡回，让模型先问用户
        _resolve_branch_decision(ctx, payload)
        serializer = StoryCreateSerializer(
            data=payload, context={"team_id": ctx.team.id}
        )
        if not serializer.is_valid():
            _serializer_errors(serializer)
        data = dict(serializer.validated_data)
        resolve_branch_fields(ctx.team, data)
        story = create_story(ctx.team, ctx.user, data)
        return {"story": _detail(story, ctx)}

    return ctx.idempotent("create_story", key, payload, _run)


def create_story_branch(ctx, args):
    """按用户的明确选择创建开发分支：先建分支，再带着分支名建单。"""
    ctx.require_role(MANAGER_ROLES)
    project = _get_project(ctx, args.get("project_id"))
    branch = str(args.get("branch_name") or "").strip()
    if not branch:
        raise ApiError(400, "INVALID_PARAM", "branch_name 不能为空")
    base = str(args.get("base_branch") or "").strip()
    result = git_ops.create_remote_branch(project, branch, base)
    cache.delete(_branch_cache_key(project))
    CodeBranch.objects.get_or_create(
        project=project,
        name=result["name"],
        defaults={
            "base_branch": result["base_branch"],
            "fork_point_sha": result["head_sha"],
            "head_sha": result["head_sha"],
        },
    )
    return {
        "project": _project_brief(project),
        "branch": result,
        "checkout_command": (
            f"git fetch origin && git checkout {result['name']}"
            if not result["created"]
            else f"git fetch origin && git checkout -b {result['name']} "
            f"origin/{result['name']}"
        ),
        "next": {
            "tool": "create_story",
            "arguments": {
                "project_id": project.id,
                "branch_name": result["name"],
                "branch_decision": "new",
            },
        },
    }


def update_story_tool(ctx, args):
    story = _get_story(ctx, args.get("story_id"))
    if not _can_edit(story, ctx):
        raise ApiError(403, "ROLE_NOT_ALLOWED", "只能编辑自己创建或负责的需求单")
    payload = dict(args)
    payload.pop("story_id", None)
    # AI 改说明默认按 Markdown 处理，避免把 Markdown 原文塞进富文本格式
    if payload.get("description") and "description_format" not in payload:
        payload["description_format"] = "markdown"
    serializer = StoryUpdateSerializer(
        data=payload, context={"team_id": ctx.team.id, "story": story}
    )
    if not serializer.is_valid():
        _serializer_errors(serializer)
    data = dict(serializer.validated_data)
    resolve_branch_fields(ctx.team, data, story)
    story = update_story(story, data)
    return {"story": _detail(story, ctx)}


def assign_story(ctx, args):
    story = _get_story(ctx, args.get("story_id"))
    if not _can_edit(story, ctx):
        raise ApiError(403, "ROLE_NOT_ALLOWED", "只能指派自己创建或负责的需求单")
    payload = {
        "version": args.get("version"),
        "assignee_id": args.get("assignee_id"),
    }
    serializer = StoryUpdateSerializer(
        data=payload, context={"team_id": ctx.team.id}
    )
    if not serializer.is_valid():
        _serializer_errors(serializer)
    story = update_story(story, dict(serializer.validated_data))
    return {"story": _detail(story, ctx)}


def transition_story(ctx, args):
    story = _get_story(ctx, args.get("story_id"))
    action = str(args.get("action") or "").strip()
    if not action:
        raise ApiError(400, "INVALID_PARAM", "action 不能为空")
    try:
        version = int(args.get("version"))
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "version 不合法")
    remark = str(args.get("remark") or "").strip()

    if action in ("accept", "release"):
        ctx.require_scope("story:accept")
        ctx.require_role(REVIEWER_ROLES)
        expected = f"{action.upper()} {story.story_no} {version}"
        actual = str(args.get("confirm") or "").strip()
        if actual != expected:
            raise ApiError(
                400,
                "CONFIRM_MISMATCH",
                "最终动作需要 confirm 精确回显目标",
                {"expected": expected},
            )
    elif action == "accept_reject":
        ctx.require_scope("story:accept")
        ctx.require_role(REVIEWER_ROLES)
    else:
        ctx.require_scope("story:write")

    story, from_status, to_status = perform_transition(
        story, ctx.user, ctx.role, action, version, remark
    )
    return {
        "story": _story_brief(story),
        "from_status": from_status,
        "to_status": to_status,
        "available_actions": available_actions(story, ctx.role, ctx.user.id),
    }


def archive_story(ctx, args):
    ctx.require_scope("story:admin")
    ctx.require_role(OWNER_ROLES)
    story = _get_story(ctx, args.get("story_id"))
    expected = f"DELETE {story.story_no}"
    actual = str(args.get("confirm") or "").strip()
    if actual != expected:
        raise ApiError(
            400,
            "CONFIRM_MISMATCH",
            "删除需求单需要 confirm 精确回显单号",
            {"expected": expected},
        )
    delete_story(story, ctx.user)
    return {"story_no": story.story_no, "deleted": True}


# ---------------------------------------------------------------------------
# 元数据
# ---------------------------------------------------------------------------

_SID = {"type": "integer", "description": "需求单 ID"}
_VERSION = {"type": "integer", "description": "当前 version，乐观锁"}

TOOLS = [
    {
        "name": "list_projects",
        "title": "列出项目",
        "description": "列出当前团队的项目与主线分支，供建单时选择 project_id。",
        "scope": "story:read",
        "read_only": True,
        "parameters": {"type": "object", "properties": {}},
        "handler": list_projects,
    },
    {
        "name": "list_project_branches",
        "title": "列出项目分支",
        "description": (
            "列出项目现有分支（远端 + 平台已记录），含主线与已绑定的需求单。"
            "建单前必须调用本工具，把分支清单交给用户确认开发分支。"
        ),
        "scope": "story:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "integer",
                    "description": "项目 ID；团队只有一个项目时可省略",
                }
            },
        },
        "handler": list_project_branches,
    },
    {
        "name": "list_stories",
        "title": "查询需求单",
        "description": (
            "按状态、负责人、项目、关键词、更新时间筛选需求单，游标分页。"
            "assignee_id 传 me 表示只看自己。"
        ),
        "scope": "story:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "description": (
                        "planning/developing/pending_test/pending_accept/"
                        "accepted/released/cancelled/suspended"
                    ),
                },
                "assignee_id": {"type": "string", "description": "成员 ID 或 me"},
                "project_id": {"type": "integer"},
                "q": {"type": "string", "description": "标题/单号/描述关键词"},
                "updated_since": {
                    "type": "string",
                    "description": "ISO 8601 时间，只返回之后更新的单",
                },
                "limit": {"type": "integer", "description": "默认 20，最大 50"},
                "cursor": {"type": "string", "description": "上一页返回的 next_cursor"},
            },
        },
        "handler": list_stories,
    },
    {
        "name": "get_story",
        "title": "读取需求单",
        "description": (
            "读取详情、验收标准、可用动作、流转、关联变更集与验收门禁。"
            "返回值里的 version 是后续写操作的乐观锁。"
        ),
        "scope": "story:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"story_id": _SID},
            "required": ["story_id"],
        },
        "handler": get_story,
    },
    {
        "name": "get_story_timeline",
        "title": "读取流转流水",
        "description": "读取需求单最近 100 条状态流转，含操作人与备注。",
        "scope": "story:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"story_id": _SID},
            "required": ["story_id"],
        },
        "handler": get_story_timeline,
    },
    {
        "name": "get_story_gate",
        "title": "读取验收门禁",
        "description": "返回需求单的评审/发布门禁缺项，用于判断能否验收或发布。",
        "scope": "story:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"story_id": _SID},
            "required": ["story_id"],
        },
        "handler": get_story_gate,
    },
    {
        "name": "create_story",
        "title": "创建需求单",
        "description": (
            "创建需求单并取号。必须带 idempotency_key，重复提交返回首次结果。"
            "acceptance_criteria 传 [{text}] 或字符串数组。"
            "带 project_id 时必须先向用户确认开发分支，并传 branch_decision。"
        ),
        "scope": "story:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "标题，必填"},
                "type": {"type": "string", "description": "默认 feat"},
                "description": {
                    "type": "string",
                    "description": "说明正文，默认按 Markdown 解析",
                },
                "description_format": {
                    "type": "string",
                    "enum": ["markdown", "html"],
                    "description": "默认 markdown；仅在传入 HTML 片段时指定 html",
                },
                "acceptance_criteria": {"type": "array", "items": {}},
                "priority": {
                    "type": "string",
                    "description": "low/medium/high/urgent，默认 medium",
                },
                "project_id": {"type": "integer"},
                "assignee_id": {"type": "integer"},
                "branch_name": {
                    "type": "string",
                    "description": "用户确认的开发分支名；branch_decision=none 时留空",
                },
                "branch_decision": {
                    "type": "string",
                    "enum": ["existing", "new", "none"],
                    "description": (
                        "有 project_id 时必填：existing=沿用已有分支，"
                        "new=刚通过 create_story_branch 创建的分支，none=不绑定分支。"
                        "未向用户确认分支前不要调用本工具。"
                    ),
                },
                "idempotency_key": {
                    "type": "string",
                    "description": "客户端生成的唯一键，建议 UUID",
                },
            },
            "required": ["title", "idempotency_key"],
        },
        "handler": create_story_tool,
    },
    {
        "name": "create_story_branch",
        "title": "创建开发分支",
        "description": (
            "用户明确要新分支时调用：从基线创建远端分支并登记到平台，"
            "返回后把 branch_decision=new 与 branch_name 传给 create_story。"
            "仅团队管理员可用；仓库凭据只读时会返回手动创建命令。"
        ),
        "scope": "story:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "项目 ID"},
                "branch_name": {
                    "type": "string",
                    "description": "要创建的分支名，如 feature/COL-1024",
                },
                "base_branch": {
                    "type": "string",
                    "description": "基线分支，默认项目 main",
                },
            },
            "required": ["project_id", "branch_name"],
        },
        "handler": create_story_branch,
    },
    {
        "name": "update_story",
        "title": "修改需求单",
        "description": (
            "修改标题、描述、验收标准、优先级、项目或分支。"
            "必须带 version，冲突返回 409 与最新版本。"
        ),
        "scope": "story:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "story_id": _SID,
                "version": _VERSION,
                "title": {"type": "string"},
                "type": {"type": "string"},
                "description": {"type": "string"},
                "description_format": {
                    "type": "string",
                    "enum": ["markdown", "html"],
                    "description": "不传则沿用需求单当前格式",
                },
                "acceptance_criteria": {"type": "array", "items": {}},
                "priority": {"type": "string"},
                "project_id": {"type": "integer"},
                "branch_name": {"type": "string"},
            },
            "required": ["story_id", "version"],
        },
        "handler": update_story_tool,
    },
    {
        "name": "assign_story",
        "title": "指派负责人",
        "description": "把需求单指派给本团队成员，触发站内通知。必带 version。",
        "scope": "story:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "story_id": _SID,
                "version": _VERSION,
                "assignee_id": {"type": "integer", "description": "本团队成员 ID"},
            },
            "required": ["story_id", "version", "assignee_id"],
        },
        "handler": assign_story,
    },
    {
        "name": "transition_story",
        "title": "推进需求单",
        "description": (
            "执行状态流转。accept/release 需要 story:accept 与管理员/验收负责人角色，"
            "并带 confirm=\"ACCEPT|RELEASE <单号> <version>\"。"
        ),
        "scope": "story:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "story_id": _SID,
                "action": {
                    "type": "string",
                    "description": "start/submit_test/submit_accept/accept/release/...",
                },
                "version": _VERSION,
                "remark": {"type": "string", "description": "打回/暂停时必填"},
                "confirm": {
                    "type": "string",
                    "description": "accept/release 必填：ACCEPT <单号> <version>",
                },
            },
            "required": ["story_id", "action", "version"],
        },
        "handler": transition_story,
    },
    {
        "name": "archive_story",
        "title": "删除需求单",
        "description": (
            "软删除需求单，仅团队管理员。必须带 confirm=\"DELETE <单号>\"。"
            "历史流水保留，查询入口不再返回。"
        ),
        "scope": "story:admin",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "story_id": _SID,
                "confirm": {"type": "string", "description": "DELETE <单号>"},
            },
            "required": ["story_id", "confirm"],
        },
        "handler": archive_story,
    },
]

TOOL_BY_NAME = {item["name"]: item for item in TOOLS}
