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
    kind = models.CharField(
        max_length=16, choices=KIND_CHOICES, default=KIND_CODE_REVIEW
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
