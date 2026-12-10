"""个人访问令牌（PAT）的签发与校验。

格式：mcp_<12位前缀>_<43位随机串>
- 前缀明文入库，用于定位与页面识别；
- 随机串只存 SHA-256，原文仅在创建时返回一次；
- 团队与用户从令牌取，绝不读请求体里的 team_id。
"""

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.utils import timezone

from apps.common.permissions import get_membership
from apps.mcp.models import McpToken

PREFIX_BYTES = 6  # 12 位十六进制
SECRET_BYTES = 32  # token_urlsafe 后 43 位
MAX_TOKEN_NAME = 64


class McpAuthError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _digest(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def issue_token(team, user, name, scopes, ttl_hours):
    prefix = secrets.token_hex(PREFIX_BYTES)
    secret = secrets.token_urlsafe(SECRET_BYTES)
    token = McpToken.objects.create(
        team=team,
        user=user,
        name=(name or "未命名令牌")[:MAX_TOKEN_NAME],
        prefix=prefix,
        secret_hash=_digest(secret),
        scopes=list(dict.fromkeys(scopes or [])),
        expires_at=timezone.now() + timedelta(hours=int(ttl_hours)),
    )
    return token, f"mcp_{prefix}_{secret}"


def parse_bearer(header):
    text = (header or "").strip()
    if not text.lower().startswith("bearer "):
        raise McpAuthError("MISSING_TOKEN", "缺少 Authorization: Bearer <token>")
    raw = text[7:].strip()
    if not raw:
        raise McpAuthError("MISSING_TOKEN", "缺少 MCP 令牌")
    return raw


def authenticate(header):
    """返回 (token, membership)；任何一步失败都抛 McpAuthError。"""
    raw = parse_bearer(header)
    parts = raw.split("_", 2)
    if len(parts) != 3 or parts[0] != "mcp":
        raise McpAuthError("INVALID_TOKEN", "令牌格式不正确")
    _, prefix, secret = parts
    if not prefix or not secret:
        raise McpAuthError("INVALID_TOKEN", "令牌格式不正确")

    token = (
        McpToken.objects.select_related("team", "user")
        .filter(prefix=prefix, revoked_at__isnull=True)
        .first()
    )
    if token is None:
        raise McpAuthError("INVALID_TOKEN", "令牌不存在或已吊销")
    if not hmac.compare_digest(token.secret_hash, _digest(secret)):
        raise McpAuthError("INVALID_TOKEN", "令牌校验失败")
    if token.expires_at <= timezone.now():
        raise McpAuthError("TOKEN_EXPIRED", "令牌已过期，请重新生成")
    if not token.user.is_active:
        raise McpAuthError("USER_DISABLED", "令牌所属用户已停用")

    membership = get_membership(token.user, token.team_id)
    if membership is None:
        raise McpAuthError("NOT_TEAM_MEMBER", "令牌所属用户已不在该团队")

    # 每次调用刷新最近使用时间；失败不影响本次调用
    McpToken.objects.filter(id=token.id).update(last_used_at=timezone.now())
    return token, membership
