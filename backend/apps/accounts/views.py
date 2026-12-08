from django.contrib.auth import authenticate
from django.contrib.auth import get_user_model
from django.db.models import Q
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts import registration
from apps.accounts.models import INVITE_ROLE_CHOICES, TeamAdminKey
from apps.accounts.serializers import (
    InviteRegisterSerializer,
    RegisterSerializer,
    SendCodeSerializer,
)
from apps.common.exceptions import ApiError
from apps.common.permissions import IsPlatformAdmin
from apps.teams.serializers import user_brief


def user_payload(user):
    """登录/取当前用户统一复用 teams 里的用户摘要，避免两套字段口径。

    is_superuser / phone / is_team_admin 只加在"当前用户"的返回里，
    成员列表仍不暴露别人的平台超管身份与联系方式。
    """
    data = user_brief(user)
    data["is_superuser"] = bool(user.is_superuser)
    profile = getattr(user, "profile", None)
    data["phone"] = profile.phone if profile else ""
    data["is_team_admin"] = bool(profile and profile.is_team_admin)
    return data


def _team_admin_key_payload(record):
    return {
        "id": record.id,
        "created_by": user_brief(record.created_by),
        "created_at": record.created_at,
        "used_by": user_brief(record.used_by),
        "used_at": record.used_at,
        "is_used": record.is_used,
    }


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    # 撞库防线：按来源 IP 限流（限额见 settings.REST_FRAMEWORK.DEFAULT_THROTTLE_RATES）
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        username = (request.data.get("username") or "").strip()
        password = request.data.get("password") or ""
        user = authenticate(username=username, password=password)
        if user is None:
            raise ApiError(401, "UNAUTHENTICATED", "用户名或密码不正确")
        token, _ = Token.objects.get_or_create(user=user)
        return Response({"token": token.key, "user": user_payload(user)})


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(user_payload(request.user))


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response({"ok": True})


class UserSearchView(APIView):
    """按用户名或邮箱搜索可添加的人；只回 id 与用户名，不外泄其它字段。"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        keyword = (request.query_params.get("q") or "").strip()
        if len(keyword) < 1:
            return Response([])
        User = get_user_model()
        rows = (
            User.objects.filter(Q(username__icontains=keyword) | Q(email__icontains=keyword))
            .order_by("id")
            .values("id", "username")[:10]
        )
        return Response(
            [{"id": row["id"], "username": row["username"]} for row in rows]
        )


def _team_brief(team):
    return {"id": team.id, "name": team.name, "slug": team.slug}


class RegistrationOptionsView(APIView):
    """注册页开屏探测：决定显示邀请入口还是邮箱验证码入口。"""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(
            {
                "invite": True,
                "admin_key": True,
                "email_code": registration.email_registration_enabled(),
                "invite_ttl_days": registration.invite_ttl_days(),
                "code_ttl_minutes": registration.code_ttl_minutes(),
            }
        )


class SendCodeView(APIView):
    """发注册验证码；同一邮箱 60 秒冷却、每小时 5 次，接口按 IP 限流。"""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "send_code"

    def post(self, request):
        serializer = SendCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        registration.issue_email_code(serializer.validated_data["email"])
        return Response(
            {"ok": True, "ttl_minutes": registration.code_ttl_minutes()}
        )


class RegisterView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "register"

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = registration.register_with_email_code(
            data["username"],
            data["email"],
            data["phone"],
            data["password"],
            data["code"],
        )
        token, _ = Token.objects.get_or_create(user=user)
        return Response(
            {"token": token.key, "user": user_payload(user)}, status=201
        )


class InviteDetailView(APIView):
    """邀请链接：GET 预览团队与角色，POST 完成注册并自动入队。"""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "register"

    def get(self, request, token):
        invite = registration.get_invite_by_token(token)
        return Response(
            {
                "team": _team_brief(invite.team),
                "role": invite.role,
                "role_label": dict(INVITE_ROLE_CHOICES).get(invite.role, invite.role),
                "expires_at": invite.expires_at,
                # 团队配置了统一邀请码时，注册还要填码（链接被转发也进不来）
                "code_required": invite.team.has_invite_code,
            }
        )

    def post(self, request, token):
        serializer = InviteRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user, invite = registration.accept_invite(
            token,
            data["username"],
            data["email"],
            data["phone"],
            data["password"],
            data.get("team_code", ""),
        )
        token_obj, _ = Token.objects.get_or_create(user=user)
        return Response(
            {
                "token": token_obj.key,
                "user": user_payload(user),
                "team": _team_brief(invite.team),
                "role": invite.role,
            },
            status=201,
        )


class AdminKeyDetailView(APIView):
    """团队管理员密钥：GET 预览可用状态，POST 注册并获得建团资格。"""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "register"

    def get(self, request, token):
        record = registration.get_admin_key(token)
        return Response({"used": record.is_used})

    def post(self, request, token):
        serializer = InviteRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = registration.redeem_admin_key(
            token,
            data["username"],
            data["email"],
            data["phone"],
            data["password"],
        )
        token_obj, _ = Token.objects.get_or_create(user=user)
        return Response(
            {"token": token_obj.key, "user": user_payload(user)},
            status=201,
        )


class PlatformTeamAdminKeyListCreateView(APIView):
    """平台超管：发放/查看"团队管理员"资格密钥（不绑定具体团队）。"""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def get(self, request):
        rows = (
            TeamAdminKey.objects.select_related("created_by", "used_by")
            .order_by("-id")[:100]
        )
        return Response([_team_admin_key_payload(row) for row in rows])

    def post(self, request):
        record, raw = registration.create_team_admin_key(request.user)
        return Response(
            {**_team_admin_key_payload(record), "key": raw}, status=201
        )


class PlatformTeamAdminKeyDetailView(APIView):
    """作废未使用的密钥；已使用的密钥已经产生账号，不允许撤回。"""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def delete(self, request, key_id):
        record = TeamAdminKey.objects.filter(id=key_id).first()
        if record is None:
            raise ApiError(404, "ADMIN_KEY_NOT_FOUND", "密钥不存在")
        if record.is_used:
            raise ApiError(409, "ADMIN_KEY_USED", "密钥已被使用，不能作废")
        record.delete()
        return Response(status=204)
