from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone


class Team(models.Model):
    name = models.CharField(max_length=64)
    # 单号前缀：大写字母数字，创建后不可改，否则历史单号与已复制的 commit 标题对不上
    slug = models.CharField(max_length=16, unique=True)
    # 团队绑定的 Git 仓库地址；只存地址，不连 Git、不记录凭证
    git_repo_url = models.CharField(max_length=255, blank=True, default="")
    # 团队评审规则：一行一条，随 AI 评审 prompt 下发（人工沉淀的必须项/禁止项）
    review_rules = models.TextField(blank=True, default="")
    # 团队统一邀请码：凭邀请链接注册时还要填它，链接被转发也不能直接入队。
    # 只存口令哈希（原文在生成时返回一次），为空表示未设置。
    invite_code_hash = models.CharField(max_length=128, blank=True, default="")
    invite_code_updated_at = models.DateTimeField(null=True, blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_teams",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "team"
        ordering = ["id"]

    def __str__(self):
        return f"{self.slug} {self.name}"

    @property
    def has_invite_code(self):
        return bool(self.invite_code_hash)

    def set_invite_code(self, plain):
        """空值表示停用邀请码。"""
        text = (plain or "").strip().upper()
        if not text:
            self.invite_code_hash = ""
            self.invite_code_updated_at = None
            return
        self.invite_code_hash = make_password(text)
        self.invite_code_updated_at = timezone.now()

    def check_invite_code(self, plain):
        """未设置邀请码时视为不校验（兼容还没配置的老团队）。"""
        if not self.invite_code_hash:
            return True
        return check_password((plain or "").strip().upper(), self.invite_code_hash)


class TeamMember(models.Model):
    ROLE_OWNER = "owner"
    ROLE_ADMIN = "admin"
    ROLE_ACCEPTOR = "acceptor"
    ROLE_MEMBER = "member"
    ROLE_CHOICES = [
        (ROLE_OWNER, "创建者"),
        (ROLE_ADMIN, "管理员"),
        (ROLE_ACCEPTOR, "验收负责人"),
        (ROLE_MEMBER, "成员"),
    ]

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=16, choices=ROLE_CHOICES, default=ROLE_MEMBER)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "team_member"
        constraints = [
            models.UniqueConstraint(fields=["team", "user"], name="uk_team_user")
        ]
        indexes = [models.Index(fields=["user"], name="idx_team_member_user")]

    def __str__(self):
        return f"{self.team_id}:{self.user_id}:{self.role}"


class TeamCounter(models.Model):
    """每个团队一行；取号时用行锁，保证团队内编号不撞。"""

    team = models.OneToOneField(
        Team, primary_key=True, on_delete=models.CASCADE, related_name="counter"
    )
    last_no = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "team_counter"

    def __str__(self):
        return f"{self.team_id}:{self.last_no}"
