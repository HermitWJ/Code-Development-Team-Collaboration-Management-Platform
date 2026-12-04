from rest_framework import serializers

from apps.code.models import ChangeSet, CodeBranch, CodeReview, ReviewComment
from apps.teams.serializers import user_brief


class CodeBranchSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(
        source="get_last_sync_status_display", read_only=True
    )
    fork_short_sha = serializers.SerializerMethodField()
    head_short_sha = serializers.SerializerMethodField()

    class Meta:
        model = CodeBranch
        fields = [
            "id", "project", "name", "base_branch",
            "fork_point_sha", "fork_short_sha", "head_sha", "head_short_sha",
            "commit_count", "last_synced_at", "last_sync_status", "status_label",
            "last_sync_message", "created_at", "updated_at",
        ]

    def get_fork_short_sha(self, obj):
        return obj.fork_point_sha[:8] if obj.fork_point_sha else ""

    def get_head_short_sha(self, obj):
        return obj.head_sha[:8] if obj.head_sha else ""


class ReviewCommentSerializer(serializers.ModelSerializer):
    author = serializers.SerializerMethodField()
    resolved_by = serializers.SerializerMethodField()
    severity_label = serializers.CharField(
        source="get_severity_display", read_only=True
    )
    side_label = serializers.CharField(source="get_side_display", read_only=True)
    issue_state_label = serializers.CharField(
        source="get_issue_state_display", read_only=True
    )
    replies = serializers.SerializerMethodField()

    class Meta:
        model = ReviewComment
        fields = [
            "id", "change_set", "review", "parent", "file_path", "line_no",
            "side", "side_label", "body", "severity", "severity_label",
            "author", "is_ai", "resolved", "resolved_by", "resolved_at",
            "ai_run", "issue_state", "issue_state_label", "carried_from",
            "confirmed_by_human", "commit_sha", "confidence",
            "created_at", "updated_at", "replies",
        ]

    def get_author(self, obj):
        return user_brief(obj.author)

    def get_resolved_by(self, obj):
        return user_brief(obj.resolved_by)

    def get_replies(self, obj):
        return ReviewCommentSerializer(obj.replies.all(), many=True).data


class CodeReviewSerializer(serializers.ModelSerializer):
    reviewer = serializers.SerializerMethodField()
    verdict_label = serializers.CharField(
        source="get_verdict_display", read_only=True
    )
    head_short_sha = serializers.SerializerMethodField()
    is_self_review = serializers.SerializerMethodField()

    class Meta:
        model = CodeReview
        fields = [
            "id", "change_set", "reviewer", "verdict", "verdict_label",
            "summary", "head_sha", "head_short_sha", "created_at",
            "is_self_review",
        ]

    def get_reviewer(self, obj):
        return user_brief(obj.reviewer)

    def get_head_short_sha(self, obj):
        return obj.head_sha[:8] if obj.head_sha else ""

    def get_is_self_review(self, obj):
        """评审人就是变更集创建者：用于页面标注「自审」，便于事后审计。"""
        return obj.reviewer_id == obj.change_set.creator_id


class ChangeSetSerializer(serializers.ModelSerializer):
    """列表/详情共用；readiness 只是数据库聚合，不触发 git 拉取。"""

    status_label = serializers.CharField(source="get_status_display", read_only=True)
    creator = serializers.SerializerMethodField()
    assignee = serializers.SerializerMethodField()
    story_brief = serializers.SerializerMethodField()
    short_head_sha = serializers.SerializerMethodField()
    short_fork_sha = serializers.SerializerMethodField()
    project_name = serializers.CharField(source="project.name", read_only=True)
    project_slug = serializers.CharField(source="project.slug", read_only=True)
    readiness = serializers.SerializerMethodField()
    ready = serializers.SerializerMethodField()
    open_comments = serializers.SerializerMethodField()
    merged_into_base = serializers.SerializerMethodField()
    review_count = serializers.SerializerMethodField()
    comment_count = serializers.SerializerMethodField()

    class Meta:
        model = ChangeSet
        fields = [
            "id", "project", "project_name", "project_slug", "story",
            "story_brief", "branch_name", "base_branch", "head_sha",
            "short_head_sha", "fork_point_sha", "short_fork_sha", "title",
            "creator", "assignee", "status", "status_label", "additions",
            "deletions", "files_changed", "reviewed_at", "merged_at",
            "created_at", "updated_at", "readiness", "ready",
            "open_comments", "merged_into_base", "review_count",
            "comment_count",
        ]

    def _readiness(self, obj):
        cached = getattr(obj, "_review_readiness", None)
        if cached is None:
            from apps.code.review_service import REVIEWER_ROLES, build_readiness
            from apps.teams.models import TeamMember

            if not hasattr(self, "_reviewer_ids"):
                # 列表同一团队共用一份评审角色 ID，避免每行查一次成员表
                self._reviewer_ids = set(
                    TeamMember.objects.filter(
                        team_id=obj.project.team_id,
                        role__in=REVIEWER_ROLES,
                    ).values_list("user_id", flat=True)
                )
            cached = build_readiness(obj, reviewer_ids=self._reviewer_ids)
            obj._review_readiness = cached
        return cached

    def get_readiness(self, obj):
        return self._readiness(obj)

    def get_ready(self, obj):
        return self._readiness(obj)["ready"]

    def get_open_comments(self, obj):
        return self._readiness(obj)["open_comments"]

    def get_merged_into_base(self, obj):
        return obj.merged_at is not None

    def get_creator(self, obj):
        return user_brief(obj.creator)

    def get_assignee(self, obj):
        return user_brief(obj.assignee)

    def get_story_brief(self, obj):
        if obj.story_id is None:
            return None
        return {
            "id": obj.story_id,
            "story_no": obj.story.story_no,
            "title": obj.story.title,
            "status": obj.story.status,
            "version": obj.story.version,
        }

    def get_short_head_sha(self, obj):
        return obj.head_sha[:8] if obj.head_sha else ""

    def get_short_fork_sha(self, obj):
        return obj.fork_point_sha[:8] if obj.fork_point_sha else ""

    def get_review_count(self, obj):
        return len(list(obj.reviews.all()))

    def get_comment_count(self, obj):
        return len(list(obj.comments.all()))


class ChangeSetCreateSerializer(serializers.Serializer):
    project_id = serializers.IntegerField()
    branch_name = serializers.CharField(max_length=128)
    story_id = serializers.IntegerField(required=False, allow_null=True)
    assignee_id = serializers.IntegerField(required=False, allow_null=True)


class ReviewCreateSerializer(serializers.Serializer):
    verdict = serializers.CharField(max_length=24)
    summary = serializers.CharField(
        max_length=4000, required=False, allow_blank=True, default=""
    )


class CommentCreateSerializer(serializers.Serializer):
    file_path = serializers.CharField(
        max_length=512, required=False, allow_blank=True, default=""
    )
    line_no = serializers.IntegerField(min_value=0, required=False, default=0)
    side = serializers.CharField(max_length=8, required=False, default="new")
    body = serializers.CharField(max_length=4000)
    severity = serializers.CharField(
        max_length=16, required=False, default="p2"
    )
    parent_id = serializers.IntegerField(required=False, allow_null=True)


class CommentUpdateSerializer(serializers.Serializer):
    resolved = serializers.BooleanField(required=False)
    body = serializers.CharField(max_length=4000, required=False, allow_blank=True)
    severity = serializers.CharField(max_length=16, required=False)
