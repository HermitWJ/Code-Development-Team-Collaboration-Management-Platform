from django.contrib.auth import authenticate
from django.contrib.auth import get_user_model
from django.db.models import Q
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts import registration
from apps.accounts.models import INVITE_ROLE_CHOICES
from apps.accounts.serializers import (
    InviteRegisterSerializer,
    RegisterSerializer,
    SendCodeSerializer,
)
from apps.common.exceptions import ApiError
from apps.teams.serializers import user_brief


def user_payload(user):
    """登录/取当前用户统一复用 teams 里的用户摘要，避免两套字段口径。"""
    return user_brief(user)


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
            data["username"], data["email"], data["password"], data["code"]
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
            data.get("email", ""),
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
