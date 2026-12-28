"""交付部署域：流水线（发布编排）与部署记录（审计 + 日志）。

设计原则：
1. 流水线与服务器工作目录、分支策略绑在一起，部署命令只来自服务端配置，
   请求体永远只能传「分支」，不能传命令；
2. 部署记录是审计数据，流水线删除后仍保留快照字段；
3. 日志落文件、只存路径，避免长文本把审计表撑大。
"""

import posixpath

from django.conf import settings
from django.db import models

from apps.agents import crypto
from apps.stories.models import Project


def normalize_work_dir(value):
    """归一化服务器侧（POSIX）检出目录：去首尾空白、尾斜杠与冗余 . 段。"""

    text = str(value or "").strip()
    if not text.startswith("/") or ".." in text.split("/"):
        return text
    return posixpath.normpath(text)


def work_dir_variants(value):
    """查询兼容历史未归一化数据（如尾斜杠）时使用的候选值。"""

    raw = str(value or "").strip()
    norm = normalize_work_dir(raw)
    values = {raw, norm}
    if norm and norm != "/":
        values.add(norm + "/")
    return sorted(v for v in values if v)


class DeployServer(models.Model):
    """团队维护的一台可部署服务器（云主机 / 物理机）。

    凭据只存密文，接口只回显掩码；主机指纹首次连接时记录，之后变更即拒绝连接。
    """

    PROVIDER_TENCENT = "tencent"
    PROVIDER_ALIYUN = "aliyun"
    PROVIDER_HUAWEI = "huawei"
    PROVIDER_AWS = "aws"
    PROVIDER_AZURE = "azure"
    PROVIDER_GCP = "gcp"
    PROVIDER_SELF = "self_hosted"
    PROVIDER_OTHER = "other"
    PROVIDER_CHOICES = [
        (PROVIDER_TENCENT, "腾讯云"),
        (PROVIDER_ALIYUN, "阿里云"),
        (PROVIDER_HUAWEI, "华为云"),
        (PROVIDER_AWS, "AWS"),
        (PROVIDER_AZURE, "Azure"),
        (PROVIDER_GCP, "GCP"),
        (PROVIDER_SELF, "自建机房"),
        (PROVIDER_OTHER, "其他"),
    ]

    AUTH_KEY = "key"
    AUTH_PASSWORD = "password"
    AUTH_CHOICES = [
        (AUTH_KEY, "SSH 私钥"),
        (AUTH_PASSWORD, "密码"),
    ]

    OS_AUTO = "auto"
    OS_DEBIAN = "debian"
    OS_RHEL = "rhel"
    OS_ALPINE = "alpine"
    OS_OTHER = "other"
    OS_CHOICES = [
        (OS_AUTO, "自动识别"),
        (OS_DEBIAN, "Debian / Ubuntu"),
        (OS_RHEL, "RHEL / CentOS / Rocky / openEuler"),
        (OS_ALPINE, "Alpine"),
        (OS_OTHER, "其他"),
    ]

    STATUS_UNKNOWN = "unknown"
    STATUS_ONLINE = "online"
    STATUS_OFFLINE = "offline"
    STATUS_CHOICES = [
        (STATUS_UNKNOWN, "未检测"),
        (STATUS_ONLINE, "在线"),
        (STATUS_OFFLINE, "连接失败"),
    ]

    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="deploy_servers"
    )
    name = models.CharField(max_length=64)
    provider = models.CharField(
        max_length=16, choices=PROVIDER_CHOICES, default=PROVIDER_TENCENT
    )
    region = models.CharField(max_length=64, blank=True, default="")
    host = models.CharField(max_length=255)
    ssh_port = models.PositiveIntegerField(default=22)
    ssh_user = models.CharField(max_length=64, default="root")

    auth_type = models.CharField(
        max_length=16, choices=AUTH_CHOICES, default=AUTH_KEY
    )
    # 私钥内容或密码，加密落库
    credential_cipher = models.TextField(blank=True, default="")
    credential_hint = models.CharField(max_length=32, blank=True, default="")
    # TOFU：首次成功后记录 SHA256 指纹，之后不一致直接拒绝
    host_key_fingerprint = models.CharField(max_length=80, blank=True, default="")

    os_family = models.CharField(max_length=16, choices=OS_CHOICES, default=OS_AUTO)

    # 服务器侧坐标：一台机器上可以跑多条流水线，但默认目录一致
    work_root = models.CharField(max_length=255, default="/www/wwwroot/collab")
    web_root = models.CharField(max_length=255, default="/www/wwwroot/collab-web")
    deploy_dir = models.CharField(max_length=255, default="/www/wwwroot/deploy")
    # 已下发到该机器的部署脚本指纹；部署前比对，不一致就自动重下发
    skill_digest = models.CharField(max_length=32, blank=True, default="")
    # 该机器默认检出的仓库（初始化时 clone 到 work_root）；流水线可以覆盖
    repo_url = models.CharField(max_length=255, blank=True, default="")
    repo_branch = models.CharField(max_length=128, blank=True, default="main")
    service_name = models.CharField(max_length=64, default="collab-web")
    python_bin = models.CharField(max_length=255, default=".venv/bin/python")

    facts = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_UNKNOWN
    )
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=255, blank=True, default="")
    notes = models.CharField(max_length=255, blank=True, default="")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_deploy_servers",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "delivery_server"
        ordering = ["provider", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["team", "name"], name="uk_delivery_server_team_name"
            )
        ]
        indexes = [
            models.Index(fields=["team", "status"], name="idx_server_team_status")
        ]

    def __str__(self):
        return f"{self.name} ({self.ssh_user}@{self.host}:{self.ssh_port})"

    @property
    def has_credential(self):
        return bool(self.credential_cipher)

    def set_credential(self, plain):
        """空字符串表示不改动，None 表示清空。"""
        if plain is None:
            self.credential_cipher = ""
            self.credential_hint = ""
            return
        text = str(plain).strip()
        if not text:
            return
        self.credential_cipher = crypto.encrypt(text)
        if self.auth_type == self.AUTH_PASSWORD:
            self.credential_hint = "已设置密码"
        else:
            self.credential_hint = "已配置私钥"

    def get_credential(self):
        return crypto.decrypt(self.credential_cipher)


class Pipeline(models.Model):
    """一条流水线 = 一个可发布单元（某个项目 / 某个环境 / 某台服务器目录）。"""

    ENV_PRODUCTION = "production"
    ENV_STAGING = "staging"
    ENV_TEST = "test"
    ENV_CHOICES = [
        (ENV_PRODUCTION, "生产环境"),
        (ENV_STAGING, "预发环境"),
        (ENV_TEST, "测试环境"),
    ]

    STATUS_NEVER = "never"
    STATUS_RUNNING = "running"
    STATUS_SUCCESS = "success"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_NEVER, "未运行"),
        (STATUS_RUNNING, "运行中"),
        (STATUS_SUCCESS, "成功"),
        (STATUS_FAILED, "失败"),
    ]

    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="pipelines"
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pipelines",
    )
    # 为空表示在本机执行（平台与业务同机部署）；否则通过 SSH 在目标服务器执行
    server = models.ForeignKey(
        DeployServer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pipelines",
    )
    name = models.CharField(max_length=64)
    environment = models.CharField(
        max_length=16, choices=ENV_CHOICES, default=ENV_STAGING
    )
    description = models.CharField(max_length=255, blank=True, default="")

    # ---- 服务器侧坐标 ----
    # 服务器上代码检出目录；所有阶段默认在该目录下执行
    work_dir = models.CharField(max_length=255)
    repo_url = models.CharField(max_length=255, blank=True, default="")
    default_branch = models.CharField(max_length=128, default="main")
    # 生产分支：发布非该分支时前端会明确警告「会覆盖线上」
    production_branch = models.CharField(max_length=128, default="main")
    # 允许发布的分支（精确）与通配符；两者任一命中即放行，空表示只允许两条默认分支
    allowed_branches = models.JSONField(default=list, blank=True)
    allowed_branch_glob = models.JSONField(default=list, blank=True)

    # ---- 执行编排 ----
    # 阶段结构：{key, name, type: shell|http, command, timeout, expect, optional}
    stages = models.JSONField(default=list, blank=True)
    # 服务器上的部署脚本，供命令模板里的 {script} 占位；留空表示不使用
    engine_script = models.CharField(max_length=255, blank=True, default="")
    # 多站点/多目标拓扑里的目标名，供 {target} 占位与 --target 使用
    deploy_target = models.CharField(max_length=64, blank=True, default="")
    health_check_url = models.CharField(max_length=255, blank=True, default="")
    auto_rollback = models.BooleanField(default=True)
    # True 表示 auto_rollback=False 是引擎 manages_rollback 能力让位所致，换引擎后可恢复
    auto_rollback_yielded = models.BooleanField(default=False)
    enabled = models.BooleanField(default=True)

    # ---- 最近一次运行快照（列表页免连表） ----
    last_status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_NEVER
    )
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_operator = models.CharField(max_length=64, blank=True, default="")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_pipelines",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "delivery_pipeline"
        ordering = ["environment", "name"]
        indexes = [
            models.Index(fields=["team", "enabled"], name="idx_pipeline_team"),
            models.Index(fields=["project", "environment"], name="idx_pipeline_proj_env"),
        ]

    def __str__(self):
        return f"{self.name} ({self.environment})"

    def branch_whitelist(self):
        allow = [b for b in (self.allowed_branches or []) if b]
        if not allow:
            allow = [b for b in (self.default_branch, self.production_branch) if b]
        return allow

    def allows_branch(self, branch):
        from fnmatch import fnmatchcase

        if branch in self.branch_whitelist():
            return True
        return any(
            fnmatchcase(branch, pattern)
            for pattern in (self.allowed_branch_glob or [])
            if pattern
        )


class Deployment(models.Model):
    """一次流水线运行。失败/取消/超时都留痕，回滚会生成另一条记录。"""

    STATUS_QUEUED = "queued"
    STATUS_RUNNING = "running"
    STATUS_SUCCESS = "success"
    STATUS_FAILED = "failed"
    STATUS_CANCELED = "canceled"
    STATUS_TIMEOUT = "timeout"
    STATUS_CHOICES = [
        (STATUS_QUEUED, "排队中"),
        (STATUS_RUNNING, "部署中"),
        (STATUS_SUCCESS, "成功"),
        (STATUS_FAILED, "失败"),
        (STATUS_CANCELED, "已取消"),
        (STATUS_TIMEOUT, "超时"),
    ]
    ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)

    TRIGGER_MANUAL = "manual"
    TRIGGER_ROLLBACK = "rollback"
    TRIGGER_WEBHOOK = "webhook"
    TRIGGER_CHOICES = [
        (TRIGGER_MANUAL, "手动发布"),
        (TRIGGER_ROLLBACK, "失败回退"),
        (TRIGGER_WEBHOOK, "自动触发"),
    ]

    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="deployments"
    )
    pipeline = models.ForeignKey(
        Pipeline,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="deployments",
    )
    # 项目维度过滤与审计：即使流水线删除/改绑，也能按项目查到记录
    project = models.ForeignKey(
        Project,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="deployments",
    )
    # 流水线可能被删除/改名，审计展示用快照
    pipeline_name = models.CharField(max_length=64)
    environment = models.CharField(max_length=16, blank=True, default="")
    project_name = models.CharField(max_length=64, blank=True, default="")
    server_name = models.CharField(max_length=64, blank=True, default="")
    EXECUTOR_LOCAL = "local"
    EXECUTOR_SSH = "ssh"
    EXECUTOR_CHOICES = [
        (EXECUTOR_LOCAL, "本机执行"),
        (EXECUTOR_SSH, "SSH 远程执行"),
    ]
    executor = models.CharField(
        max_length=16, choices=EXECUTOR_CHOICES, default=EXECUTOR_LOCAL
    )

    branch = models.CharField(max_length=128)
    commit_before = models.CharField(max_length=64, blank=True, default="")
    commit_after = models.CharField(max_length=64, blank=True, default="")
    commit_subject = models.CharField(max_length=255, blank=True, default="")

    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_QUEUED
    )
    trigger = models.CharField(
        max_length=16, choices=TRIGGER_CHOICES, default=TRIGGER_MANUAL
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="deployments",
    )
    operator_name = models.CharField(max_length=64, blank=True, default="")

    # 每个阶段的实时状态：{key, name, status, started_at, finished_at, duration_ms, exit_code}
    stage_states = models.JSONField(default=list, blank=True)
    # 开始那一刻的阶段配置快照：运行期间改流水线不影响本次执行
    stages_snapshot = models.JSONField(default=list, blank=True)
    exit_code = models.IntegerField(null=True, blank=True)
    error_message = models.CharField(max_length=255, blank=True, default="")
    note = models.CharField(max_length=255, blank=True, default="")

    # 日志文件（只有文件名，根目录由 DELIVERY_LOG_ROOT 决定）
    log_file = models.CharField(max_length=64, blank=True, default="")
    log_lines = models.PositiveIntegerField(default=0)

    # 取消标记：跨进程可读，执行器每步前检查
    cancel_requested = models.BooleanField(default=False)
    # 这条记录是回滚产生的，避免失败回退递归
    rollback_of = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="rollbacks",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "delivery_deployment"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["team", "status"], name="idx_deploy_team_status"),
            models.Index(fields=["team", "created_at"], name="idx_deploy_team_time"),
            models.Index(
                fields=["team", "project", "created_at"], name="idx_deploy_team_proj"
            ),
            models.Index(
                fields=["pipeline", "created_at"], name="idx_deploy_pipeline_time"
            ),
        ]

    def __str__(self):
        return f"#{self.id} {self.pipeline_name} {self.branch} {self.status}"

    @property
    def is_active(self):
        return self.status in self.ACTIVE_STATUSES
