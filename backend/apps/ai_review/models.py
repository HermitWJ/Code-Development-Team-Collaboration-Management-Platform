"""AI 评审执行记录。

一次评审 = 一个变更集在一个 head 上的一轮结论。这张表同时充当后台队列：
worker 轮询 status=queued 的行，避免为低频任务再引入消息队列。

三条边界：
1. 结论只对 head_sha 有效，head 变了就是「已过期」，不覆盖旧轮次；
2. 只存结论与结构化字段，diff 与源码实时取自镜像仓库，不入库；
3. 意见落库后由人决定去留（人工已解决 / 误报），AI 不自己关单。
"""

from django.db import models

from apps.code.models import ChangeSet


class AIReviewRun(models.Model):
    STATUS_QUEUED = "queued"
    STATUS_RUNNING = "running"
    STATUS_DONE = "done"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_QUEUED, "排队中"),
        (STATUS_RUNNING, "执行中"),
        (STATUS_DONE, "已完成"),
        (STATUS_FAILED, "失败"),
        (STATUS_CANCELLED, "已取消"),
    ]
    ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)

    TRIGGER_AUTO_FIRST = "auto_first"
    TRIGGER_AUTO_REFRESH = "auto_refresh"
    TRIGGER_MANUAL = "manual"
    TRIGGER_CHOICES = [
        (TRIGGER_AUTO_FIRST, "首次自动评审"),
        (TRIGGER_AUTO_REFRESH, "随提交自动复评"),
        (TRIGGER_MANUAL, "手动复评"),
    ]

    VERDICT_ISSUES = "issues_found"
    VERDICT_CLEAN = "clean"
    VERDICT_INSUFFICIENT = "insufficient_info"
    VERDICT_CHOICES = [
        (VERDICT_ISSUES, "发现问题"),
        (VERDICT_CLEAN, "未发现问题"),
        (VERDICT_INSUFFICIENT, "无法判断"),
    ]

    change_set = models.ForeignKey(
        ChangeSet, on_delete=models.CASCADE, related_name="ai_runs"
    )
    head_sha = models.CharField(max_length=64, blank=True, default="")
    round_no = models.PositiveIntegerField(default=1)
    trigger = models.CharField(
        max_length=16, choices=TRIGGER_CHOICES, default=TRIGGER_MANUAL
    )
    # 手动复评时可以附带一句关注点，进 prompt，不进结果
    focus = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_QUEUED
    )
    verdict = models.CharField(
        max_length=24, choices=VERDICT_CHOICES, blank=True, default=""
    )
    summary = models.TextField(blank=True, default="")
    # 需求符合度逐条结论：[{requirement, status, evidence, confidence, missing_info}]
    requirement_coverage = models.JSONField(default=list, blank=True)
    # 安全六类逐项结论：[{category, name, status, evidence, note}]
    security_check = models.JSONField(default=list, blank=True)
    # {p0, p1, p2, new, persisting, fixed, dropped}
    counts = models.JSONField(default=dict, blank=True)
    # 本轮实际检查了什么，用来支撑「未发现问题」这句结论
    checked_scope = models.JSONField(default=dict, blank=True)
    not_covered = models.JSONField(default=list, blank=True)

    provider = models.CharField(max_length=32, blank=True, default="")
    # 本轮用的 Agent 配置；为空表示走环境变量兜底
    agent = models.ForeignKey(
        "agents.Agent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="review_runs",
    )
    model = models.CharField(max_length=64, blank=True, default="")
    prompt_version = models.CharField(max_length=16, blank=True, default="")
    rules_version = models.CharField(max_length=16, blank=True, default="")

    steps = models.PositiveSmallIntegerField(default=0)
    tokens = models.PositiveIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    # 每步的工具、参数摘要与结果长度，出问题能回放
    trace = models.JSONField(default=list, blank=True)
    error = models.CharField(max_length=500, blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "ai_review_run"
        ordering = ["-id"]
        indexes = [
            models.Index(
                fields=["change_set", "-created_at"], name="idx_airun_set_time"
            ),
            models.Index(fields=["status"], name="idx_airun_status"),
        ]

    def __str__(self):
        return f"run#{self.id} set={self.change_set_id} {self.status}"

    @property
    def is_fresh(self):
        """结论是否还对得上当前 head。"""
        return bool(self.head_sha) and self.head_sha == self.change_set.head_sha
