from django.db import models

from apps.stories.models import Project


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
