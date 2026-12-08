"""账号注册用的两张表：邀请链接与邮箱验证码。

两处都只落不可逆摘要：邀请 token 存 SHA-256，验证码用 Django 口令哈希，
数据库被拖走也拿不到可直接使用的凭据。
"""

import hashlib

from django.conf import settings
from django.db import models
from django.utils import timezone

# 邀请只能给出这三类角色；创建者（owner）不通过邀请产生
INVITE_ROLE_CHOICES = [
    ("admin", "管理员"),
    ("acceptor", "验收负责人"),
    ("member", "成员"),
]


class RegistrationInvite(models.Model):
    """一条邀请 = 一次入队资格，token 原文只在创建时返回一次。"""

    team = models.ForeignKey(
        "teams.Team",
        on_delete=models.CASCADE,
        related_name="registration_invites",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    role = models.CharField(
        max_length=16, choices=INVITE_ROLE_CHOICES, default="member"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_registration_invites",
    )
    expires_at = models.DateTimeField()
    used_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="used_registration_invites",
    )
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "registration_invite"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["team", "used_at"], name="idx_invite_team_used")
        ]

    @staticmethod
    def hash_token(raw):
        return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()

    @property
    def is_used(self):
        return self.used_at is not None

    def is_expired(self):
        return self.expires_at <= timezone.now()

    def is_valid(self):
        return not self.is_used and not self.is_expired()

    def __str__(self):
        if self.is_used:
            state = "used"
        else:
            state = "expired" if self.is_expired() else "active"
        return f"{self.team_id}:{self.role}:{state}"


class EmailVerificationCode(models.Model):
    """一次性邮箱验证码；同一邮箱保留历史记录，便于限频与排障。"""

    PURPOSE_REGISTER = "register"
    PURPOSE_CHOICES = [(PURPOSE_REGISTER, "注册")]

    email = models.EmailField()
    code_hash = models.CharField(max_length=128)
    purpose = models.CharField(
        max_length=16, choices=PURPOSE_CHOICES, default=PURPOSE_REGISTER
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "email_verification_code"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["email", "-created_at"], name="idx_code_email_created")
        ]

    def __str__(self):
        return f"{self.email}:{self.purpose}:{'used' if self.used_at else 'active'}"
