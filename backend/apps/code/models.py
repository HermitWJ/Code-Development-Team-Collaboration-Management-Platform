from django.conf import settings
from django.db import models

from apps.stories.models import Project, Story


class CodeBranch(models.Model):
    """开发分支实体。

    分支第一次成为实体时记录三件事：从基线切出的位置（迁出点）、当前 head、
    上次同步结果。页面上「这条分支从 main 的哪个提交切出去的」就是
    fork_point_sha 回答的。
    """

    STATUS_PENDING = "pending"
    STATUS_OK = "ok"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "待同步"),
        (STATUS_OK, "已同步"),
        (STATUS_FAILED, "同步失败"),
    ]

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="code_branches"
    )
    name = models.CharField(max_length=128)
    base_branch = models.CharField(max_length=128, default="main")
    # 迁出点：merge-base(main, 本分支)，即分支从基线切出的那个提交
    fork_point_sha = models.CharField(max_length=64, blank=True, default="")
    head_sha = models.CharField(max_length=64, blank=True, default="")
    commit_count = models.PositiveIntegerField(default=0)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    last_sync_message = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "code_branch"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "name"], name="uk_code_branch_project_name"
            )
        ]

    def __str__(self):
        return f"{self.project_id} {self.name}"


class SyncTask(models.Model):
    """同步任务。

    webhook 只负责入队并立刻返回，真正的 fetch 与落库由 worker 执行；
    同一分支短时间内多次 push 会合并成一个待执行任务。
    """

    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_DONE = "done"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "待执行"),
        (STATUS_RUNNING, "执行中"),
        (STATUS_DONE, "已完成"),
        (STATUS_FAILED, "失败"),
    ]

    KIND_BRANCH = "branch"
    KIND_CALIBRATE = "calibrate"
    KIND_CHOICES = [
        (KIND_BRANCH, "同步分支"),
        (KIND_CALIBRATE, "校准分支"),
    ]

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="sync_tasks"
    )
    branch_name = models.CharField(max_length=128, blank=True, default="")
    kind = models.CharField(
        max_length=16, choices=KIND_CHOICES, default=KIND_BRANCH
    )
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    payload = models.JSONField(default=dict, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "sync_task"
        ordering = ["id"]


class ChangeSet(models.Model):
    """一次待评审的变更：由「项目 + 开发分支 + 基线」确定，head 变化时原地刷新。

    评审对象不直接依赖 GitHub PR：备案前没有公网入口也能用，一个需求可以挂
    多个变更集；将来接 PR 时只作为「自动创建/同步变更集」的适配器。
    """

    STATUS_DRAFT = "draft"
    STATUS_IN_REVIEW = "in_review"
    STATUS_CHANGES_REQUESTED = "changes_requested"
    STATUS_APPROVED = "approved"
    STATUS_MERGED = "merged"
    STATUS_ABANDONED = "abandoned"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "草稿"),
        (STATUS_IN_REVIEW, "评审中"),
        (STATUS_CHANGES_REQUESTED, "待修改"),
        (STATUS_APPROVED, "已通过"),
        (STATUS_MERGED, "已合并"),
        (STATUS_ABANDONED, "已废弃"),
    ]
    # 还在流程中的状态：同一分支再次创建变更集时复用这一条，不重复建单
    OPEN_STATUSES = (STATUS_DRAFT, STATUS_IN_REVIEW, STATUS_CHANGES_REQUESTED)
    RESOLVED_STATUSES = (STATUS_APPROVED, STATUS_MERGED)

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="change_sets"
    )
    story = models.ForeignKey(
        Story,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="change_sets",
    )
    branch_name = models.CharField(max_length=128)
    base_branch = models.CharField(max_length=128, default="main")
    head_sha = models.CharField(max_length=64, blank=True, default="")
    fork_point_sha = models.CharField(max_length=64, blank=True, default="")
    title = models.CharField(max_length=255, blank=True, default="")
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_change_sets",
    )
    # AI CR 对接人：被指派后进入「待我评审」
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="assigned_change_sets",
    )
    status = models.CharField(
        max_length=24, choices=STATUS_CHOICES, default=STATUS_IN_REVIEW
    )
    additions = models.PositiveIntegerField(default=0)
    deletions = models.PositiveIntegerField(default=0)
    files_changed = models.PositiveIntegerField(default=0)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    # 服务端从镜像仓库检测到「本变更已进入基线」的时间；不再由人工标记
    merged_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "change_set"
        ordering = ["-id"]
        indexes = [
            models.Index(
                fields=["project", "status"], name="idx_changeset_project_status"
            ),
            models.Index(fields=["story"], name="idx_changeset_story"),
            models.Index(
                fields=["project", "branch_name"], name="idx_changeset_branch"
            ),
        ]

    def __str__(self):
        return f"{self.branch_name} {self.head_sha[:8]}"


class CodeReview(models.Model):
    """一轮人工评审的结论；head_sha 记录评审时的提交，head 变了即视为过期。"""

    VERDICT_APPROVE = "approve"
    VERDICT_REQUEST_CHANGES = "request_changes"
    VERDICT_COMMENT = "comment"
    VERDICT_CHOICES = [
        (VERDICT_APPROVE, "通过"),
        (VERDICT_REQUEST_CHANGES, "要求修改"),
        (VERDICT_COMMENT, "仅评论"),
    ]

    change_set = models.ForeignKey(
        ChangeSet, on_delete=models.CASCADE, related_name="reviews"
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="code_reviews",
    )
    verdict = models.CharField(max_length=24, choices=VERDICT_CHOICES)
    summary = models.TextField(blank=True, default="")
    head_sha = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "code_review"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["change_set", "created_at"], name="idx_review_set_time")
        ]

    def __str__(self):
        return f"{self.change_set_id} {self.verdict}"


class ReviewComment(models.Model):
    """行级评审意见；只存定位字段，patch 文本实时从镜像仓库取，不入库。"""

    SEVERITY_P0 = "p0"
    SEVERITY_P1 = "p1"
    SEVERITY_P2 = "p2"
    SEVERITY_CHOICES = [
        (SEVERITY_P0, "P0 · 阻断"),
        (SEVERITY_P1, "P1 · 严重"),
        (SEVERITY_P2, "P2 · 建议"),
    ]

    SIDE_NEW = "new"
    SIDE_OLD = "old"
    SIDE_CHOICES = [(SIDE_NEW, "新代码"), (SIDE_OLD, "原代码")]

    # 意见生命周期：只表达"还存不存在"，是否关闭由人决定
    STATE_NEW = "new"
    STATE_PERSISTING = "persisting"
    STATE_FIXED = "fixed"
    STATE_STALE = "stale"
    ISSUE_STATE_CHOICES = [
        (STATE_NEW, "新增"),
        (STATE_PERSISTING, "仍存在"),
        (STATE_FIXED, "已修复"),
        (STATE_STALE, "已过期"),
    ]

    change_set = models.ForeignKey(
        ChangeSet, on_delete=models.CASCADE, related_name="comments"
    )
    # 意见可挂在某一轮评审下；人工补充意见可只挂变更集
    review = models.ForeignKey(
        CodeReview,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="comments",
    )
    # 回复：父意见为空表示一条主意见；回复沿用父意见的文件与行定位
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="replies",
    )
    file_path = models.CharField(max_length=512)
    line_no = models.PositiveIntegerField(default=0)
    side = models.CharField(max_length=8, choices=SIDE_CHOICES, default=SIDE_NEW)
    body = models.TextField()
    severity = models.CharField(
        max_length=16, choices=SEVERITY_CHOICES, default=SEVERITY_P2
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="review_comments",
    )
    is_ai = models.BooleanField(default=False)
    # 证据级别：certain=规则可复现；verified=模型+工具取证；suspected 不入库（只进人工关注点）
    CONFIDENCE_CERTAIN = "certain"
    CONFIDENCE_VERIFIED = "verified"
    CONFIDENCE_CHOICES = [
        (CONFIDENCE_CERTAIN, "确定"),
        (CONFIDENCE_VERIFIED, "已核实"),
    ]
    confidence = models.CharField(
        max_length=12, choices=CONFIDENCE_CHOICES, default=CONFIDENCE_VERIFIED
    )
    # AI 意见的生命周期与归属：哪一轮提出的、上一条是哪条、由哪个提交引入
    ai_run = models.ForeignKey(
        "ai_review.AIReviewRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="comments",
    )
    issue_state = models.CharField(
        max_length=16, choices=ISSUE_STATE_CHOICES, default=STATE_NEW
    )
    carried_from = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="carried_to",
    )
    # AI 的 P0 只有在人确认后才进入验收门禁，避免 AI 事实上拥有否决权
    confirmed_by_human = models.BooleanField(default=False)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="confirmed_review_comments",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    commit_sha = models.CharField(max_length=64, blank=True, default="")
    resolved = models.BooleanField(default=False)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="resolved_review_comments",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "review_comment"
        ordering = ["file_path", "line_no", "id"]
        indexes = [
            models.Index(fields=["change_set", "resolved"], name="idx_comment_set_open"),
            models.Index(fields=["change_set", "file_path"], name="idx_comment_file"),
        ]

    def __str__(self):
        return f"{self.file_path}:{self.line_no}"
