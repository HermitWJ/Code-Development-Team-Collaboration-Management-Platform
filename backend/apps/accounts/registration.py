"""注册业务：邮箱验证码注册与邀请链接注册。

两条通道共用一套账号创建规则；发信失败不吞异常，直接给出可操作提示，
避免用户以为"验证码已发送"却永远收不到。
"""

import hashlib
import logging
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, make_password
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import (
    INVITE_ROLE_CHOICES,
    EmailVerificationCode,
    RegistrationInvite,
    TeamAdminKey,
    UserProfile,
)
from apps.common.exceptions import ApiError

logger = logging.getLogger(__name__)

USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
INVITE_ROLES = {choice[0] for choice in INVITE_ROLE_CHOICES}

SEND_COOLDOWN_SECONDS = 60
MAX_SENDS_PER_HOUR = 5
MAX_ATTEMPTS = 5

# 团队邀请码：去掉 0/O/1/I 这类容易看错的字符，8 位足够（32^8 组合）
TEAM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
TEAM_CODE_LENGTH = 8
# 团队管理员密钥：一次性"开团资格"，16 位（80 bit）
ADMIN_KEY_LENGTH = 16

# 中国大陆手机号：1 开头，第二位 3-9，共 11 位
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")


def normalize_phone(value):
    """去掉空格、短横线与 +86 / 86 前缀，返回纯号码。"""
    text = re.sub(r"[\s\-()]", "", str(value or ""))
    if text.startswith("+86"):
        text = text[3:]
    elif text.startswith("86") and len(text) == 13:
        text = text[2:]
    return text


def generate_team_code(team):
    """重新生成团队统一邀请码，返回明文（库里只存哈希）。"""
    code = "".join(secrets.choice(TEAM_CODE_ALPHABET) for _ in range(TEAM_CODE_LENGTH))
    team.set_invite_code(code)
    team.save(update_fields=["invite_code_hash", "invite_code_updated_at"])
    return code


def _admin_key_hash(raw):
    return hashlib.sha256((raw or "").strip().upper().encode("utf-8")).hexdigest()


def create_team_admin_key(created_by):
    """平台超管发放"团队管理员"资格密钥，返回 (记录, 密钥原文)。

    密钥不绑定团队：持有者注册后获得创建团队的资格，团队名与单号前缀由他自己定。
    """
    raw = "".join(secrets.choice(TEAM_CODE_ALPHABET) for _ in range(ADMIN_KEY_LENGTH))
    record = TeamAdminKey.objects.create(
        token_hash=_admin_key_hash(raw), created_by=created_by
    )
    return record, raw


def get_admin_key(raw):
    record = TeamAdminKey.objects.filter(token_hash=_admin_key_hash(raw)).first()
    if record is None:
        raise ApiError(404, "ADMIN_KEY_NOT_FOUND", "管理员密钥无效")
    return record


@transaction.atomic
def redeem_admin_key(raw, username, email, phone, password):
    """凭管理员密钥注册：建号并标记为团队管理员（之后可自建团队）。"""
    record = (
        TeamAdminKey.objects.select_for_update()
        .filter(token_hash=_admin_key_hash(raw))
        .first()
    )
    if record is None:
        raise ApiError(404, "ADMIN_KEY_NOT_FOUND", "管理员密钥无效")
    if record.is_used:
        raise ApiError(410, "ADMIN_KEY_USED", "该管理员密钥已被使用")

    user = register_user(username, email, phone, password, is_team_admin=True)
    record.used_by = user
    record.used_at = timezone.now()
    record.save(update_fields=["used_by", "used_at"])
    return user


def code_ttl_minutes():
    return int(getattr(settings, "REGISTRATION_CODE_TTL_MINUTES", 5))


def email_registration_enabled():
    return bool(getattr(settings, "REGISTRATION_EMAIL_ENABLED", False))


def invite_ttl_days():
    return int(getattr(settings, "REGISTRATION_INVITE_TTL_DAYS", 7))


def _require_email_channel():
    if not email_registration_enabled():
        raise ApiError(
            400,
            "REGISTRATION_CLOSED",
            "平台未开启邮箱注册，请向团队管理员索取邀请链接",
        )


def issue_email_code(email):
    """发一封 6 位验证码；新码生效时旧码立即作废。"""
    _require_email_channel()
    email = (email or "").strip().lower()
    now = timezone.now()

    latest = (
        EmailVerificationCode.objects.filter(
            email=email, purpose=EmailVerificationCode.PURPOSE_REGISTER
        )
        .order_by("-id")
        .first()
    )
    if latest is not None:
        waited = (now - latest.created_at).total_seconds()
        if waited < SEND_COOLDOWN_SECONDS:
            wait = int(SEND_COOLDOWN_SECONDS - waited) + 1
            raise ApiError(
                429, "CODE_TOO_FREQUENT", f"验证码发送过于频繁，请 {wait} 秒后再试"
            )

    hour_ago = now - timedelta(hours=1)
    sent = EmailVerificationCode.objects.filter(
        email=email, created_at__gte=hour_ago
    ).count()
    if sent >= MAX_SENDS_PER_HOUR:
        raise ApiError(429, "CODE_QUOTA_EXCEEDED", "该邮箱一小时内验证码次数已达上限")

    # 旧码一次性作废，避免新旧两个码都能用
    EmailVerificationCode.objects.filter(
        email=email, used_at__isnull=True
    ).update(used_at=now)

    code = f"{secrets.randbelow(1000000):06d}"
    record = EmailVerificationCode.objects.create(
        email=email,
        code_hash=make_password(code),
        expires_at=now + timedelta(minutes=code_ttl_minutes()),
    )

    subject = "【协作平台】注册验证码"
    body = (
        f"你的注册验证码是 {code}，{code_ttl_minutes()} 分钟内有效。\n\n"
        "如非本人操作，请忽略本邮件。"
    )
    try:
        send_mail(
            subject,
            body,
            settings.DEFAULT_FROM_EMAIL,
            [email],
            fail_silently=False,
        )
    except Exception as exc:  # noqa: BLE001 - 发信失败要转成可读提示
        record.used_at = timezone.now()
        record.save(update_fields=["used_at"])
        logger.warning("注册验证码发送失败：%s", exc)
        raise ApiError(
            502,
            "EMAIL_SEND_FAILED",
            "验证码邮件发送失败，请稍后重试；也可以向管理员索取邀请链接",
        ) from exc
    return record


def verify_email_code(email, code):
    """校验并消费验证码；错误次数超限后必须重新获取。"""
    _require_email_channel()
    email = (email or "").strip().lower()
    code = (code or "").strip()
    now = timezone.now()
    record = (
        EmailVerificationCode.objects.filter(
            email=email,
            purpose=EmailVerificationCode.PURPOSE_REGISTER,
            used_at__isnull=True,
        )
        .order_by("-id")
        .first()
    )
    if record is None or record.expires_at <= now:
        raise ApiError(400, "CODE_INVALID", "验证码已失效，请重新获取")
    if record.attempts >= MAX_ATTEMPTS:
        raise ApiError(400, "CODE_INVALID", "验证码错误次数过多，请重新获取")
    if not check_password(code, record.code_hash):
        record.attempts += 1
        record.save(update_fields=["attempts"])
        raise ApiError(400, "CODE_INVALID", "验证码不正确")
    record.used_at = now
    record.save(update_fields=["used_at"])
    return True


def validate_registration(username, email, phone, password):
    """统一校验：用户名格式、邮箱与手机号合法性/唯一性、口令强度。"""
    username = (username or "").strip()
    email = (email or "").strip().lower()
    phone = normalize_phone(phone)
    if not USERNAME_RE.fullmatch(username):
        raise ApiError(
            400, "USERNAME_INVALID", "用户名需 3-32 位，只允许字母、数字、. _ -"
        )
    if not email:
        raise ApiError(400, "EMAIL_REQUIRED", "请填写邮箱")
    if not PHONE_RE.fullmatch(phone):
        raise ApiError(400, "PHONE_INVALID", "手机号不合法：请填 11 位大陆手机号")
    if len(password or "") < 8:
        raise ApiError(400, "PASSWORD_TOO_WEAK", "密码至少 8 位")
    if password.isdigit() or password.lower() == username.lower():
        raise ApiError(400, "PASSWORD_TOO_WEAK", "密码不能是纯数字或与用户名相同")

    User = get_user_model()
    if User.objects.filter(username__iexact=username).exists():
        raise ApiError(409, "USERNAME_TAKEN", "该用户名已被占用")
    if User.objects.filter(email__iexact=email).exists():
        raise ApiError(409, "EMAIL_TAKEN", "该邮箱已注册，请直接登录")
    if UserProfile.objects.filter(phone=phone).exists():
        raise ApiError(409, "PHONE_TAKEN", "该手机号已注册，请直接登录")
    return username, email, phone


def register_user(username, email, phone, password, is_team_admin=False):
    username, email, phone = validate_registration(username, email, phone, password)
    user = get_user_model().objects.create_user(
        username=username, email=email, password=password
    )
    UserProfile.objects.create(
        user=user, phone=phone, is_team_admin=is_team_admin
    )
    return user


def register_with_email_code(username, email, phone, password, code):
    """邮箱验证码注册：先做唯一性预检，避免验证码被无谓消耗。"""
    try:
        validate_registration(username, email, phone, password)
        verify_email_code(email, code)
        with transaction.atomic():
            return register_user(username, email, phone, password)
    except IntegrityError as exc:  # 并发撞唯一键时的兜底
        raise ApiError(
            409, "ACCOUNT_TAKEN", "用户名、邮箱或手机号已被占用"
        ) from exc


def create_invite(team, role, created_by):
    """生成邀请，返回 (记录, token 原文)。原文不落库，只在这里返回一次。"""
    if role not in INVITE_ROLES:
        raise ApiError(400, "ROLE_NOT_ALLOWED", "邀请角色只能是管理员、验收负责人或成员")
    raw = secrets.token_urlsafe(32)
    invite = RegistrationInvite.objects.create(
        team=team,
        role=role,
        token_hash=RegistrationInvite.hash_token(raw),
        created_by=created_by,
        expires_at=timezone.now() + timedelta(days=invite_ttl_days()),
    )
    return invite, raw


def get_invite_by_token(raw):
    invite = (
        RegistrationInvite.objects.select_related("team")
        .filter(token_hash=RegistrationInvite.hash_token(raw))
        .first()
    )
    if invite is None:
        raise ApiError(404, "INVITE_NOT_FOUND", "邀请链接无效")
    if invite.is_used:
        raise ApiError(410, "INVITE_USED", "邀请链接已被使用，请联系管理员重新生成")
    if invite.is_expired():
        raise ApiError(410, "INVITE_EXPIRED", "邀请链接已过期，请联系管理员重新生成")
    return invite


@transaction.atomic
def accept_invite(raw, username, email, phone, password, team_code=""):
    """凭邀请注册：校验团队邀请码 + 建号 + 入队 + 消费邀请，同一事务内完成。

    团队配置了邀请码时，光有链接不够，必须同时填对团队邀请码；
    未配置的团队（历史数据）仍按链接直接入队，避免升级后把人挡在门外。
    """
    from apps.teams.models import TeamMember

    invite = (
        RegistrationInvite.objects.select_for_update()
        .select_related("team")
        .filter(token_hash=RegistrationInvite.hash_token(raw))
        .first()
    )
    if invite is None:
        raise ApiError(404, "INVITE_NOT_FOUND", "邀请链接无效")
    if invite.is_used:
        raise ApiError(410, "INVITE_USED", "邀请链接已被使用，请联系管理员重新生成")
    if invite.is_expired():
        raise ApiError(410, "INVITE_EXPIRED", "邀请链接已过期，请联系管理员重新生成")
    if not invite.team.check_invite_code(team_code):
        raise ApiError(
            403, "TEAM_CODE_INVALID", "团队邀请码不正确，请向团队管理员确认"
        )

    user = register_user(username, email, phone, password)
    TeamMember.objects.get_or_create(
        team=invite.team, user=user, defaults={"role": invite.role}
    )
    invite.used_by = user
    invite.used_at = timezone.now()
    invite.save(update_fields=["used_by", "used_at"])
    return user, invite
