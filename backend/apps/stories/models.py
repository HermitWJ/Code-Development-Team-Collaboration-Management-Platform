from django.conf import settings
from django.db import models
from django.utils import timezone


class Project(models.Model):
    """团队下的项目：一个项目对应一个代码仓库与一条 main 基线分支。"""

    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="projects"
    )
    name = models.CharField(max_length=64)
    slug = models.CharField(max_length=32)
    repo_url = models.CharField(max_length=255, blank=True, default="")
    # 私有仓库的克隆地址（可用只读 Deploy Key 的 SSH 地址）；留空则用 repo_url
    clone_url = models.CharField(max_length=255, blank=True, default="")
    main_branch = models.CharField(max_length=128, default="main")
    # 可选：本地已 clone 的仓库根目录，用于按 main..branch 同步 commit
    local_repo_path = models.CharField(max_length=255, blank=True, default="")
    # webhook 定位串：URL 里带它，服务端反查是哪个项目
    webhook_token = models.CharField(
        max_length=64, blank=True, default="", db_index=True
    )
    # 是否参与定时校准同步
    sync_enabled = models.BooleanField(default=False)
    description = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "project"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["team", "slug"], name="uk_team_project_slug"
            )
        ]

    def __str__(self):
        return f"{self.slug} {self.name}"


class Iteration(models.Model):
    """团队级迭代：用固定日期区间圈定一批需求单与缺陷单。

    状态以日期区间为准实时推导（未开始 / 开启中 / 已结束），
    只有显式标记为已结束时才保留 closed，避免「过期了还显示开启中」。
    """

    STATUS_PLANNING = "planning"
    STATUS_ACTIVE = "active"
    STATUS_CLOSED = "closed"
    STATUS_CHOICES = [
        (STATUS_PLANNING, "未开始"),
        (STATUS_ACTIVE, "开启中"),
        (STATUS_CLOSED, "已结束"),
    ]
    STATUS_LABELS = dict(STATUS_CHOICES)

    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="iterations"
    )
    # 展示名默认取日期区间，例如 20261207-20261211
    name = models.CharField(max_length=64)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_ACTIVE
    )
    goal = models.CharField(max_length=200, blank=True, default="")
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_iterations",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "iteration"
        ordering = ["-start_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["team", "name"], name="uk_team_iteration_name"
            )
        ]
        indexes = [
            models.Index(fields=["team", "start_date"], name="idx_iteration_team_date"),
        ]

    @property
    def effective_status(self):
        """按今天的日期推导状态；显式关闭的迭代不再回弹。"""
        if self.status == self.STATUS_CLOSED:
            return self.STATUS_CLOSED
        today = timezone.localdate()
        if today < self.start_date:
            return self.STATUS_PLANNING
        if today > self.end_date:
            return self.STATUS_CLOSED
        return self.STATUS_ACTIVE

    def __str__(self):
        return f"{self.name} {self.effective_status}"



class Story(models.Model):
    STATUS_PLANNING = "planning"
    STATUS_DEVELOPING = "developing"
    STATUS_PENDING_TEST = "pending_test"
    STATUS_PENDING_ACCEPT = "pending_accept"
    STATUS_ACCEPTED = "accepted"
    STATUS_RELEASED = "released"
    STATUS_CANCELLED = "cancelled"
    STATUS_SUSPENDED = "suspended"
    STATUS_CHOICES = [
        (STATUS_PLANNING, "规划中"),
        (STATUS_DEVELOPING, "开发中"),
        (STATUS_PENDING_TEST, "待测试"),
        (STATUS_PENDING_ACCEPT, "待验收"),
        (STATUS_ACCEPTED, "验收通过"),
        (STATUS_RELEASED, "已发布"),
        (STATUS_CANCELLED, "已取消"),
        (STATUS_SUSPENDED, "已挂起"),
    ]

    PRIORITY_CHOICES = [
        ("low", "低"),
        ("medium", "中"),
        ("high", "高"),
        ("urgent", "紧急"),
    ]

    CATEGORY_STORY = "story"
    CATEGORY_BUG = "bug"
    CATEGORY_CHOICES = [
        (CATEGORY_STORY, "需求"),
        (CATEGORY_BUG, "缺陷"),
    ]

    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="stories"
    )
    project = models.ForeignKey(
        "stories.Project",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stories",
    )
    # 需求单与缺陷单共用一张表与状态机：category 决定它出现在哪个模块
    category = models.CharField(
        max_length=16, choices=CATEGORY_CHOICES, default=CATEGORY_STORY
    )
    # 迭代可选：不为空时才会出现在迭代看板的负责人分组里
    iteration = models.ForeignKey(
        "stories.Iteration",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stories",
    )
    story_no = models.CharField(max_length=32)
    no_seq = models.PositiveIntegerField()
    type = models.CharField(max_length=16, default="feat")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    # 说明的书写格式：html=页面富文本编辑器，markdown=纯文本 Markdown（AI/MCP 默认）
    description_format = models.CharField(
        max_length=16,
        choices=[("html", "富文本"), ("markdown", "Markdown")],
        default="html",
    )
    # 验收标准：AI 评审逐条对照的判据（[{text: "..."}]）；空数组表示未填写
    acceptance_criteria = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=24, choices=STATUS_CHOICES, default=STATUS_PLANNING
    )
    priority = models.CharField(
        max_length=16, choices=PRIORITY_CHOICES, default="medium"
    )
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_stories",
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="assigned_stories",
    )
    # 需求单绑定的开发分支；base_branch 在绑定时从项目的 main 分支快照下来
    branch_name = models.CharField(max_length=128, blank=True, default="")
    base_branch = models.CharField(max_length=128, blank=True, default="")
    # 乐观锁：每次编辑或状态流转 +1
    version = models.PositiveIntegerField(default=1)
    # 软删除：保留历史流水，所有查询入口统一过滤
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="deleted_stories",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "story"
        ordering = ["-no_seq"]
        constraints = [
            models.UniqueConstraint(
                fields=["team", "story_no"], name="uk_team_story_no"
            )
        ]
        indexes = [
            models.Index(fields=["team", "status"], name="idx_story_team_status"),
            models.Index(fields=["team", "assignee"], name="idx_story_team_assignee"),
            models.Index(fields=["team", "is_deleted"], name="idx_story_team_deleted"),
            models.Index(
                fields=["team", "category", "is_deleted"],
                name="idx_story_team_category",
            ),
            models.Index(fields=["iteration"], name="idx_story_iteration"),
        ]

    def __str__(self):
        return f"{self.story_no} {self.title}"


class StoryTransition(models.Model):
    """状态流转流水：只追加，不修改、不删除。"""

    story = models.ForeignKey(
        Story, on_delete=models.CASCADE, related_name="transitions"
    )
    from_status = models.CharField(max_length=24)
    to_status = models.CharField(max_length=24)
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="story_transitions",
    )
    remark = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "story_transition"
        ordering = ["id"]
        indexes = [
            models.Index(fields=["story", "created_at"], name="idx_transition_story_time")
        ]

    def __str__(self):
        return f"{self.story_id} {self.from_status} -> {self.to_status}"


class BranchCommit(models.Model):
    """开发分支相对 main 基线的新增 commit；可关联到具体需求单。"""

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="commits"
    )
    story = models.ForeignKey(
        Story,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="commits",
    )
    branch_name = models.CharField(max_length=128)
    base_branch = models.CharField(max_length=128, default="main")
    sha = models.CharField(max_length=64)
    title = models.CharField(max_length=255)
    message = models.TextField(blank=True, default="")
    author = models.CharField(max_length=64, blank=True, default="")
    committed_at = models.DateTimeField(null=True, blank=True)
    url = models.CharField(max_length=500, blank=True, default="")
    additions = models.PositiveIntegerField(default=0)
    deletions = models.PositiveIntegerField(default=0)
    files_changed = models.PositiveIntegerField(default=0)
    # 父提交列表（merge commit 有两个父），画提交树必需
    parent_shas = models.JSONField(default=list, blank=True)
    # 这条分支的迁出点：merge-base(基线, 分支)
    fork_point_sha = models.CharField(max_length=64, blank=True, default="")
    # 这条记录怎么进来的：webhook / manual / poll / calibrate
    source = models.CharField(max_length=16, blank=True, default="manual")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "branch_commit"
        ordering = ["-committed_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "branch_name", "sha"],
                name="uk_project_branch_sha",
            )
        ]
        indexes = [
            models.Index(fields=["project", "branch_name"], name="idx_commit_branch"),
            models.Index(fields=["story"], name="idx_commit_story"),
        ]

    def __str__(self):
        return f"{self.branch_name} {self.sha[:8]}"
