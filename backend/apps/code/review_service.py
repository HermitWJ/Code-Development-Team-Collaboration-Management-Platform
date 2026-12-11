"""评审域服务：变更集的创建/刷新、人工评审、行级意见与发布门禁。

三条边界：
1. 变更集是平台内建对象，由「项目 + 开发分支 + 基线」确定，不依赖 GitHub PR；
2. patch 文本实时从镜像仓库读取，数据库只存定位（file_path + line_no + side）；
3. 门禁只读平台自己的评审数据，不在需求单详情里触发网络拉取。
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.code import git_ops
from apps.code.models import ChangeSet, CodeReview, ReviewComment
from apps.common.exceptions import ApiError
from apps.common.permissions import MANAGER_ROLES, REVIEWER_ROLES
from apps.notifications.events import (
    EVENT_CHANGE_SET_ASSIGNED,
    EVENT_CHANGE_SET_REVIEWED,
    EVENT_COMMENT_REPLY,
)
from apps.notifications.services import notify
from apps.stories.models import Story
from apps.teams.models import TeamMember

VERDICTS = {choice[0] for choice in CodeReview.VERDICT_CHOICES}
SEVERITIES = {choice[0] for choice in ReviewComment.SEVERITY_CHOICES}
SIDES = {choice[0] for choice in ReviewComment.SIDE_CHOICES}


def _repo(project, block=False):
    repo = git_ops.mirror_if_ready(project, block=block)
    if repo is None:
        raise ApiError(
            400,
            "REPO_NOT_READY",
            "项目镜像仓库还不可用，请先在「代码工程 / 需求单分支」同步一次",
        )
    return repo


def _branch_state(repo, project, branch_name):
    """返回 (head_sha, fork_point_sha, files, merge_state)。分支不存在时报错。"""
    head = git_ops.rev_parse(repo, branch_name)
    if not head:
        raise ApiError(
            400, "BRANCH_NOT_FOUND", f"镜像仓库里找不到分支 {branch_name}"
        )
    base_branch = project.main_branch or "main"
    fork = git_ops.merge_base(repo, base_branch, branch_name) or head
    files = git_ops.range_files(repo, fork, head)
    merged_count, pending_count, merged = git_ops.merge_progress(
        repo, base_branch, head, fork
    )
    return head, fork, files, {
        "merged": merged,
        "merged_count": merged_count,
        "pending_count": pending_count,
    }


def _apply_snapshot(change_set, head, fork, files, merge_state=None):
    """把仓库现状写回变更集；合入基线由 Git 判定，不依赖人工标记。"""
    previous_head = change_set.head_sha
    change_set.head_sha = head
    change_set.fork_point_sha = fork
    change_set.additions = sum(item["additions"] for item in files)
    change_set.deletions = sum(item["deletions"] for item in files)
    change_set.files_changed = len(files)
    if (
        previous_head
        and previous_head != head
        and change_set.status
        in (
            ChangeSet.STATUS_APPROVED,
            ChangeSet.STATUS_CHANGES_REQUESTED,
            ChangeSet.STATUS_MERGED,
        )
    ):
        change_set.status = ChangeSet.STATUS_IN_REVIEW
    if merge_state is not None:
        merged = merge_state.get("merged", False)
        if merged:
            if change_set.merged_at is None:
                change_set.merged_at = timezone.now()
            if change_set.status == ChangeSet.STATUS_APPROVED:
                change_set.status = ChangeSet.STATUS_MERGED
        else:
            change_set.merged_at = None
            if change_set.status == ChangeSet.STATUS_MERGED:
                # 之前被人工/历史数据标成已合并，但基线里没有这些提交：回退
                change_set.status = (
                    ChangeSet.STATUS_APPROVED
                    if change_set.reviews.filter(
                        verdict=CodeReview.VERDICT_APPROVE,
                        head_sha=head,
                    ).exists()
                    else ChangeSet.STATUS_IN_REVIEW
                )
        change_set.merge_state = merge_state
    change_set.save()
    if (
        previous_head
        and previous_head != head
        and change_set.assignee_id
    ):
        notify(
            change_set.assignee,
            EVENT_CHANGE_SET_ASSIGNED,
            title=f"{change_set.branch_name} 有新提交，待你重新评审",
            body=change_set.title,
            url=(
                f"/teams/{change_set.project.team_id}/reviews/"
                f"{change_set.id}"
            ),
            dedupe_key=f"change-set-head:{change_set.id}:{head}",
        )
    if previous_head and previous_head != head:
        # 汇总面板随 head 立即刷新；是否自动复评由 AI_REVIEW_AUTO_REFRESH 决定。
        # 这里吞掉一切异常：同步流程不能因为 AI 不可用而失败。
        from apps.ai_review.service import enqueue_refresh

        enqueue_refresh(change_set)


def _resolve_story(team, project, branch_name, story_id):
    if story_id:
        story = Story.objects.filter(
            id=story_id, team=team, is_deleted=False
        ).first()
        if story is None:
            raise ApiError(404, "STORY_NOT_FOUND", "需求单不存在")
        return story
    return (
        Story.objects.filter(
            team=team,
            project=project,
            branch_name=branch_name,
            is_deleted=False,
        )
        .exclude(status__in=[Story.STATUS_RELEASED, Story.STATUS_CANCELLED])
        .order_by("-no_seq")
        .first()
    )


@transaction.atomic
def create_or_refresh_change_set(
    team,
    project,
    branch_name,
    actor,
    story_id=None,
    assignee_id=None,
    block=True,
):
    """创建变更集；同一分支已有未结束的变更集时原地刷新，不重复建单。"""
    branch = git_ops.validate_branch(branch_name)
    repo = _repo(project, block=block)
    head, fork, files, merge_state = _branch_state(repo, project, branch)
    story = _resolve_story(team, project, branch, story_id)

    open_sets = ChangeSet.objects.filter(
        project=project,
        branch_name=branch,
        status__in=ChangeSet.OPEN_STATUSES,
    ).order_by("-id")
    # 需求单重新进入待验收但 head 没变时，复用已通过的评审单，不重复建单
    same_head = None
    if story is not None:
        same_head = (
            ChangeSet.objects.filter(
                project=project,
                branch_name=branch,
                story=story,
                head_sha=head,
            )
            .exclude(status=ChangeSet.STATUS_ABANDONED)
            .order_by("-id")
            .first()
        )
    # 同一分支只复用「同一个需求单」或「尚未绑定需求单」的变更集；
    # 属于别的需求单时新建一条，避免把别人的评审信息挂到当前需求上。
    if same_head is not None:
        change_set = same_head
    elif story is not None:
        change_set = open_sets.filter(story=story).first()
        if change_set is None:
            change_set = open_sets.filter(story__isnull=True).first()
    else:
        change_set = open_sets.first()
    previous_assignee_id = change_set.assignee_id if change_set else None
    if change_set is None:
        change_set = ChangeSet.objects.create(
            project=project,
            story=story,
            branch_name=branch,
            base_branch=project.main_branch or "main",
            head_sha=head,
            fork_point_sha=fork,
            title=(story.title if story else branch)[:255],
            creator=actor,
            assignee_id=assignee_id or None,
            status=ChangeSet.STATUS_IN_REVIEW,
        )
    else:
        # 需求单信息以 Story 为准：关联与标题都跟着刷新，避免列表里显示旧单
        if story is not None:
            change_set.story = story
            change_set.title = story.title[:255]
        elif not change_set.title:
            change_set.title = branch[:255]
        if assignee_id is not None:
            change_set.assignee_id = assignee_id
    _apply_snapshot(change_set, head, fork, files, merge_state)
    if (
        change_set.assignee_id
        and change_set.assignee_id != actor.id
        and change_set.assignee_id != previous_assignee_id
    ):
        notify(
            change_set.assignee,
            EVENT_CHANGE_SET_ASSIGNED,
            title=f"你被指派评审 {change_set.branch_name}",
            body=change_set.title,
            url=f"/teams/{team.id}/reviews/{change_set.id}",
            dedupe_key=(
                f"change-set-assigned:{change_set.id}:"
                f"{change_set.assignee_id}:{change_set.head_sha}"
            ),
        )
    return change_set


def refresh_change_set(change_set):
    """评审详情页打开时刷新一次：head 与统计对齐镜像仓库的最新状态。"""
    repo = _repo(change_set.project)
    head, fork, files, merge_state = _branch_state(
        repo, change_set.project, change_set.branch_name
    )
    _apply_snapshot(change_set, head, fork, files, merge_state)
    return change_set


def build_readiness(change_set, reviewer_ids=None):
    """变更集就绪度：只读数据库，门禁与列表页都会调用。

    ready 由两条硬门禁决定：当前 head 上有「评审角色」的通过结论且当前轮次
    不是「要求修改」，并且没有未解决的评审意见（P0/P1/P2 任意级别）。
    """
    if reviewer_ids is None:
        reviewer_ids = set(
            TeamMember.objects.filter(
                team_id=change_set.project.team_id,
                role__in=REVIEWER_ROLES,
            ).values_list("user_id", flat=True)
        )
    comments = list(change_set.comments.all())
    reviews = list(change_set.reviews.all())
    approved_at_head = any(
        review.verdict == CodeReview.VERDICT_APPROVE
        and review.head_sha
        and review.head_sha == change_set.head_sha
        and review.reviewer_id in reviewer_ids
        for review in reviews
    )
    # 只有「会挡住验收」的意见才阻断：人工意见一律阻断；AI 意见只有
    # 「P0 且人工确认」才阻断——AI 只给建议，不该事实上有否决权。
    open_comments = [row for row in comments if _blocks_release(row)]
    ai_waiting = [
        row
        for row in comments
        if row.is_ai
        and row.parent_id is None
        and not row.resolved
        and not row.confirmed_by_human
    ]
    latest = reviews[0] if reviews else None
    changes_requested = change_set.status == ChangeSet.STATUS_CHANGES_REQUESTED

    review_ok = approved_at_head and not changes_requested
    comments_ok = not open_comments
    ai_latest = (
        change_set.ai_runs.filter(status="done").order_by("-id").first()
        if change_set.pk
        else None
    )
    ai_ok = ai_latest is not None and ai_latest.head_sha == change_set.head_sha
    items = [
        {
            "key": "review",
            "label": "评审角色已通过，且当前轮次不是「要求修改」",
            "level": "hard",
            "ok": review_ok,
            "skipped": False,
            "detail": (
                ""
                if review_ok
                else (
                    "当前轮次结论为「要求修改」，需要重新评审通过"
                    if changes_requested
                    else "当前 head 还没有评审角色的通过结论，或 head 已更新需要重新评审"
                )
            ),
        },
        {
            "key": "comments",
            "label": "没有未解决的评审意见",
            "level": "hard",
            "ok": comments_ok,
            "skipped": False,
            "detail": (
                ""
                if comments_ok
                else f"{len(open_comments)} 条意见未解决，例如 "
                f"{open_comments[0].file_path}:{open_comments[0].line_no}"
                + (
                    f"；另有 {len(ai_waiting)} 条 AI 建议待人工确认（不阻断）"
                    if ai_waiting
                    else ""
                )
            ),
        },
        {
            "key": "story",
            "label": "已关联需求单",
            "level": "soft",
            "ok": change_set.story_id is not None,
            "skipped": False,
            "detail": "" if change_set.story_id else "未关联需求单，验收时无法对照需求",
        },
        {
            "key": "ai",
            "label": "AI 评审已执行，且结论对应当前 head",
            "level": "soft",
            "ok": ai_ok,
            "skipped": False,
            "detail": (
                ""
                if ai_ok
                else "还没有当前 head 的 AI 评审结论，建议先跑一次再验收"
            ),
        },
        {
            "key": "ci",
            "label": "CI 状态为绿",
            "level": "soft",
            "ok": False,
            "skipped": True,
            "detail": "本期未接入 CI 状态（M5），不参与判定",
        },
    ]
    return {
        "ready": bool(review_ok and comments_ok),
        "approved_at_head": approved_at_head,
        "changes_requested": changes_requested,
        "merged_into_base": change_set.merged_at is not None,
        "open_comments": len(open_comments),
        "comments": [
            {
                "id": row.id,
                "file_path": row.file_path,
                "line_no": row.line_no,
                "severity": row.severity,
                "body": row.body,
            }
            for row in open_comments[:3]
        ],
        "latest_verdict": latest.verdict if latest else "",
        "latest_verdict_label": (
            latest.get_verdict_display() if latest else ""
        ),
        "items": items,
        "missing": [
            item["label"]
            for item in items
            if item["level"] == "hard" and not item["ok"]
        ],
    }


@transaction.atomic
def submit_review(change_set, reviewer, role, verdict, summary):
    """提交一轮评审结论；通过前必须没有未解决的阻断意见。"""
    if verdict not in VERDICTS:
        raise ApiError(400, "INVALID_PARAM", "评审结论不合法")
    if (
        verdict in (
            CodeReview.VERDICT_APPROVE,
            CodeReview.VERDICT_REQUEST_CHANGES,
        )
        and role not in REVIEWER_ROLES
    ):
        raise ApiError(
            403,
            "REVIEWER_ROLE_REQUIRED",
            "只有团队管理员或验收负责人可以下评审结论",
        )
    if change_set.status in (
        ChangeSet.STATUS_MERGED,
        ChangeSet.STATUS_ABANDONED,
    ):
        raise ApiError(409, "CHANGE_SET_CLOSED", "该变更集已结束，不能再评审")
    if verdict == CodeReview.VERDICT_APPROVE and reviewer.id == change_set.creator_id:
        # 自审回避：团队里还有别的可评审人时必须交给对方；
        # 只有自己是唯一评审人（常见于小团队/单人管理员）时才允许自审，
        # 否则流程会死锁——没有人有资格点通过。
        others = list(
            TeamMember.objects.filter(
                team_id=change_set.project.team_id,
                role__in=REVIEWER_ROLES,
                user__is_active=True,
            )
            .exclude(user_id=reviewer.id)
            .select_related("user")[:3]
        )
        if others:
            names = [
                row.user.get_full_name() or row.user.username for row in others
            ]
            raise ApiError(
                403,
                "SELF_APPROVE_NOT_ALLOWED",
                "不能给自己的变更集下「通过」结论，请让 "
                + "、".join(names)
                + " 处理",
                {"reviewers": names},
            )
        # 唯一评审人：允许自审，评审记录可通过 reviewer==creator 识别

    # 评审前对齐一次仓库；拉不动就用库里的 head，不阻塞人工流程
    try:
        refresh_change_set(change_set)
    except ApiError:
        pass

    if verdict == CodeReview.VERDICT_APPROVE:
        readiness = build_readiness(change_set)
        if readiness["open_comments"]:
            raise ApiError(
                409,
                "CODE_REVIEW_BLOCKED",
                "还有未解决的评审意见，不能通过",
                {"comments": readiness["comments"]},
            )

    review = CodeReview.objects.create(
        change_set=change_set,
        reviewer=reviewer,
        verdict=verdict,
        summary=(summary or "").strip(),
        head_sha=change_set.head_sha,
    )
    # 本轮提交前产生的意见（含回复）归入这一轮，评论记录可按轮次回看
    ReviewComment.objects.filter(
        change_set=change_set, review__isnull=True
    ).update(review=review)
    if verdict == CodeReview.VERDICT_APPROVE:
        change_set.status = ChangeSet.STATUS_APPROVED
        change_set.reviewed_at = timezone.now()
    elif verdict == CodeReview.VERDICT_REQUEST_CHANGES:
        change_set.status = ChangeSet.STATUS_CHANGES_REQUESTED
        change_set.reviewed_at = timezone.now()
    else:
        change_set.reviewed_at = timezone.now()
    change_set.save(update_fields=["status", "reviewed_at", "updated_at"])
    if verdict == CodeReview.VERDICT_APPROVE:
        # 人工通过即关单：取消排队/运行中的 AI 轮次，避免通过后 AICR 继续跑
        try:
            from apps.ai_review.service import cancel_for_approval

            cancel_for_approval(change_set)
        except Exception:  # noqa: BLE001 - 取消失败不能影响人工通过
            pass
    if change_set.creator_id != reviewer.id:
        notify(
            change_set.creator,
            EVENT_CHANGE_SET_REVIEWED,
            title=(
                f"{change_set.branch_name} 评审结论："
                f"{review.get_verdict_display()}"
            ),
            body=review.summary,
            url=f"/teams/{change_set.project.team_id}/reviews/{change_set.id}",
            dedupe_key=f"change-set-reviewed:{change_set.id}:{review.id}",
        )
    return review


@transaction.atomic
def add_comment(change_set, author, data):
    body = (data.get("body") or "").strip()
    if not body:
        raise ApiError(400, "INVALID_PARAM", "意见内容不能为空")
    file_path = (data.get("file_path") or "").strip()
    severity = data.get("severity") or ReviewComment.SEVERITY_P2
    if severity not in SEVERITIES:
        raise ApiError(400, "INVALID_PARAM", "严重级别不合法")
    side = data.get("side") or ReviewComment.SIDE_NEW
    if side not in SIDES:
        raise ApiError(400, "INVALID_PARAM", "diff 侧不合法")
    line_no = data.get("line_no") or 0
    try:
        line_no = max(int(line_no), 0)
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_PARAM", "行号不合法")

    parent = None
    parent_id = data.get("parent_id")
    if parent_id:
        parent = ReviewComment.objects.filter(
            id=parent_id, change_set=change_set
        ).first()
        if parent is None:
            raise ApiError(400, "INVALID_PARAM", "回复的意见不存在")
        # 回复只挂一层，沿用主意见的定位与轮次
        if parent.parent_id:
            parent = parent.parent
        file_path = parent.file_path
        line_no = parent.line_no
        side = parent.side
        severity = parent.severity
    else:
        if not file_path:
            raise ApiError(400, "INVALID_PARAM", "请指定文件")
        # 行号必须落在本次变更涉及的文件里；镜像不可用时不拦人工意见
        paths = None
        try:
            repo = git_ops.mirror_if_ready(change_set.project)
            if (
                repo is not None
                and change_set.fork_point_sha
                and change_set.head_sha
            ):
                paths = {
                    item["path"]
                    for item in git_ops.range_files(
                        repo, change_set.fork_point_sha, change_set.head_sha
                    )
                }
        except (ApiError, OSError):
            paths = None
        if paths is not None and file_path not in paths:
            raise ApiError(400, "INVALID_PARAM", "该文件不在本次变更范围内")

    comment = ReviewComment.objects.create(
        change_set=change_set,
        parent=parent,
        review=parent.review if parent else None,
        file_path=file_path[:512],
        line_no=line_no,
        side=side,
        body=body,
        severity=severity,
        author=author,
    )
    # 回复同步提醒被回复的人，避免开发者回复后评审人完全不知道
    if parent is not None and parent.author_id and parent.author_id != author.id:
        notify(
            parent.author,
            EVENT_COMMENT_REPLY,
            title=f"{change_set.branch_name} 有新的回复",
            body=body[:200],
            url=(
                f"/teams/{change_set.project.team_id}/reviews/"
                f"{change_set.id}"
            ),
            dedupe_key=f"comment-reply:{comment.id}",
        )
    return comment


@transaction.atomic
def update_comment(comment, user, role, data):
    was_resolved = comment.resolved
    if "resolved" in data:
        comment.resolved = bool(data["resolved"])
        comment.resolved_by = user if comment.resolved else None
        comment.resolved_at = timezone.now() if comment.resolved else None
    if "body" in data or "severity" in data:
        if comment.author_id != user.id and role not in MANAGER_ROLES:
            raise ApiError(403, "ROLE_NOT_ALLOWED", "只能编辑自己提的意见")
        if "body" in data:
            body = (data["body"] or "").strip()
            if not body:
                raise ApiError(400, "INVALID_PARAM", "意见内容不能为空")
            comment.body = body
        if "severity" in data:
            if data["severity"] not in SEVERITIES:
                raise ApiError(400, "INVALID_PARAM", "严重级别不合法")
            comment.severity = data["severity"]
    comment.save()

    # 最后一条意见被解决 → 球权回到评审方，提醒他继续评审
    if (
        comment.resolved
        and not was_resolved
        and comment.parent_id is None
        and comment.change_set.status == ChangeSet.STATUS_IN_REVIEW
    ):
        change_set = comment.change_set
        remaining = ReviewComment.objects.filter(
            change_set=change_set,
            parent__isnull=True,
            resolved=False,
        ).count()
        if remaining == 0:
            if change_set.assignee_id:
                recipients = [change_set.assignee]
            else:
                recipients = [
                    member.user
                    for member in TeamMember.objects.filter(
                        team_id=change_set.project.team_id,
                        role__in=REVIEWER_ROLES,
                    )
                    .exclude(user_id=user.id)
                    .select_related("user")
                ]
            for recipient in recipients:
                notify(
                    recipient,
                    EVENT_CHANGE_SET_ASSIGNED,
                    title=f"{change_set.branch_name} 的意见已全部解决，待你评审",
                    body=change_set.title,
                    url=(
                        f"/teams/{change_set.project.team_id}/reviews/"
                        f"{change_set.id}"
                    ),
                    dedupe_key=(
                        f"change-set-ready:{change_set.id}:"
                        f"{change_set.head_sha}"
                    ),
                )
    return comment


def gate_for_story(story):
    """需求单发布门禁：汇总该需求下所有未废弃变更集的就绪度。"""
    rows = list(
        ChangeSet.objects.filter(story=story)
        .exclude(status=ChangeSet.STATUS_ABANDONED)
        .select_related("project", "story", "creator", "assignee")
        .prefetch_related("reviews", "comments")
        .order_by("id")
    )
    if not rows:
        return {
            "passed": False,
            "has_change_sets": False,
            "change_sets": [],
            "items": [
                {
                    "key": "change_set",
                    "label": "至少关联一个代码变更集",
                    "level": "hard",
                    "ok": False,
                    "skipped": False,
                    "detail": "这条需求还没有关联任何代码变更，请先创建变更集并完成评审",
                },
                {
                    "key": "ai",
                    "label": "AI 评审已执行",
                    "level": "soft",
                    "ok": False,
                    "skipped": True,
                    "detail": "本期未接入 AI 评审（M2），不参与判定",
                },
            ],
            "summary": {"total": 0, "ready": 0, "open_comments": 0},
        }

    reviewer_ids = set(
        TeamMember.objects.filter(
            team_id=story.team_id,
            role__in=REVIEWER_ROLES,
        ).values_list("user_id", flat=True)
    )
    details = []
    total_comments = 0
    all_ready = True
    for row in rows:
        readiness = build_readiness(row, reviewer_ids=reviewer_ids)
        total_comments += readiness["open_comments"]
        if not readiness["ready"]:
            all_ready = False
        details.append(
            {
                "id": row.id,
                "branch_name": row.branch_name,
                "base_branch": row.base_branch,
                "status": row.status,
                "status_label": row.get_status_display(),
                "head_short_sha": row.head_sha[:8] if row.head_sha else "",
                "additions": row.additions,
                "deletions": row.deletions,
                "files_changed": row.files_changed,
                "ready": readiness["ready"],
                "open_comments": readiness["open_comments"],
                "merged_into_base": row.merged_at is not None,
                "missing": readiness["missing"],
            }
        )

    return {
        "passed": bool(all_ready and total_comments == 0),
        "has_change_sets": True,
        "items": [
            {
                "key": "review",
                "label": "关联的变更集都已通过评审",
                "level": "hard",
                "ok": all_ready,
                "skipped": False,
                "detail": (
                    ""
                    if all_ready
                    else "；".join(
                        f"{row['branch_name']}：{'、'.join(row['missing'])}"
                        for row in details
                        if not row["ready"]
                    )
                ),
            },
            {
                "key": "comments",
                "label": "没有未解决的评审意见",
                "level": "hard",
                "ok": total_comments == 0,
                "skipped": False,
                "detail": (
                    ""
                    if total_comments == 0
                    else f"共 {total_comments} 条意见未解决"
                ),
            },
            {
                "key": "ai",
                "label": "AI 评审已执行",
                "level": "soft",
                "ok": False,
                "skipped": True,
                "detail": "本期未接入 AI 评审（M2），不参与判定",
            },
        ],
        "change_sets": details,
        "summary": {
            "total": len(details),
            "ready": sum(1 for row in details if row["ready"]),
            "open_comments": total_comments,
        },
    }


def release_gate_error(story):
    """发布前校验：没有评审通过的变更集一律拦截，不允许带风险绕过。"""
    gate = gate_for_story(story)
    if gate["passed"]:
        return None
    raise ApiError(
        409,
        "CODE_REVIEW_GATE",
        "代码评审还没通过，不能发布",
        {
            "items": [
                item
                for item in gate["items"]
                if not item["skipped"] and not item["ok"]
            ],
            "change_sets": gate["change_sets"],
        },
    )


def auto_create_review_for_story(story, operator):
    """需求单进入待验收时，按它绑定的分支自动建一条评审单。

    仓库不可达时静默跳过（状态流转不应被评审单创建拖垮），评审角色仍会收到
    待评审通知，可以进需求单详情手动刷新变更集。
    """
    if not story.project_id or not story.branch_name:
        return None
    project = story.project
    if project is None:
        return None
    assignee_id = None
    if story.assignee_id and TeamMember.objects.filter(
        team_id=story.team_id,
        user_id=story.assignee_id,
        role__in=REVIEWER_ROLES,
    ).exists():
        assignee_id = story.assignee_id
    try:
        return create_or_refresh_change_set(
            project.team,
            project,
            story.branch_name,
            operator,
            story_id=story.id,
            assignee_id=assignee_id,
            block=False,
        )
    except ApiError:
        return None


def notify_review_needed(story, operator):
    """需求单进入待验收时，提醒团队的评审角色来处理。"""
    recipients = (
        TeamMember.objects.filter(
            team_id=story.team_id,
            role__in=REVIEWER_ROLES,
        )
        .exclude(user_id=operator.id)
        .select_related("user")
    )
    for member in recipients:
        notify(
            member.user,
            EVENT_CHANGE_SET_ASSIGNED,
            title=f"{story.story_no} 进入待验收，等待代码评审",
            body=story.title,
            url=f"/teams/{story.team_id}/stories?story={story.id}",
            dedupe_key=f"story-review-needed:{story.id}:{story.version}",
        )


@transaction.atomic
def assign_reviewer(change_set, assignee_id, actor):
    """指派评审对接人：只能是评审角色，且给新对接人发一条待评审通知。"""
    previous_assignee_id = change_set.assignee_id
    if assignee_id:
        member = (
            TeamMember.objects.filter(
                team_id=change_set.project.team_id,
                user_id=assignee_id,
                role__in=REVIEWER_ROLES,
            )
            .select_related("user")
            .first()
        )
        if member is None:
            raise ApiError(
                400,
                "INVALID_PARAM",
                "评审对接人必须是团队管理员或验收负责人",
            )
        change_set.assignee = member.user
    else:
        change_set.assignee = None
    change_set.save(update_fields=["assignee", "updated_at"])
    if (
        change_set.assignee_id
        and change_set.assignee_id != actor.id
        and change_set.assignee_id != previous_assignee_id
    ):
        notify(
            change_set.assignee,
            EVENT_CHANGE_SET_ASSIGNED,
            title=f"你被指派评审 {change_set.branch_name}",
            body=change_set.title,
            url=f"/teams/{change_set.project.team_id}/reviews/{change_set.id}",
            dedupe_key=(
                f"change-set-assigned:{change_set.id}:"
                f"{change_set.assignee_id}:{change_set.head_sha}"
            ),
        )
    return change_set


def _blocks_release(row):
    """谁能挡住验收：人工意见一律阻断；AI 意见只有「P0 且人工确认」才阻断。

    设计取舍：AI 只给建议、不改代码，也不该事实上有否决权；但人工复核
    确认过的 P0 值得进硬门禁，否则 AI 的阻断级判断等于白提。
    """
    if row.parent_id is not None or row.resolved:
        return False
    if not row.is_ai:
        return True
    return bool(
        row.confirmed_by_human
        and row.severity == ReviewComment.SEVERITY_P0
    )


def _unresolved_main_comments(change_set):
    return [
        row for row in change_set.comments.all() if _blocks_release(row)
    ]


def pending_review_inbox(team, user, role):
    """「待我评审」：评审方需要下结论的变更集，按需求单去重。

    球权在评审方时出现：状态是 in_review、当前 head 我还没通过，且没有
    未解决意见。要求修改或有未解决意见时，球权在开发者，不在这里占位。
    """
    if role not in REVIEWER_ROLES:
        return {"count": 0, "items": []}
    rows = list(
        ChangeSet.objects.filter(
            project__team=team,
            status__in=ChangeSet.OPEN_STATUSES,
        )
        .filter(
            Q(assignee=user)
            | Q(
                assignee__isnull=True,
                story__status=Story.STATUS_PENDING_ACCEPT,
            )
        )
        .select_related("story", "project")
        .prefetch_related("reviews", "comments")
        .order_by("-updated_at")
    )
    pending = []
    for change_set in rows:
        if change_set.status == ChangeSet.STATUS_CHANGES_REQUESTED:
            continue
        unresolved = _unresolved_main_comments(change_set)
        reason = "等待评审结论"
        if unresolved:
            # 有未解决意见时球权在开发者；只有出现回复才重新进入评审方视野
            unresolved_ids = {row.id for row in unresolved}
            has_reply = any(
                row.parent_id in unresolved_ids
                for row in change_set.comments.all()
            )
            if not has_reply:
                continue
            reason = "有新的回复待查看"
        # 我已在当前 head 给出通过结论的，不再计入待办
        if any(
            review.reviewer_id == user.id
            and review.verdict == CodeReview.VERDICT_APPROVE
            and review.head_sha == change_set.head_sha
            for review in change_set.reviews.all()
        ):
            continue
        pending.append(change_set)
        change_set.inbox_reason = reason
        change_set.inbox_open_comments = len(unresolved)

    story_keys = {
        f"story-{row.story_id}" if row.story_id else f"change-set-{row.id}"
        for row in pending
    }
    items = [
        {
            "change_set_id": row.id,
            "story_id": row.story_id,
            "story_no": row.story.story_no if row.story_id else "",
            "title": row.story.title if row.story_id else row.title,
            "branch_name": row.branch_name,
            "status": row.status,
            "status_label": row.get_status_display(),
            "open_comments": row.inbox_open_comments,
            "reason": row.inbox_reason,
            "url": f"/teams/{team.id}/reviews/{row.id}",
        }
        for row in pending[:20]
    ]
    return {"count": len(story_keys), "items": items}


def pending_action_inbox(team, user, role):
    """「待我处理」：被评审方需要响应的变更集，按需求单去重。

    触发条件：评审结论为「要求修改」，或有未解决的主意见。解决完意见 /
    有新 commit 后，变更集回到评审方的「待我评审」。
    """
    rows = list(
        ChangeSet.objects.filter(
            project__team=team,
            status__in=ChangeSet.OPEN_STATUSES,
        )
        .filter(Q(creator=user) | Q(story__assignee=user))
        .select_related("story", "project")
        .prefetch_related("comments")
        .order_by("-updated_at")
    )
    pending = []
    items = []
    for change_set in rows:
        all_comments = list(change_set.comments.all())
        unresolved = [
            row
            for row in all_comments
            if row.parent_id is None and not row.resolved
        ]
        needs_changes = change_set.status == ChangeSet.STATUS_CHANGES_REQUESTED
        reviewer_replied = any(
            row.parent_id is not None and row.author_id != change_set.creator_id
            for row in all_comments
        )
        if not needs_changes and not unresolved and not reviewer_replied:
            continue
        reasons = []
        if needs_changes:
            reasons.append("评审要求修改")
        if unresolved:
            reasons.append(f"{len(unresolved)} 条意见待处理")
        if reviewer_replied:
            reasons.append("评审人已回复")
        pending.append(change_set)
        items.append(
            {
                "change_set_id": change_set.id,
                "story_id": change_set.story_id,
                "story_no": (
                    change_set.story.story_no if change_set.story_id else ""
                ),
                "title": (
                    change_set.story.title
                    if change_set.story_id
                    else change_set.title
                ),
                "branch_name": change_set.branch_name,
                "status": change_set.status,
                "status_label": change_set.get_status_display(),
                "open_comments": len(unresolved),
                "reason": " / ".join(reasons),
                "url": f"/teams/{team.id}/reviews/{change_set.id}",
            }
        )
    story_keys = {
        f"story-{row.story_id}" if row.story_id else f"change-set-{row.id}"
        for row in pending
    }
    return {"count": len(story_keys), "items": items[:20]}


def review_workbench(team, user, role):
    """代码评审工作台：评审方与被评审方的两个动态待办。"""
    review = pending_review_inbox(team, user, role)
    action = pending_action_inbox(team, user, role)
    # count 保留给旧版导航红点，继续表示「待我评审」
    return {"count": review["count"], "review": review, "action": action}
