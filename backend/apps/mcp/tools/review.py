"""代码评审 MCP 工具。

复用平台已有的上下文构建、变更集刷新、门禁与评审服务：
外部 AI 只负责读 diff、判断和提交意见，平台负责 head 校验、轮次承接与落库。
"""

import time

from django.utils import timezone

from apps.ai_review.context import build_context, build_previous_block
from apps.ai_review.models import AIReviewRun
from apps.ai_review.service import record_external_round
from apps.code import git_ops
from apps.code.models import ChangeSet, ReviewComment
from apps.code.review_service import (
    add_comment,
    build_readiness,
    create_or_refresh_change_set,
    refresh_change_set,
    submit_review,
    update_comment,
)
from apps.common.exceptions import ApiError
from apps.common.permissions import REVIEWER_ROLES
from apps.stories.models import Story
from apps.stories.serializers import user_brief
from apps.stories.services import advance_to_pending_accept
from apps.teams.models import TeamMember

SEVERITIES = {"p0", "p1", "p2"}
SIDES = {"new", "old"}
CONFIDENCES = {"certain", "verified"}
VERDICTS = {
    AIReviewRun.VERDICT_ISSUES,
    AIReviewRun.VERDICT_CLEAN,
    AIReviewRun.VERDICT_INSUFFICIENT,
}
HUMAN_VERDICTS = {"approve", "request_changes", "comment"}
DENY_MARKERS = (
    ".env",
    ".local.",
    "/.git/",
    ".venv/",
    "node_modules/",
    "id_rsa",
    ".pem",
    ".key",
)
READ_MAX_LINES = 200
SEARCH_MAX = 20
DIFF_MAX_CHARS = 35000
COMMIT_MAX = 60
POLL_SECONDS = 2


def _denied(path):
    text = f"/{path}".replace("\\", "/").lower()
    return any(marker in text for marker in DENY_MARKERS)


def _get_change_set(ctx, change_set_id):
    try:
        change_set_id = int(change_set_id)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "change_set_id 不合法")
    row = (
        ChangeSet.objects.select_related("project", "story", "assignee", "creator")
        .filter(id=change_set_id, project__team_id=ctx.team.id)
        .first()
    )
    if row is None:
        raise ApiError(404, "CHANGE_SET_NOT_FOUND", "变更集不存在")
    return row


def _guard_repo(change_set):
    try:
        data = build_context(change_set)
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 - 仓库异常转成可操作提示
        raise ApiError(
            400,
            "REPO_NOT_READY",
            "读取仓库上下文失败",
            {"type": type(exc).__name__},
        )
    if data.get("repo") is None:
        raise ApiError(
            400,
            "REPO_NOT_READY",
            "镜像仓库不可用，请先在「代码工程」完成同步",
        )
    return data


def _round_brief(run):
    return {
        "run_id": run.id,
        "round_no": run.round_no,
        "head_sha": run.head_sha,
        "head_short_sha": run.head_sha[:8] if run.head_sha else "",
        "verdict": run.verdict,
        "verdict_label": run.get_verdict_display() if run.verdict else "",
        "summary": run.summary,
        "counts": run.counts or {},
        "origin": run.origin,
        "external_client": run.external_client,
        "created_at": run.created_at.isoformat() if run.created_at else "",
        "is_current": bool(run.head_sha)
        and run.head_sha == run.change_set.head_sha,
    }


def _comment_brief(row):
    return {
        "id": row.id,
        "file_path": row.file_path,
        "line_no": row.line_no,
        "side": row.side,
        "severity": row.severity,
        "body": row.body,
        "issue_state": row.issue_state,
        "confidence": row.confidence,
        "resolved": row.resolved,
        "confirmed_by_human": row.confirmed_by_human,
        "ai_run_id": row.ai_run_id,
        "author": user_brief(row.author) if row.author_id else None,
        "created_at": row.created_at.isoformat(),
    }


def _change_set_payload(change_set):
    story = change_set.story
    reviews = change_set.reviews.select_related("reviewer").order_by("-id")[:10]
    runs = change_set.ai_runs.order_by("-id")[:20]
    comments = (
        change_set.comments.filter(parent__isnull=True)
        .select_related("author")
        .order_by("file_path", "line_no", "id")
    )
    return {
        "change_set": {
            "id": change_set.id,
            "title": change_set.title,
            "branch_name": change_set.branch_name,
            "base_branch": change_set.base_branch,
            "head_sha": change_set.head_sha,
            "head_short_sha": change_set.head_sha[:8] if change_set.head_sha else "",
            "fork_point_sha": change_set.fork_point_sha,
            "status": change_set.status,
            "status_label": change_set.get_status_display(),
            "additions": change_set.additions,
            "deletions": change_set.deletions,
            "files_changed": change_set.files_changed,
            "project": {
                "id": change_set.project_id,
                "name": change_set.project.name,
                "slug": change_set.project.slug,
            },
            "story": (
                {
                    "id": story.id,
                    "story_no": story.story_no,
                    "title": story.title,
                    "status": story.status,
                    "acceptance_criteria": story.acceptance_criteria or [],
                }
                if story
                else None
            ),
            "created_at": change_set.created_at.isoformat(),
            "updated_at": change_set.updated_at.isoformat(),
        },
        "readiness": build_readiness(change_set),
        "rounds": [_round_brief(row) for row in runs],
        "reviews": [
            {
                "id": row.id,
                "verdict": row.verdict,
                "verdict_label": row.get_verdict_display(),
                "summary": row.summary,
                "head_sha": row.head_sha,
                "head_short_sha": row.head_sha[:8] if row.head_sha else "",
                "reviewer": user_brief(row.reviewer),
                "created_at": row.created_at.isoformat(),
            }
            for row in reviews
        ],
        "comments": [_comment_brief(row) for row in comments],
    }


def list_change_sets(ctx, args):
    rows = ChangeSet.objects.filter(project__team_id=ctx.team.id).select_related(
        "project", "story"
    )
    story_id = args.get("story_id")
    if story_id not in (None, ""):
        try:
            rows = rows.filter(story_id=int(story_id))
        except (TypeError, ValueError):
            raise ApiError(400, "INVALID_PARAM", "story_id 不合法")
    status = str(args.get("status") or "").strip()
    if status:
        rows = rows.filter(status=status)
    if args.get("open") in (True, "true", "1"):
        rows = rows.filter(status__in=ChangeSet.OPEN_STATUSES)
    branch = str(args.get("branch") or "").strip()
    if branch:
        rows = rows.filter(branch_name=branch)
    try:
        limit = int(args.get("limit") or 20)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "limit 不合法")
    limit = max(1, min(limit, 50))
    rows = list(rows.order_by("-id")[:limit])
    return {
        "results": [
            {
                "id": row.id,
                "title": row.title,
                "branch_name": row.branch_name,
                "base_branch": row.base_branch,
                "head_sha": row.head_sha,
                "head_short_sha": row.head_sha[:8] if row.head_sha else "",
                "status": row.status,
                "status_label": row.get_status_display(),
                "story_no": row.story.story_no if row.story_id else "",
                "files_changed": row.files_changed,
                "additions": row.additions,
                "deletions": row.deletions,
                "updated_at": row.updated_at.isoformat(),
            }
            for row in rows
        ],
        "total": len(rows),
    }


def create_change_set(ctx, args):
    """按需求单创建/刷新变更集；只有显式要求时才推进需求单状态。

    默认只创建/刷新变更集，不改需求单状态：仅「建了变更集」不代表可以验收。
    需要提前推进时显式传 advance_to_pending_accept=true；后续提交 clean
    评审轮次也会自动推进。状态推进失败（不是负责人/管理员）不阻断评审，
    在结果里给出 warnings，由 AI 转告用户。
    """
    try:
        story_id = int(args.get("story_id"))
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "story_id 不合法")
    story = (
        Story.objects.select_related("project", "assignee")
        .filter(id=story_id, team_id=ctx.team.id, is_deleted=False)
        .first()
    )
    if story is None:
        raise ApiError(404, "STORY_NOT_FOUND", "需求单不存在")
    if not story.project_id or not story.branch_name:
        raise ApiError(
            400,
            "STORY_BRANCH_MISSING",
            "需求单未绑定项目或开发分支，无法创建变更集",
            {"project_id": story.project_id, "branch_name": story.branch_name},
        )

    assignee_id = args.get("assignee_id")
    if assignee_id not in (None, ""):
        try:
            assignee_id = int(assignee_id)
        except (TypeError, ValueError):
            raise ApiError(400, "INVALID_PARAM", "assignee_id 不合法")
        if not TeamMember.objects.filter(
            team_id=ctx.team.id,
            user_id=assignee_id,
            role__in=REVIEWER_ROLES,
        ).exists():
            raise ApiError(
                400, "INVALID_PARAM", "评审对接人必须是团队管理员或验收负责人"
            )
    else:
        assignee_id = None

    advance = args.get("advance_to_pending_accept", False)
    if isinstance(advance, str):
        advance = advance.strip().lower() not in ("false", "0", "no", "off")
    steps = []
    advance_warning = ""
    if advance and story.status != Story.STATUS_PENDING_ACCEPT:
        try:
            ctx.require_scope("story:write")
            story, steps = advance_to_pending_accept(
                story,
                ctx.user,
                ctx.role,
                "MCP 创建变更集，显式提交待验收",
            )
        except ApiError as exc:
            # 事务已回滚，内存里的 story 可能停在中间态，刷新成库里的真实状态
            story.refresh_from_db()
            advance_warning = exc.message

    change_set = create_or_refresh_change_set(
        ctx.team,
        story.project,
        story.branch_name,
        ctx.user,
        story_id=story.id,
        assignee_id=assignee_id,
    )
    change_set = (
        ChangeSet.objects.filter(id=change_set.id)
        .select_related("project", "story", "creator", "assignee")
        .prefetch_related("reviews", "comments")
        .first()
    )
    payload = _change_set_payload(change_set)
    payload["story"] = {
        "id": story.id,
        "story_no": story.story_no,
        "status": story.status,
        "status_label": story.get_status_display(),
        "version": story.version,
    }
    payload["transitions"] = steps
    warnings = []
    if advance_warning:
        warnings.append(f"需求单状态未推进：{advance_warning}")
    if story.status != Story.STATUS_PENDING_ACCEPT:
        warnings.append("需求单尚未进入待验收，验收门禁暂时不生效")
    if warnings:
        payload["warnings"] = warnings
    return payload


def get_change_set(ctx, args):
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    payload = _change_set_payload(change_set)
    payload["previous"] = build_previous_block(change_set)
    return payload


def list_change_set_commits(ctx, args):
    """本次变更集内的提交清单：每次 push/迭代改了哪些文件、多少行。

    评审方没有本地仓库时，用这个接口按提交逐条看，不必 git log。
    """
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    context = _guard_repo(change_set)
    repo = context["repo"]
    base_sha = change_set.fork_point_sha or context["base_sha"]
    try:
        rows = git_ops.branch_commits(
            repo, base_sha, change_set.head_sha, limit=COMMIT_MAX
        )
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 - 仓库异常转成可操作提示
        raise ApiError(
            400,
            "GIT_RANGE_FAILED",
            "读取提交范围失败",
            {"type": type(exc).__name__},
        )
    commits = []
    for row in rows:
        stat = git_ops.commit_stat(repo, row["sha"])
        commits.append(
            {
                "sha": row["sha"],
                "short_sha": row["sha"][:8],
                "title": row["title"],
                "author": row["author"],
                "committed_at": row["committed_at"],
                "additions": stat["additions"],
                "deletions": stat["deletions"],
                "files_changed": stat["files_changed"],
            }
        )
    return {
        "change_set_id": change_set.id,
        "base_sha": base_sha,
        "head_sha": change_set.head_sha,
        "commits": commits,
        "truncated": len(rows) >= COMMIT_MAX,
    }


def get_commit_diff(ctx, args):
    """单个提交的文件与 patch；提交必须属于当前变更集范围。"""
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    wanted_sha = str(args.get("sha") or "").strip()
    if not wanted_sha:
        raise ApiError(400, "INVALID_PARAM", "sha 不能为空")
    context = _guard_repo(change_set)
    repo = context["repo"]
    base_sha = change_set.fork_point_sha or context["base_sha"]
    try:
        rows = git_ops.branch_commits(
            repo, base_sha, change_set.head_sha, limit=COMMIT_MAX
        )
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 - 仓库异常转成可操作提示
        raise ApiError(
            400,
            "GIT_RANGE_FAILED",
            "读取提交范围失败",
            {"type": type(exc).__name__},
        )
    commit = next(
        (
            row
            for row in rows
            if row["sha"] == wanted_sha or row["sha"].startswith(wanted_sha)
        ),
        None,
    )
    if commit is None:
        raise ApiError(
            404,
            "COMMIT_NOT_IN_CHANGE",
            "该提交不在当前变更集范围内",
            {"head_sha": change_set.head_sha},
        )

    path_filter = str(args.get("path") or "").strip()
    files = git_ops.commit_files(repo, commit["sha"])
    if path_filter:
        files = [row for row in files if row["path"] == path_filter]
        if not files:
            raise ApiError(404, "FILE_NOT_IN_COMMIT", "该文件不在本次提交内")

    try:
        budget = int(args.get("max_chars") or DIFF_MAX_CHARS)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "max_chars 不合法")
    budget = max(2000, min(budget, 60000))
    used = 0
    truncated = False
    result = []
    for row in files:
        if row.get("binary"):
            patch = f"（二进制文件，未纳入评审：+{row['additions']}/-{row['deletions']}）"
        else:
            patch = git_ops.commit_patch(repo, commit["sha"], row["path"]) or ""
        if used + len(patch) > budget:
            remain = max(0, budget - used)
            patch = patch[:remain] + "\n…（本页 diff 已达上限，请按 path 单独读取）"
            truncated = True
        used += len(patch)
        result.append(
            {
                "path": row["path"],
                "additions": row.get("additions", 0),
                "deletions": row.get("deletions", 0),
                "binary": bool(row.get("binary")),
                "patch": patch,
            }
        )
        if truncated:
            break
    return {
        "change_set_id": change_set.id,
        "sha": commit["sha"],
        "short_sha": commit["sha"][:8],
        "title": commit["title"],
        "author": commit["author"],
        "committed_at": commit["committed_at"],
        "files": result,
        "truncated": truncated,
    }


def get_change_set_diff(ctx, args):
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    context = _guard_repo(change_set)
    wanted = str(args.get("path") or "").strip()
    files = context["files"]
    if wanted:
        files = [row for row in files if row["path"] == wanted]
        if not files:
            raise ApiError(404, "FILE_NOT_IN_CHANGE", "该文件不在本次变更范围内")

    try:
        budget = int(args.get("max_chars") or DIFF_MAX_CHARS)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "max_chars 不合法")
    budget = max(2000, min(budget, 60000))
    used = 0
    truncated = False
    result = []
    for row in files:
        patch = context["patches"].get(row["path"]) or ""
        if used + len(patch) > budget:
            remain = max(0, budget - used)
            patch = patch[:remain] + "\n…（本页 diff 已达上限，请按 path 单独读取）"
            truncated = True
        used += len(patch)
        result.append(
            {
                "path": row["path"],
                "additions": row.get("additions", 0),
                "deletions": row.get("deletions", 0),
                "binary": bool(row.get("binary")),
                "patch": patch,
            }
        )
        if truncated:
            break
    return {
        "change_set_id": change_set.id,
        "head_sha": change_set.head_sha,
        "base_sha": context["base_sha"],
        "files": result,
        "truncated": truncated,
        "notes": context["gaps"],
    }


def read_repo_file(ctx, args):
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    path = str(args.get("path") or "").strip().lstrip("/")
    if not path or _denied(path):
        raise ApiError(400, "PATH_NOT_ALLOWED", "该路径不允许读取")
    repo = git_ops.mirror_if_ready(change_set.project)
    if repo is None:
        raise ApiError(400, "REPO_NOT_READY", "镜像仓库不可用")
    try:
        start = max(1, int(args.get("start") or 1))
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "start 不合法")
    end = args.get("end")
    data = git_ops.show_file(
        repo,
        change_set.head_sha,
        path,
        start=start,
        end=end,
        max_lines=READ_MAX_LINES,
    )
    if data is None:
        raise ApiError(404, "FILE_NOT_FOUND", "文件不存在或读取失败")
    return data


def search_repo_code(ctx, args):
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    pattern = str(args.get("pattern") or "").strip()
    if not pattern:
        raise ApiError(400, "INVALID_PARAM", "pattern 不能为空")
    repo = git_ops.mirror_if_ready(change_set.project)
    if repo is None:
        raise ApiError(400, "REPO_NOT_READY", "镜像仓库不可用")
    rows = git_ops.grep(
        repo,
        change_set.head_sha,
        pattern,
        glob=args.get("glob") or None,
        limit=SEARCH_MAX,
    )
    return {"count": len(rows), "rows": rows}


def list_review_rounds(ctx, args):
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    runs = change_set.ai_runs.order_by("-id")[:50]
    return {
        "change_set_id": change_set.id,
        "head_sha": change_set.head_sha,
        "rounds": [_round_brief(row) for row in runs],
    }


def get_review_gate(ctx, args):
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    return {
        "change_set_id": change_set.id,
        "head_sha": change_set.head_sha,
        "gate": build_readiness(change_set),
    }


def sync_change_set(ctx, args):
    ctx.require_scope("review:write")
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    try:
        refresh_change_set(change_set)
    except ApiError as exc:
        raise ApiError(
            400,
            "REPO_NOT_READY",
            "刷新变更集失败",
            {"reason": exc.message},
        )
    return {
        "change_set_id": change_set.id,
        "head_sha": change_set.head_sha,
        "head_short_sha": change_set.head_sha[:8] if change_set.head_sha else "",
        "files_changed": change_set.files_changed,
        "additions": change_set.additions,
        "deletions": change_set.deletions,
    }


def _validate_issues(context, raw_issues):
    if not isinstance(raw_issues, list):
        raise ApiError(400, "INVALID_PARAM", "comments 必须是数组")
    if len(raw_issues) > 50:
        raise ApiError(400, "INVALID_PARAM", "单轮意见不能超过 50 条")
    changed = {row["path"] for row in context["files"]}
    issues = []
    for raw in raw_issues:
        if not isinstance(raw, dict):
            raise ApiError(400, "INVALID_PARAM", "每条意见必须是对象")
        file_path = str(raw.get("file_path") or "").strip().lstrip("/")
        if not file_path or file_path not in changed:
            raise ApiError(
                400,
                "FILE_NOT_IN_CHANGE",
                "意见指向的文件不在本次变更范围内",
                {"file_path": file_path},
            )
        try:
            line_no = int(raw.get("line_no") or 0)
        except (TypeError, ValueError):
            raise ApiError(400, "INVALID_PARAM", "line_no 不合法")
        if line_no < 1:
            raise ApiError(400, "INVALID_PARAM", "line_no 必须从 1 开始")
        severity = str(raw.get("severity") or "").strip()
        if severity not in SEVERITIES:
            raise ApiError(400, "INVALID_PARAM", "severity 只能是 p0/p1/p2")
        side = str(raw.get("side") or ReviewComment.SIDE_NEW).strip()
        if side not in SIDES:
            raise ApiError(400, "INVALID_PARAM", "side 只能是 new/old")
        body = str(raw.get("body") or "").strip()
        if not body:
            raise ApiError(400, "INVALID_PARAM", "意见正文不能为空")
        if len(body) > 4000:
            raise ApiError(400, "INVALID_PARAM", "单条意见正文不能超过 4000 字")
        confidence = str(raw.get("confidence") or "verified").strip()
        if confidence not in CONFIDENCES:
            raise ApiError(400, "INVALID_PARAM", "confidence 只能是 certain/verified")
        carried = raw.get("carried_from")
        try:
            carried = int(carried) if carried not in (None, "") else None
        except (TypeError, ValueError):
            raise ApiError(400, "INVALID_PARAM", "carried_from 不合法")
        issues.append(
            {
                "file_path": file_path,
                "line_no": line_no,
                "side": side,
                "severity": severity,
                "body": body,
                "confidence": confidence,
                "carried_from": carried,
                "commit_sha": str(raw.get("commit_sha") or "")[:64],
            }
        )
    return issues


def _advance_story_for_review(ctx, change_set, enabled=True, verdict=""):
    """只有 clean 轮次才把需求单推进到待验收；失败只告警，不影响评审落库。"""
    story = change_set.story
    if not enabled or story is None:
        return story, [], []
    if verdict != AIReviewRun.VERDICT_CLEAN:
        # 发现问题/无法判断的轮次与「待验收」矛盾，不能推进状态
        return story, [], []
    if story.status in (
        Story.STATUS_PENDING_ACCEPT,
        Story.STATUS_ACCEPTED,
        Story.STATUS_RELEASED,
        Story.STATUS_CANCELLED,
        Story.STATUS_SUSPENDED,
    ):
        return story, [], []
    try:
        ctx.require_scope("story:write")
        story, steps = advance_to_pending_accept(
            story,
            ctx.user,
            ctx.role,
            "MCP 提交 clean 评审轮次，自动提交待验收",
        )
        change_set.refresh_from_db()
        return story, steps, []
    except ApiError as exc:
        # 多步流转是原子事务，失败后库内应回到起始状态；刷新避免返回中间态
        story.refresh_from_db()
        return story, [], [f"需求单状态未推进：{exc.message}"]


def submit_review_round(ctx, args):
    key = str(args.get("idempotency_key") or "").strip()
    if not key:
        raise ApiError(
            400,
            "IDEMPOTENCY_KEY_REQUIRED",
            "submit_review_round 必须带 idempotency_key",
        )
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    if change_set.status in (
        ChangeSet.STATUS_MERGED,
        ChangeSet.STATUS_ABANDONED,
    ):
        raise ApiError(409, "CHANGE_SET_CLOSED", "变更集已结束，不能再提交轮次")
    try:
        refresh_change_set(change_set)
    except ApiError:
        pass

    head_sha = str(args.get("head_sha") or "").strip()
    if not head_sha or head_sha != change_set.head_sha:
        raise ApiError(
            409,
            "STALE_HEAD",
            "变更集 head 已变化，请重新读取 diff 后提交",
            {
                "latest_head": change_set.head_sha,
                "latest_head_short": change_set.head_sha[:8],
            },
        )
    if change_set.status == ChangeSet.STATUS_APPROVED:
        # 人工已通过即关单；后续提交由人决定是否重开评审
        raise ApiError(
            409,
            "CHANGE_SET_APPROVED",
            "该变更集已通过评审，无需继续提交轮次",
        )

    context = _guard_repo(change_set)
    if not context["files"]:
        raise ApiError(400, "NO_CHANGES", "本次变更没有可评审文件")

    issues = _validate_issues(context, args.get("comments") or [])
    verdict = str(args.get("verdict") or "").strip()
    if verdict not in VERDICTS:
        raise ApiError(
            400,
            "INVALID_PARAM",
            "verdict 只能是 clean/issues_found/insufficient_info",
        )
    if verdict == AIReviewRun.VERDICT_CLEAN and issues:
        raise ApiError(400, "INVALID_PARAM", "verdict=clean 时不能提交意见")
    if verdict == AIReviewRun.VERDICT_ISSUES and not issues:
        raise ApiError(400, "INVALID_PARAM", "verdict=issues_found 时至少要有一条意见")

    fixed = args.get("fixed_previous") or []
    if not isinstance(fixed, list):
        raise ApiError(400, "INVALID_PARAM", "fixed_previous 必须是数组")
    checked = args.get("checked_scope") or {}
    if not isinstance(checked, dict):
        raise ApiError(400, "INVALID_PARAM", "checked_scope 必须是对象")
    not_covered = args.get("not_covered") or []
    if not isinstance(not_covered, list):
        raise ApiError(400, "INVALID_PARAM", "not_covered 必须是数组")

    advance_story = args.get("advance_story", True)
    if isinstance(advance_story, str):
        advance_story = advance_story.strip().lower() not in (
            "false",
            "0",
            "no",
            "off",
        )
    advance_story = bool(advance_story)

    payload = {
        "change_set_id": change_set.id,
        "head_sha": head_sha,
        "verdict": verdict,
        "summary": str(args.get("summary") or "")[:2000],
        "focus": str(args.get("focus") or "")[:200],
        "comments": issues,
        "fixed_previous": fixed,
        "checked_scope": checked,
        "not_covered": not_covered,
        "advance_story": advance_story,
    }

    def _run():
        story, steps, warnings = _advance_story_for_review(
            ctx, change_set, payload["advance_story"], verdict
        )
        run, counts = record_external_round(
            change_set,
            token=ctx.token,
            client_name=ctx.client_name,
            head_sha=head_sha,
            verdict=verdict,
            summary=payload["summary"],
            issues=issues,
            fixed_ids=fixed,
            checked_scope=checked,
            not_covered=not_covered,
            focus=payload["focus"],
        )
        change_set.refresh_from_db()
        result = {
            "round": _round_brief(run),
            "counts": counts,
            "gate": build_readiness(change_set),
            "next_actions": [
                "继续读取 diff 并提交下一轮",
                "由管理员/验收负责人下评审结论",
            ],
        }
        if story is not None:
            result["story"] = {
                "id": story.id,
                "story_no": story.story_no,
                "status": story.status,
                "status_label": story.get_status_display(),
                "version": story.version,
            }
            result["story_transitions"] = steps
        if warnings:
            result["warnings"] = warnings
        return result

    return ctx.idempotent("submit_review_round", key, payload, _run)


def reply_review_comment(ctx, args):
    ctx.require_scope("review:write")
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    parent_id = args.get("parent_id")
    if parent_id in (None, ""):
        raise ApiError(400, "INVALID_PARAM", "parent_id 不能为空")
    body = str(args.get("body") or "").strip()
    if not body:
        raise ApiError(400, "INVALID_PARAM", "回复内容不能为空")
    comment = add_comment(
        change_set,
        ctx.user,
        {"body": body[:4000], "parent_id": parent_id},
    )
    return {"comment": _comment_brief(comment)}


def resolve_review_comment(ctx, args):
    ctx.require_scope("review:write")
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    try:
        comment_id = int(args.get("comment_id"))
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "comment_id 不合法")
    comment = ReviewComment.objects.filter(
        id=comment_id, change_set=change_set
    ).first()
    if comment is None:
        raise ApiError(404, "COMMENT_NOT_FOUND", "意见不存在")
    comment = update_comment(
        comment, ctx.user, ctx.role, {"resolved": True}
    )
    return {
        "comment": _comment_brief(comment),
        "gate": build_readiness(change_set),
    }


def confirm_review_comment(ctx, args):
    ctx.require_scope("review:accept")
    ctx.require_role(REVIEWER_ROLES)
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    try:
        comment_id = int(args.get("comment_id"))
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "comment_id 不合法")
    comment = ReviewComment.objects.filter(
        id=comment_id, change_set=change_set
    ).first()
    if comment is None:
        raise ApiError(404, "COMMENT_NOT_FOUND", "意见不存在")
    if not comment.is_ai or comment.severity != ReviewComment.SEVERITY_P0:
        raise ApiError(400, "INVALID_PARAM", "只能确认 AI 的 P0 意见")
    comment.confirmed_by_human = True
    comment.confirmed_by = ctx.user
    comment.confirmed_at = timezone.now()
    comment.save(
        update_fields=["confirmed_by_human", "confirmed_by", "confirmed_at"]
    )
    return {
        "comment": _comment_brief(comment),
        "gate": build_readiness(change_set),
    }


def submit_review_verdict(ctx, args):
    ctx.require_scope("review:accept")
    ctx.require_role(REVIEWER_ROLES)
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    verdict = str(args.get("verdict") or "").strip()
    if verdict not in HUMAN_VERDICTS:
        raise ApiError(
            400, "INVALID_PARAM", "verdict 只能是 approve/request_changes/comment"
        )
    try:
        refresh_change_set(change_set)
    except ApiError:
        pass
    head8 = change_set.head_sha[:8]
    expected = f"{verdict.upper()} {change_set.id} {head8}"
    actual = str(args.get("confirm") or "").strip()
    if actual != expected:
        raise ApiError(
            400,
            "CONFIRM_MISMATCH",
            "评审结论需要 confirm 精确回显目标",
            {"expected": expected},
        )
    if verdict == "approve" and not change_set.ai_runs.filter(
        status=AIReviewRun.STATUS_DONE, head_sha=change_set.head_sha
    ).exists():
        raise ApiError(
            409,
            "REVIEW_ROUND_REQUIRED",
            "当前 head 还没有完成的评审轮次，不能直接通过",
        )
    review = submit_review(
        change_set,
        ctx.user,
        ctx.role,
        verdict,
        str(args.get("summary") or "")[:4000],
    )
    change_set.refresh_from_db()
    return {
        "review": {
            "id": review.id,
            "verdict": review.verdict,
            "verdict_label": review.get_verdict_display(),
            "head_sha": review.head_sha,
            "summary": review.summary,
        },
        "status": change_set.status,
        "status_label": change_set.get_status_display(),
        "gate": build_readiness(change_set),
        "next_actions": ["需求单提交验收", "需求单验收通过"],
    }


def wait_review_update(ctx, args):
    change_set = _get_change_set(ctx, args.get("change_set_id"))
    try:
        after_round = int(args.get("after_round") or 0)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "after_round 不合法")
    try:
        timeout = int(args.get("timeout_s") or 20)
    except (TypeError, ValueError):
        timeout = 20
    timeout = max(1, min(timeout, 25))
    initial_head = change_set.head_sha
    deadline = time.monotonic() + timeout

    while True:
        change_set.refresh_from_db(fields=["head_sha", "status"])
        latest = change_set.ai_runs.order_by("-id").first()
        round_no = latest.round_no if latest else 0
        head_changed = change_set.head_sha != initial_head
        if latest and round_no > after_round:
            return {
                "status": "changed",
                "reason": "new_round",
                "latest": _round_brief(latest),
                "head_changed": head_changed,
                "head_sha": change_set.head_sha,
            }
        if head_changed:
            return {
                "status": "changed",
                "reason": "head_changed",
                "latest": _round_brief(latest) if latest else None,
                "head_changed": True,
                "head_sha": change_set.head_sha,
            }
        if change_set.status in (
            ChangeSet.STATUS_MERGED,
            ChangeSet.STATUS_ABANDONED,
        ):
            return {
                "status": "closed",
                "reason": change_set.status,
                "head_sha": change_set.head_sha,
            }
        if time.monotonic() >= deadline:
            return {
                "status": "pending",
                "next_cursor": round_no,
                "head_sha": change_set.head_sha,
            }
        time.sleep(POLL_SECONDS)


# ---------------------------------------------------------------------------
# 元数据
# ---------------------------------------------------------------------------

_CSID = {"type": "integer", "description": "变更集 ID"}
_HEAD = {"type": "string", "description": "当前 head_sha，提交时必须与变更集一致"}

TOOLS = [
    {
        "name": "list_change_sets",
        "title": "查询变更集",
        "description": "按需求单、分支、状态筛选当前团队的变更集。",
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "story_id": {"type": "integer"},
                "branch": {"type": "string"},
                "status": {"type": "string"},
                "open": {"type": "boolean"},
                "limit": {"type": "integer", "description": "默认 20，最大 50"},
            },
        },
        "handler": list_change_sets,
    },
    {
        "name": "create_change_set",
        "title": "创建变更集",
        "description": (
            "按需求单创建或刷新变更集。即使变更集已存在也可以调用：会刷新 head。"
            "默认不改需求单状态；需要提前提交验收时显式传 "
            "advance_to_pending_accept=true。"
        ),
        "scope": "review:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "story_id": {
                    "type": "integer",
                    "description": "需求单 ID，必须已绑定项目与开发分支",
                },
                "advance_to_pending_accept": {
                    "type": "boolean",
                    "description": "默认 false；true 时同时把需求单推到待验收",
                },
                "assignee_id": {
                    "type": "integer",
                    "description": "可选：评审对接人，须为管理员/验收负责人",
                },
            },
            "required": ["story_id"],
        },
        "handler": create_change_set,
    },
    {
        "name": "get_change_set",
        "title": "读取变更集",
        "description": (
            "读取 head、统计、需求单、历史轮次、意见与门禁。"
            "返回的 head_sha 是提交轮次时的乐观锁。"
        ),
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"change_set_id": _CSID},
            "required": ["change_set_id"],
        },
        "handler": get_change_set,
    },
    {
        "name": "get_change_set_diff",
        "title": "读取 diff",
        "description": (
            "读取本次变更的文件与 patch；可用 path 只看单个文件，"
            "总长度有上限，超限返回 truncated。"
        ),
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "path": {"type": "string"},
                "max_chars": {"type": "integer", "description": "默认 35000"},
            },
            "required": ["change_set_id"],
        },
        "handler": get_change_set_diff,
    },
    {
        "name": "list_change_set_commits",
        "title": "读取变更集提交清单",
        "description": (
            "按时间正序列出本次变更集内的提交及各自文件数/增删行。"
            "评审没有本地仓库时，用它确认每次迭代提交了什么。"
        ),
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"change_set_id": _CSID},
            "required": ["change_set_id"],
        },
        "handler": list_change_set_commits,
    },
    {
        "name": "get_commit_diff",
        "title": "读取单个提交 diff",
        "description": (
            "读取变更集内某一个提交的文件与 patch；可用 path 只看单文件。"
            "提交必须属于当前变更集范围，不能拿任意 sha。"
        ),
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "sha": {"type": "string", "description": "完整或前 7 位以上 sha"},
                "path": {"type": "string"},
                "max_chars": {"type": "integer", "description": "默认 35000"},
            },
            "required": ["change_set_id", "sha"],
        },
        "handler": get_commit_diff,
    },
    {
        "name": "read_repo_file",
        "title": "读取文件片段",
        "description": "读取 head 版本文件片段，单次最多 200 行；敏感路径拒绝。",
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "path": {"type": "string"},
                "start": {"type": "integer", "description": "从 1 开始"},
                "end": {"type": "integer"},
            },
            "required": ["change_set_id", "path"],
        },
        "handler": read_repo_file,
    },
    {
        "name": "search_repo_code",
        "title": "搜索代码",
        "description": "在 head 代码里按扩展正则搜索，单次最多 20 条。",
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "pattern": {"type": "string"},
                "glob": {"type": "string", "description": "可选路径过滤"},
            },
            "required": ["change_set_id", "pattern"],
        },
        "handler": search_repo_code,
    },
    {
        "name": "list_review_rounds",
        "title": "读取评审轮次",
        "description": "读取变更集的全部 AI 轮次，含结论、统计与来源。",
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"change_set_id": _CSID},
            "required": ["change_set_id"],
        },
        "handler": list_review_rounds,
    },
    {
        "name": "get_review_gate",
        "title": "读取评审门禁",
        "description": "返回 ready、未解决意见与缺项，用于判断能否下通过结论。",
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"change_set_id": _CSID},
            "required": ["change_set_id"],
        },
        "handler": get_review_gate,
    },
    {
        "name": "wait_review_update",
        "title": "等待评审更新",
        "description": "长轮询新轮次或 head 变化，单次最长 25 秒，超时返回 pending。",
        "scope": "review:read",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "after_round": {"type": "integer", "description": "已知的最大轮次"},
                "timeout_s": {"type": "integer", "description": "默认 20，最大 25"},
            },
            "required": ["change_set_id"],
        },
        "handler": wait_review_update,
    },
    {
        "name": "sync_change_set",
        "title": "刷新变更集",
        "description": "从镜像仓库拉取最新 head 与统计，head 变化后旧轮次自动过期。",
        "scope": "review:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {"change_set_id": _CSID},
            "required": ["change_set_id"],
        },
        "handler": sync_change_set,
    },
    {
        "name": "submit_review_round",
        "title": "提交评审轮次",
        "description": (
            "提交一轮结论与行级意见。必须带 head_sha 与 idempotency_key；"
            "文件必须在本次变更内。verdict=clean 不能带意见。"
            "默认同时把需求单推进到待验收，失败只返回 warnings。"
        ),
        "scope": "review:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "head_sha": _HEAD,
                "verdict": {
                    "type": "string",
                    "description": "clean/issues_found/insufficient_info",
                },
                "summary": {"type": "string"},
                "focus": {"type": "string"},
                "comments": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "file_path": {"type": "string"},
                            "line_no": {"type": "integer"},
                            "side": {"type": "string"},
                            "severity": {"type": "string"},
                            "body": {"type": "string"},
                            "confidence": {"type": "string"},
                            "carried_from": {"type": "integer"},
                        },
                    },
                },
                "fixed_previous": {"type": "array", "items": {"type": "integer"}},
                "checked_scope": {"type": "object"},
                "not_covered": {"type": "array", "items": {"type": "string"}},
                "advance_story": {
                    "type": "boolean",
                    "description": "默认 true：提交轮次时把需求单推进到待验收；false 只评审不改状态",
                },
                "idempotency_key": {"type": "string"},
            },
            "required": [
                "change_set_id",
                "head_sha",
                "verdict",
                "idempotency_key",
            ],
        },
        "handler": submit_review_round,
    },
    {
        "name": "reply_review_comment",
        "title": "回复意见",
        "description": "回复某条评审意见，沿用父意见的文件与行定位。",
        "scope": "review:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "parent_id": {"type": "integer"},
                "body": {"type": "string"},
            },
            "required": ["change_set_id", "parent_id", "body"],
        },
        "handler": reply_review_comment,
    },
    {
        "name": "resolve_review_comment",
        "title": "解决意见",
        "description": "把一条意见标记为已解决，门禁会实时刷新。",
        "scope": "review:write",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "comment_id": {"type": "integer"},
            },
            "required": ["change_set_id", "comment_id"],
        },
        "handler": resolve_review_comment,
    },
    {
        "name": "confirm_review_comment",
        "title": "确认 P0",
        "description": (
            "确认 AI 的 P0 意见，使其进入硬门禁。仅管理员/验收负责人可执行。"
        ),
        "scope": "review:accept",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "comment_id": {"type": "integer"},
            },
            "required": ["change_set_id", "comment_id"],
        },
        "handler": confirm_review_comment,
    },
    {
        "name": "submit_review_verdict",
        "title": "下评审结论",
        "description": (
            "通过/要求修改/仅评论。仅管理员/验收负责人可执行；"
            "必须带 confirm=\"APPROVE|REQUEST_CHANGES|COMMENT <变更集ID> <head前8位>\"。"
            "通过前要求当前 head 已有完成的评审轮次。"
        ),
        "scope": "review:accept",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "change_set_id": _CSID,
                "verdict": {
                    "type": "string",
                    "description": "approve/request_changes/comment",
                },
                "summary": {"type": "string"},
                "confirm": {"type": "string"},
            },
            "required": ["change_set_id", "verdict", "confirm"],
        },
        "handler": submit_review_verdict,
    },
]

TOOL_BY_NAME = {item["name"]: item for item in TOOLS}
