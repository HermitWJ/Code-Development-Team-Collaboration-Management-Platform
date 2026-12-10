"""团队侧 MCP 接入接口：能力目录、令牌签发/吊销、调用审计。

团队页面只能勾选已注册的能力，不能新增端点或改工具；高风险 scope
只对管理员 / 验收负责人可见、可签发，执行时还会再校验一次角色。
"""

from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.exceptions import ApiError
from apps.common.mixins import TeamContextMixin
from apps.common.permissions import IsTeamMember
from apps.mcp import registry
from apps.mcp.models import McpInvocation, McpToken
from apps.mcp.scopes import (
    ROLE_LABELS,
    SCOPE_META,
    expand_scopes,
    scope_payloads,
    scopes_for_role,
    templates_for_role,
)
from apps.mcp.serializers import McpTokenCreateSerializer
from apps.mcp.tokens import issue_token
from apps.teams.serializers import user_brief

DEFAULT_TTL_DAYS = 30


def _scope_labels(scopes):
    return [SCOPE_META[item]["label"] for item in scopes if item in SCOPE_META]


def _token_row(row, include_user=False):
    now = timezone.now()
    if row.revoked_at:
        status = "revoked"
    elif row.expires_at <= now:
        status = "expired"
    else:
        status = "active"
    payload = {
        "id": row.id,
        "name": row.name,
        "prefix": row.prefix,
        "scopes": list(row.scopes or []),
        "scope_labels": _scope_labels(row.scopes or []),
        "expires_at": row.expires_at.isoformat() if row.expires_at else "",
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else "",
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else "",
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "status": status,
    }
    if include_user:
        payload["user"] = user_brief(row.user)
    return payload


class McpCatalogView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, membership = self.get_team_context(request)
        role = membership.role
        return Response(
            {
                "role": role,
                "role_label": ROLE_LABELS.get(role, role),
                "endpoints": registry.catalog_payload(role),
                "scopes": scope_payloads(role),
                "templates": templates_for_role(role),
                "default_ttl_days": DEFAULT_TTL_DAYS,
            }
        )


class McpTokenListCreateView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, membership = self.get_team_context(request)
        can_manage = membership.role == "owner"
        scope = (request.query_params.get("scope") or "mine").strip()
        rows = McpToken.objects.filter(team=team).select_related("user")
        if scope == "team" and can_manage:
            pass
        else:
            rows = rows.filter(user=request.user)
        rows = rows.order_by("-id")[:100]
        return Response(
            {
                "results": [
                    _token_row(row, include_user=(scope == "team" and can_manage))
                    for row in rows
                ],
                "can_manage_team": can_manage,
                "scope": scope if scope == "team" and can_manage else "mine",
            }
        )

    def post(self, request, team_id):
        team, membership = self.get_team_context(request)
        serializer = McpTokenCreateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ApiError(400, "INVALID_PARAM", "参数不合法", serializer.errors)

        scopes = serializer.validated_data["scopes"]
        unknown = [item for item in scopes if item not in SCOPE_META]
        if unknown:
            raise ApiError(
                400,
                "UNKNOWN_SCOPE",
                "存在未注册的 scope",
                {"scopes": unknown},
            )
        scopes = expand_scopes(scopes)

        allowed = set(scopes_for_role(membership.role))
        denied = [item for item in scopes if item not in allowed]
        if denied:
            raise ApiError(
                403,
                "SCOPE_NOT_ALLOWED",
                "当前团队角色不能签发这些能力",
                {"scopes": denied, "role": membership.role},
            )

        days = serializer.validated_data.get("expires_in_days")
        if days is None:
            days = DEFAULT_TTL_DAYS

        name = (serializer.validated_data.get("name") or "").strip()
        if not name:
            name = "AI 客户端"
        row, raw = issue_token(
            team,
            request.user,
            name,
            scopes,
            ttl_hours=days * 24,
        )
        return Response(
            {
                "token": raw,
                "token_meta": _token_row(row),
                "notice": "令牌只显示这一次，请立即复制到 AI 客户端。",
            },
            status=201,
        )


class McpTokenDetailView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def delete(self, request, team_id, token_id):
        team, membership = self.get_team_context(request)
        row = McpToken.objects.filter(id=token_id, team=team).first()
        if row is None:
            raise ApiError(404, "TOKEN_NOT_FOUND", "令牌不存在")
        if membership.role != "owner" and row.user_id != request.user.id:
            raise ApiError(403, "ROLE_NOT_ALLOWED", "只能吊销自己的令牌")
        if row.revoked_at is None:
            row.revoked_at = timezone.now()
            row.save(update_fields=["revoked_at"])
        return Response(status=204)


class McpInvocationListView(TeamContextMixin, APIView):
    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, membership = self.get_team_context(request)
        can_manage = membership.role == "owner"
        rows = McpInvocation.objects.filter(team=team).select_related(
            "user", "token"
        )
        if not can_manage:
            rows = rows.filter(user=request.user)

        tool = (request.query_params.get("tool") or "").strip()
        if tool:
            rows = rows.filter(tool=tool)
        endpoint = (request.query_params.get("endpoint") or "").strip()
        if endpoint:
            rows = rows.filter(endpoint=endpoint)
        ok = request.query_params.get("ok")
        if ok in ("true", "false"):
            rows = rows.filter(ok=(ok == "true"))
        denied = request.query_params.get("denied")
        if denied in ("true", "false"):
            rows = rows.filter(denied=(denied == "true"))

        rows = rows.order_by("-id")[:100]
        return Response(
            {
                "results": [
                    {
                        "id": row.id,
                        "endpoint": row.endpoint,
                        "tool": row.tool,
                        "ok": row.ok,
                        "denied": row.denied,
                        "error_code": row.error_code,
                        "latency_ms": row.latency_ms,
                        "result_bytes": row.result_bytes,
                        "client_name": row.client_name,
                        "ip": row.ip,
                        "user": user_brief(row.user),
                        "token_prefix": row.token.prefix if row.token_id else "",
                        "created_at": row.created_at.isoformat(),
                    }
                    for row in rows
                ],
                "can_manage_team": can_manage,
            }
        )
