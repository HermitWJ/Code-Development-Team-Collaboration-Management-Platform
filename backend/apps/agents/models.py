"""Agent 接入配置：把「AI」抽象成可插拔的 agent。

- 一个团队可以接多个 agent，按 kind 区分用途（代码评审 / PR 说明生成 / 通用）；
- 页面自助配置，不用改环境变量重启服务；
- 密钥加密落库，接口只返回掩码；
- 平台不绑定厂商：只要兼容 OpenAI /chat/completions 就能接。
"""

from django.conf import settings
from django.db import models

from apps.agents import crypto


class Agent(models.Model):
    KIND_CODE_REVIEW = "code_review"
    KIND_PR_ASSISTANT = "pr_assistant"
    KIND_GENERAL = "general"
    KIND_CHOICES = [
        (KIND_CODE_REVIEW, "代码评审"),
        (KIND_PR_ASSISTANT, "PR 说明生成"),
        (KIND_GENERAL, "通用问答"),
    ]

    PROVIDER_OPENAI = "openai_compat"
    PROVIDER_DEEPSEEK = "deepseek"
    PROVIDER_HUNYUAN = "hunyuan"
    PROVIDER_FIXTURE = "fixture"
    PROVIDER_CHOICES = [
        (PROVIDER_OPENAI, "OpenAI 兼容接口"),
        (PROVIDER_DEEPSEEK, "DeepSeek"),
        (PROVIDER_HUNYUAN, "腾讯混元"),
        (PROVIDER_FIXTURE, "本地桩（仅联调）"),
    ]
    DEFAULT_BASE_URLS = {
        PROVIDER_OPENAI: "https://api.openai.com/v1",
        PROVIDER_DEEPSEEK: "https://api.deepseek.com",
        PROVIDER_HUNYUAN: "https://api.hunyuan.cloud.tencent.com/v1",
    }
    # 前端"选了厂商就自动带出地址与模型"用，避免让人手输
    PROVIDER_PRESETS = {
        PROVIDER_DEEPSEEK: {
            "label": "DeepSeek",
            "base_url": "https://api.deepseek.com",
            "models": ["deepseek-flash", "deepseek-v4-pro"],
            "note": "Key 放在环境变量 AI_API_KEY 时，智能体可以不单独填写",
        },
        PROVIDER_OPENAI: {
            "label": "OpenAI 兼容",
            "base_url": "https://api.openai.com/v1",
            "models": ["gpt-4o-mini", "gpt-4o"],
            "note": "任何兼容 /chat/completions 的端点都能接",
        },
        PROVIDER_HUNYUAN: {
            "label": "腾讯混元",
            "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
            "models": ["hunyuan-turbos-latest"],
            "note": "",
        },
        PROVIDER_FIXTURE: {
            "label": "本地桩",
            "base_url": "",
            "models": ["fixture"],
            "note": "不调用真实模型，仅用于联调与烟测",
        },
    }

    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="agents"
    )
    name = models.CharField(max_length=64)
    # 英文名：团队内唯一，供接口与使用渠道引用（3~16 位小写字母数字与减号）
    slug = models.CharField(max_length=16, blank=True, default="")
    description = models.TextField(blank=True, default="")
    tags = models.JSONField(default=list, blank=True)
    business = models.CharField(max_length=64, blank=True, default="")
    # 角色设定 / 系统提示词：智能体之所以是"智能体"而不是"一套模型凭据"
    prompt = models.TextField(blank=True, default="")
    # 16 位放不下 requirement_review 这类预置值，自定义场景也需要空间
    kind = models.CharField(
        max_length=32, choices=KIND_CHOICES, default=KIND_CODE_REVIEW
    )
    provider = models.CharField(
        max_length=24, choices=PROVIDER_CHOICES, default=PROVIDER_DEEPSEEK
    )
    base_url = models.CharField(max_length=255, blank=True, default="")
    model = models.CharField(max_length=64, blank=True, default="")
    # 密钥：加密存储；key_hint 只用于页面回显，任何接口都不返回原文
    api_key_cipher = models.TextField(blank=True, default="")
    key_hint = models.CharField(max_length=32, blank=True, default="")
    # 采样温度、步数、超时等；缺省走 apps.ai_review.config
    params = models.JSONField(default=dict, blank=True)
    enabled = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    # 发布状态：草稿只有创建者能看到和使用，发布后才进对应场景的选择器
    STATUS_DRAFT = "draft"
    STATUS_PUBLISHED = "published"
    STATUS_ARCHIVED = "archived"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "草稿"),
        (STATUS_PUBLISHED, "已发布"),
        (STATUS_ARCHIVED, "已归档"),
    ]
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT
    )
    published_at = models.DateTimeField(null=True, blank=True)
    # 使用范围：本空间（团队）可见；后续可扩展为跨团队共享
    VISIBILITY_TEAM = "team"
    VISIBILITY_CHOICES = [(VISIBILITY_TEAM, "本空间内可见")]
    visibility = models.CharField(
        max_length=16, choices=VISIBILITY_CHOICES, default=VISIBILITY_TEAM
    )
    # 执行位置：内嵌（本系统通用循环）/ 外部智能体平台
    RUNTIME_EMBEDDED = "embedded"
    RUNTIME_REMOTE = "remote"
    RUNTIME_CHOICES = [
        (RUNTIME_EMBEDDED, "内嵌运行"),
        (RUNTIME_REMOTE, "外部智能体平台"),
    ]
    runtime = models.CharField(
        max_length=16, choices=RUNTIME_CHOICES, default=RUNTIME_EMBEDDED
    )
    # 外部平台地址与令牌：令牌加密存储，接口只回显掩码
    platform_endpoint = models.CharField(max_length=255, blank=True, default="")
    platform_token_cipher = models.TextField(blank=True, default="")
    # 草稿规格：智能体的指令、工具授权、输出契约、限额都在这里
    spec = models.JSONField(default=dict, blank=True)
    # 当前生效版本：发布后运行一律以该版本为准
    active_version = models.ForeignKey(
        "agents.AgentVersion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # 是否可授权给其他成员使用
    authorizable = models.BooleanField(default=True)
    star_count = models.PositiveIntegerField(default=0)
    use_count = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=200, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_agents",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "agent"
        ordering = ["kind", "-is_default", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["team", "name"], name="uk_agent_team_name"
            )
        ]
        indexes = [
            models.Index(fields=["team", "status"], name="idx_agent_team_status"),
            models.Index(fields=["team", "kind", "slug"], name="idx_agent_team_slug"),
        ]

    def __str__(self):
        return f"{self.team_id}:{self.name}"

    @property
    def has_key(self):
        return bool(self.api_key_cipher)

    @property
    def is_published(self):
        return self.status == self.STATUS_PUBLISHED and self.enabled

    def set_api_key(self, plain):
        """空字符串表示"不改动"，传 None 才是清空。"""
        if plain is None:
            self.api_key_cipher = ""
            self.key_hint = ""
            return
        text = str(plain).strip()
        if not text:
            return
        self.api_key_cipher = crypto.encrypt(text)
        self.key_hint = crypto.hint(text)

    def get_api_key(self):
        return crypto.decrypt(self.api_key_cipher)

    @property
    def has_platform_token(self):
        return bool(self.platform_token_cipher)

    def set_platform_token(self, plain):
        """外部平台令牌：空串表示不改动，None 表示清空。"""
        if plain is None:
            self.platform_token_cipher = ""
            return
        text = str(plain).strip()
        if not text:
            return
        self.platform_token_cipher = crypto.encrypt(text)

    def get_platform_token(self):
        return crypto.decrypt(self.platform_token_cipher)

    @property
    def resolved_base_url(self):
        return (self.base_url or self.DEFAULT_BASE_URLS.get(self.provider, "")).rstrip(
            "/"
        )

    def save(self, *args, **kwargs):
        # 同一团队同一 kind 只保留一个默认
        if self.is_default:
            Agent.objects.filter(team_id=self.team_id, kind=self.kind).exclude(
                pk=self.pk
            ).update(is_default=False)
        super().save(*args, **kwargs)


class AgentStar(models.Model):
    """收藏：只是个人列表标记，不影响谁有权使用。"""

    agent = models.ForeignKey(
        Agent, on_delete=models.CASCADE, related_name="stars"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="starred_agents",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "agent_star"
        constraints = [
            models.UniqueConstraint(
                fields=["agent", "user"], name="uk_agent_star"
            )
        ]
        indexes = [models.Index(fields=["user"], name="idx_agent_star_user")]

    def __str__(self):
        return f"{self.agent_id}:{self.user_id}"


class PromptTemplate(models.Model):
    """团队系统提示词模板：智能体配置时的可复用起手稿。

    与「场景预置模板」的区别：预置模板写在代码里，只提供默认建议；
    本表是团队自己的资产，可增删改，编辑智能体时按场景筛选套用。
    """

    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="prompt_templates"
    )
    name = models.CharField(max_length=64)
    # 场景只做归类与筛选，不构成白名单：允许自定义场景名
    scene = models.CharField(max_length=32, blank=True, default="")
    description = models.CharField(max_length=200, blank=True, default="")
    content = models.TextField(blank=True, default="")
    tags = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_prompt_templates",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "agent_prompt_template"
        ordering = ["scene", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["team", "name"], name="uk_prompt_template_team_name"
            )
        ]
        indexes = [
            models.Index(
                fields=["team", "scene"], name="idx_prompt_template_team_scene"
            )
        ]

    def __str__(self):
        return f"{self.team_id}:{self.name}"


class CapabilityModule(models.Model):
    """能力模块：把一类能力打包成可复用的功能块。

    模块按类型分：MCP 模块挂一组 MCP 接口，Skill 模块引用一个技能包/脚本，
    其他模块先只承载提示词。智能体配置不再逐个勾工具、逐段写提示词，而是
    引用若干模块；运行时把模块的工具并入白名单、模块提示词并入系统提示词。
    """

    KIND_MCP = "mcp"
    KIND_SKILL = "skill"
    KIND_OTHER = "other"
    KIND_CHOICES = [
        (KIND_MCP, "MCP 模块"),
        (KIND_SKILL, "Skill 模块"),
        (KIND_OTHER, "其他模块"),
    ]

    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="capability_modules"
    )
    name = models.CharField(max_length=64)
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, default=KIND_MCP)
    slug = models.CharField(max_length=32, blank=True, default="")
    summary = models.CharField(max_length=200, blank=True, default="")
    # 模块自带的一段提示词：写清楚「这个模块要求模型怎么用这些能力」
    prompt = models.TextField(blank=True, default="")
    # MCP 模块：只存工具名，保存时按 catalog.TOOL_BY_NAME 校验，废弃工具自动剔除
    tools = models.JSONField(default=list, blank=True)
    # Skill 模块：技能标识（如 collab-deploy），供运行时/外部平台识别
    skill_ref = models.CharField(max_length=200, blank=True, default="")
    max_calls = models.PositiveSmallIntegerField(default=8)
    enabled = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_capability_modules",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "agent_capability_module"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["team", "name"], name="uk_capability_module_team_name"
            )
        ]
        indexes = [
            models.Index(fields=["team", "enabled"], name="idx_module_team_enabled")
        ]

    def __str__(self):
        return f"{self.team_id}:{self.name}"

    def save(self, *args, **kwargs):
        if not self.slug:
            import uuid

            self.slug = f"mod-{uuid.uuid4().hex[:8]}"
        super().save(*args, **kwargs)

    def as_spec_module(self):
        """转成 Spec.modules 里的一项（发布快照会固化成这个结构）。"""
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "slug": self.slug,
            "prompt": self.prompt or "",
            "tools": list(self.tools or []),
            "skill_ref": self.skill_ref or "",
            "max_calls": self.max_calls,
        }


class AgentVersion(models.Model):
    """发布快照：规格一旦发布就不可变，运行侧按版本钉住。

    - 同一智能体的版本号只增不减；
    - checksum 相同不重复建版本，避免「点两次发布就多一版」；
    - 历史版本不随草稿修改而变，度量可以按版本对比。
    """

    agent = models.ForeignKey(
        Agent, on_delete=models.CASCADE, related_name="versions"
    )
    # version 是内部单调序号，用于排序；对外展示用 major.minor
    version = models.PositiveIntegerField(default=1)
    major = models.PositiveIntegerField(default=1)
    minor = models.PositiveIntegerField(default=0)
    spec = models.JSONField(default=dict, blank=True)
    checksum = models.CharField(max_length=64, blank=True, default="")
    note = models.CharField(max_length=200, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="agent_versions",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "agent_version"
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["agent", "version"], name="uk_agent_version"
            ),
            models.UniqueConstraint(
                fields=["agent", "major", "minor"],
                name="uk_agent_version_label",
            ),
        ]
        indexes = [
            models.Index(
                fields=["agent", "version"], name="idx_agent_version_agent"
            )
        ]

    def __str__(self):
        return f"{self.agent_id}:v{self.major}.{self.minor}"

    @property
    def label(self):
        return f"{self.major}.{self.minor}"


class AgentInvocation(models.Model):
    """一次智能体调用：跨场景的度量与审计主表。

    与 AIReviewRun 的区别：AIReviewRun 是「评审业务对象」，本表是
    「智能体运行时账本」。两者通过 review_run 关联，同一轮评审既能看
    业务结论，也能看 token、耗时、工具调用与成本。
    """

    STATUS_RUNNING = "running"
    STATUS_DONE = "done"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_RUNNING, "执行中"),
        (STATUS_DONE, "已完成"),
        (STATUS_FAILED, "失败"),
        (STATUS_CANCELLED, "已取消"),
    ]

    agent = models.ForeignKey(
        Agent,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invocations",
    )
    version = models.ForeignKey(
        AgentVersion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invocations",
    )
    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="agent_invocations"
    )
    scene = models.CharField(max_length=32, blank=True, default="")
    mode = models.CharField(max_length=16, blank=True, default="")
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_RUNNING
    )
    verdict = models.CharField(max_length=32, blank=True, default="")
    change_set = models.ForeignKey(
        "code.ChangeSet",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="agent_invocations",
    )
    review_run = models.ForeignKey(
        "ai_review.AIReviewRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invocations",
    )
    tokens_in = models.PositiveIntegerField(default=0)
    tokens_out = models.PositiveIntegerField(default=0)
    tokens_total = models.PositiveIntegerField(default=0)
    steps = models.PositiveSmallIntegerField(default=0)
    tool_calls = models.PositiveSmallIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    cost_estimate = models.FloatField(default=0)
    error = models.CharField(max_length=500, blank=True, default="")
    input_summary = models.CharField(max_length=300, blank=True, default="")
    trace = models.JSONField(default=list, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "agent_invocation"
        ordering = ["-id"]
        indexes = [
            models.Index(
                fields=["agent", "created_at"], name="idx_invocation_agent"
            ),
            models.Index(
                fields=["team", "scene", "created_at"],
                name="idx_invocation_team_scene",
            ),
            models.Index(fields=["status"], name="idx_invocation_status"),
        ]

    def __str__(self):
        return f"{self.agent_id or 0}:{self.status}:{self.id}"


class ToolCallLog(models.Model):
    """工具调用流水：先内存聚合，调用结束后批量落库，避免评审中途写库。"""

    invocation = models.ForeignKey(
        AgentInvocation,
        on_delete=models.CASCADE,
        related_name="tool_logs",
    )
    tool = models.CharField(max_length=64)
    ok = models.BooleanField(default=True)
    denied = models.BooleanField(default=False)
    latency_ms = models.PositiveIntegerField(default=0)
    result_bytes = models.PositiveIntegerField(default=0)
    args_digest = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "agent_tool_call"
        ordering = ["-id"]
        indexes = [
            models.Index(
                fields=["invocation", "tool"], name="idx_tool_call_invocation"
            ),
            models.Index(fields=["tool"], name="idx_tool_call_tool"),
        ]

    def __str__(self):
        return f"{self.invocation_id}:{self.tool}"
