"""评审域接口：变更集、评审轮次、行级意见与 diff。

读接口成员即可；创建变更集成员即可（开发发起评审）；废弃变更集限创建者
或管理者；下结论时不能给自己「通过」。
"""

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.code import git_ops
from apps.code.models import ChangeSet, ReviewComment
from apps.code.review_service import (
    REVIEWER_ROLES,
    add_comment,
    assign_reviewer,
    build_readiness,
    create_or_refresh_change_set,
    refresh_change_set,
    review_workbench,
    submit_review,
    update_comment,
)
from apps.code.serializers import (
    ChangeSetCreateSerializer,
    ChangeSetSerializer,
    CodeReviewSerializer,
    CommentCreateSerializer,
    CommentUpdateSerializer,
    ReviewCommentSerializer,
    ReviewCreateSerializer,
)
from apps.common.exceptions import ApiError
from apps.common.mixins import TeamContextMixin
from apps.common.permissions import IsTeamMember
from apps.stories.models import BranchCommit, Project
from apps.stories.services import build_repo_links
from apps.teams.models import TeamMember

MANAGER_ROLES = {TeamMember.ROLE_OWNER, TeamMember.ROLE_ADMIN}
LIST_LIMIT = 200


def get_project(team, project_id):
    project = Project.objects.filter(id=project_id, team=team).first()
    if project is None:
        raise ApiError(404, "PROJECT_NOT_FOUND", "项目不存在")
    return project


class ChangeSetListCreateView(TeamContextMixin, APIView):
    """变更集列表与创建；同一分支的未结束变更集会被原地刷新。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, _ = self.get_team_context(request)
        params = request.query_params
        rows = (
            ChangeSet.objects.filter(project__team=team)
            .select_related("project", "story", "creator", "assignee")
            .prefetch_related("reviews", "comments")
        )
        if params.get("project_id"):
            rows = rows.filter(project_id=params["project_id"])
        if params.get("branch"):
            rows = rows.filter(branch_name=params["branch"])
        if params.get("status"):
            rows = rows.filter(status=params["status"])
        if params.get("story_id"):
            rows = rows.filter(story_id=params["story_id"])
        if params.get("assignee_id"):
            rows = rows.filter(assignee_id=params["assignee_id"])
        if params.get("open") in ("1", "true"):
            rows = rows.filter(status__in=ChangeSet.OPEN_STATUSES)

        rows = list(rows[:LIST_LIMIT])
        data = ChangeSetSerializer(rows, many=True).data
        return Response(
            {
                "results": data,
                "summary": {
                    "total": len(data),
                    "in_review": sum(
                        1 for row in rows if row.status == ChangeSet.STATUS_IN_REVIEW
                    ),
                    "changes_requested": sum(
                        1
                        for row in rows
                        if row.status == ChangeSet.STATUS_CHANGES_REQUESTED
                    ),
                    "approved": sum(
                        1 for row in rows if row.status in ChangeSet.RESOLVED_STATUSES
                    ),
                    "open_comments": sum(
                        int(row.get("open_comments") or 0) for row in data
                    ),
                },
            }
        )

    def post(self, request, team_id):
        team, membership = self.get_team_context(request)
        serializer = ChangeSetCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        project = get_project(team, payload["project_id"])
        assignee_id = payload.get("assignee_id")
        if assignee_id:
            if not TeamMember.objects.filter(
                team=team,
                user_id=assignee_id,
                role__in=REVIEWER_ROLES,
            ).exists():
                raise ApiError(
                    400,
                    "INVALID_PARAM",
                    "评审对接人必须是团队管理员或验收负责人",
                )
        change_set = create_or_refresh_change_set(
            team,
            project,
            payload["branch_name"],
            request.user,
            story_id=payload.get("story_id"),
            assignee_id=assignee_id,
        )
        change_set = (
            ChangeSet.objects.filter(id=change_set.id)
            .select_related("project", "story", "creator", "assignee")
            .prefetch_related("reviews", "comments")
            .first()
        )
        return Response(
            ChangeSetSerializer(change_set).data,
            status=201,
        )


class ChangeSetStateView(TeamContextMixin, APIView):
    """轻量状态：评论/回复/解决/评审结论后只刷新这一层，不重算 diff。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, change_set_id):
        team, _ = self.get_team_context(request)
        change_set = (
            ChangeSet.objects.filter(id=change_set_id, project__team=team)
            .select_related("project", "story", "creator", "assignee")
            .prefetch_related(
                "reviews__reviewer",
                "comments__author",
                "comments__resolved_by",
                "comments__replies__author",
            )
            .first()
        )
        if change_set is None:
            raise ApiError(404, "CHANGE_SET_NOT_FOUND", "变更集不存在")
        payload = dict(ChangeSetSerializer(change_set).data)
        payload["reviews"] = CodeReviewSerializer(
            change_set.reviews.select_related("reviewer").all(), many=True
        ).data
        payload["comments"] = ReviewCommentSerializer(
            change_set.comments.filter(parent__isnull=True).select_related(
                "author", "resolved_by"
            ),
            many=True,
        ).data
        payload["readiness"] = build_readiness(change_set)
        return Response(payload)


class ChangeSetDetailView(TeamContextMixin, APIView):
    """变更集详情：刷新一次仓库状态，返回文件列表、评审轮次与意见。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def _get(self, team, change_set_id):
        change_set = (
            ChangeSet.objects.filter(id=change_set_id, project__team=team)
            .select_related("project", "story", "creator", "assignee")
            .prefetch_related(
                "reviews__reviewer",
                "comments__author",
                "comments__resolved_by",
                "comments__replies__author",
            )
            .first()
        )
        if change_set is None:
            raise ApiError(404, "CHANGE_SET_NOT_FOUND", "变更集不存在")
        return change_set

    def get(self, request, team_id, change_set_id):
        team, _ = self.get_team_context(request)
        change_set = self._get(team, change_set_id)
        refresh_error = ""
        files = []
        commits = []
        try:
            refresh_change_set(change_set)
            repo = git_ops.mirror_if_ready(change_set.project)
            if (
                repo is not None
                and change_set.fork_point_sha
                and change_set.head_sha
            ):
                files = git_ops.range_files(
                    repo, change_set.fork_point_sha, change_set.head_sha
                )
                commits = git_ops.branch_commits(
                    repo, change_set.fork_point_sha, change_set.head_sha
                )
                stats = {
                    row.sha: row
                    for row in BranchCommit.objects.filter(
                        project=change_set.project,
                        branch_name=change_set.branch_name,
                        sha__in=[item["sha"] for item in commits],
                    ).select_related("story")
                }
                for item in commits:
                    meta = stats.get(item["sha"])
                    item["additions"] = meta.additions if meta else 0
                    item["deletions"] = meta.deletions if meta else 0
                    item["files_changed"] = meta.files_changed if meta else 0
                    item["story_no"] = (
                        meta.story.story_no
                        if meta and meta.story_id
                        else ""
                    )
        except ApiError as exc:
            refresh_error = exc.message

        payload = dict(ChangeSetSerializer(change_set).data)
        payload["files"] = files
        payload["commits"] = commits
        payload["reviews"] = CodeReviewSerializer(
            change_set.reviews.select_related("reviewer").all(), many=True
        ).data
        payload["comments"] = ReviewCommentSerializer(
            change_set.comments.filter(parent__isnull=True).select_related(
                "author", "resolved_by"
            ),
            many=True,
        ).data
        payload["readiness"] = build_readiness(change_set)
        payload["repo_links"] = build_repo_links(
            change_set.project.repo_url,
            change_set.branch_name,
            change_set.base_branch,
            change_set.head_sha,
        )
        payload["refresh_error"] = refresh_error
        merge_state = getattr(change_set, "merge_state", {}) or {}
        payload["merged_commits"] = merge_state.get("merged_count", 0)
        payload["pending_commits"] = merge_state.get("pending_count", 0)
        return Response(payload)

    def patch(self, request, team_id, change_set_id):
        team, membership = self.get_team_context(request)
        change_set = self._get(team, change_set_id)
        data = request.data
        if data.get("status"):
            status = data["status"]
            if status != ChangeSet.STATUS_ABANDONED:
                raise ApiError(
                    400,
                    "INVALID_PARAM",
                    "合并状态由服务端根据仓库自动判定，不能手动设置",
                )
            if (
                membership.role not in MANAGER_ROLES
                and change_set.creator_id != request.user.id
            ):
                raise ApiError(403, "ROLE_NOT_ALLOWED", "只有创建者或管理者可废弃")
            change_set.status = ChangeSet.STATUS_ABANDONED
            change_set.save(update_fields=["status", "updated_at"])
        if "assignee_id" in data:
            change_set = assign_reviewer(
                change_set,
                data.get("assignee_id"),
                request.user,
            )
        return Response(ChangeSetSerializer(change_set).data)


class ChangeSetReviewCreateView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id, change_set_id):
        team, membership = self.get_team_context(request)
        change_set = ChangeSet.objects.filter(
            id=change_set_id, project__team=team
        ).first()
        if change_set is None:
            raise ApiError(404, "CHANGE_SET_NOT_FOUND", "变更集不存在")
        serializer = ReviewCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        review = submit_review(
            change_set,
            request.user,
            membership.role,
            serializer.validated_data["verdict"],
            serializer.validated_data.get("summary", ""),
        )
        change_set.refresh_from_db()
        return Response(
            {
                "review": CodeReviewSerializer(review).data,
                "status": change_set.status,
                "status_label": change_set.get_status_display(),
                "readiness": build_readiness(change_set),
            },
            status=201,
        )


class ChangeSetCommentListCreateView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def _get(self, team, change_set_id):
        change_set = ChangeSet.objects.filter(
            id=change_set_id, project__team=team
        ).first()
        if change_set is None:
            raise ApiError(404, "CHANGE_SET_NOT_FOUND", "变更集不存在")
        return change_set

    def get(self, request, team_id, change_set_id):
        team, _ = self.get_team_context(request)
        change_set = self._get(team, change_set_id)
        rows = (
            change_set.comments.filter(parent__isnull=True)
            .select_related("author", "resolved_by")
            .prefetch_related("replies__author")
        )
        return Response(ReviewCommentSerializer(rows, many=True).data)

    def post(self, request, team_id, change_set_id):
        team, _ = self.get_team_context(request)
        change_set = self._get(team, change_set_id)
        serializer = CommentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        comment = add_comment(
            change_set, request.user, serializer.validated_data
        )
        return Response(ReviewCommentSerializer(comment).data, status=201)


class ReviewCommentDetailView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def patch(self, request, team_id, change_set_id, comment_id):
        team, membership = self.get_team_context(request)
        comment = ReviewComment.objects.filter(
            id=comment_id,
            change_set_id=change_set_id,
            change_set__project__team=team,
        ).first()
        if comment is None:
            raise ApiError(404, "COMMENT_NOT_FOUND", "意见不存在")
        serializer = CommentUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        comment = update_comment(
            comment, request.user, membership.role, serializer.validated_data
        )
        return Response(ReviewCommentSerializer(comment).data)


class ChangeSetDiffView(TeamContextMixin, APIView):
    """按文件取 patch：实时从镜像仓库读，不入库。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, change_set_id):
        team, _ = self.get_team_context(request)
        change_set = ChangeSet.objects.filter(
            id=change_set_id, project__team=team
        ).select_related("project").first()
        if change_set is None:
            raise ApiError(404, "CHANGE_SET_NOT_FOUND", "变更集不存在")
        path = (request.query_params.get("path") or "").strip()
        if not path:
            raise ApiError(400, "INVALID_PARAM", "请指定文件路径")
        repo = git_ops.mirror_if_ready(change_set.project)
        if repo is None:
            raise ApiError(400, "REPO_NOT_READY", "项目镜像仓库还不可用")
        files = git_ops.range_files(
            repo, change_set.fork_point_sha, change_set.head_sha
        )
        if path not in {item["path"] for item in files}:
            raise ApiError(400, "INVALID_PARAM", "该文件不在本次变更范围内")
        return Response(
            {
                "path": path,
                "patch": git_ops.range_patch(
                    repo,
                    change_set.fork_point_sha,
                    change_set.head_sha,
                    path,
                ),
            }
        )


class ReviewInboxView(TeamContextMixin, APIView):
    """评审工作台：待我评审（评审方）与待我处理（被评审方）。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, membership = self.get_team_context(request)
        return Response(review_workbench(team, request.user, membership.role))
