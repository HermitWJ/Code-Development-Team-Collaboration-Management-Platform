"""MCP 外接的账本：令牌、调用流水、幂等键。

三条边界：
1. 令牌原文只在生成时返回一次，库里只留前缀与摘要；
2. 调用流水按次落库，拒绝与失败也要留痕；
3. 幂等键按「令牌 + 工具 + key」唯一，重复提交返回首次结果。
"""

from django.conf import settings
from django.db import models


class McpToken(models.Model):
    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="mcp_tokens"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mcp_tokens",
    )
    name = models.CharField(max_length=64)
    prefix = models.CharField(max_length=16, unique=True)
    secret_hash = models.CharField(max_length=64)
    scopes = models.JSONField(default=list, blank=True)
    expires_at = models.DateTimeField()
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "mcp_token"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["team", "user"], name="idx_mcp_token_team_user"),
            models.Index(
                fields=["user", "-created_at"], name="idx_mcp_token_user_time"
            ),
        ]

    def __str__(self):
        return f"{self.prefix} {self.name}"

    @property
    def is_revoked(self):
        return self.revoked_at is not None


class McpInvocation(models.Model):
    token = models.ForeignKey(
        McpToken, on_delete=models.CASCADE, related_name="invocations"
    )
    team = models.ForeignKey(
        "teams.Team", on_delete=models.CASCADE, related_name="mcp_invocations"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mcp_invocations",
    )
    endpoint = models.CharField(max_length=16)
    tool = models.CharField(max_length=64, blank=True, default="")
    ok = models.BooleanField(default=False)
    denied = models.BooleanField(default=False)
    error_code = models.CharField(max_length=64, blank=True, default="")
    latency_ms = models.PositiveIntegerField(default=0)
    arg_bytes = models.PositiveIntegerField(default=0)
    result_bytes = models.PositiveIntegerField(default=0)
    client_name = models.CharField(max_length=64, blank=True, default="")
    ip = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "mcp_invocation"
        ordering = ["-id"]
        indexes = [
            models.Index(
                fields=["token", "-created_at"], name="idx_mcp_call_token_time"
            ),
            models.Index(
                fields=["team", "-created_at"], name="idx_mcp_call_team_time"
            ),
            models.Index(fields=["tool"], name="idx_mcp_call_tool"),
        ]

    def __str__(self):
        return f"{self.endpoint}.{self.tool} ok={self.ok}"


class McpIdempotency(models.Model):
    token = models.ForeignKey(
        McpToken, on_delete=models.CASCADE, related_name="idempotency_keys"
    )
    tool = models.CharField(max_length=64)
    key = models.CharField(max_length=80)
    request_digest = models.CharField(max_length=64)
    response_json = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "mcp_idempotency"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["token", "tool", "key"], name="uk_mcp_idem_token_tool_key"
            )
        ]
        indexes = [models.Index(fields=["created_at"], name="idx_mcp_idem_time")]

    def __str__(self):
        return f"{self.tool}:{self.key}"
