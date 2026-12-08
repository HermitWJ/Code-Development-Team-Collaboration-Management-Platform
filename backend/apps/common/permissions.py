from rest_framework.permissions import BasePermission

from apps.common.exceptions import ApiError

# 角色口径的唯一来源：这些集合原来在 code / stories / teams / agents 里
# 各写一份，改权限口径时极易漏改其中一处，统一收在这里。
ROLE_OWNER = "owner"
ROLE_ADMIN = "admin"
ROLE_ACCEPTOR = "acceptor"
ROLE_MEMBER = "member"
OWNER_ROLES = {ROLE_OWNER}
# 能改团队配置、项目配置、删需求单：负责人 + 管理员
MANAGER_ROLES = {ROLE_OWNER, ROLE_ADMIN}
# 能下评审结论、验收发布、管理智能体：负责人 + 管理员 + 验收负责人
REVIEWER_ROLES = {ROLE_OWNER, ROLE_ADMIN, ROLE_ACCEPTOR}


def get_membership(user, team_id):
    """服务端权威判定：角色只从成员表反查，绝不读请求体里的角色声明。"""
    from apps.teams.models import TeamMember

    if not user or not user.is_authenticated:
        return None
    return (
        TeamMember.objects.filter(team_id=team_id, user_id=user.id)
        .select_related("team")
        .first()
    )


class IsTeamMember(BasePermission):
    """挂在所有 /teams/{team_id}/... 接口上；查不到成员关系直接 403。"""

    def has_permission(self, request, view):
        team_id = view.kwargs.get("team_id")
        membership = get_membership(request.user, team_id)
        request.team_membership = membership
        if membership is None:
            # 直接抛业务异常，避免 DRF 默认的 403 被泛化映射成 ROLE_NOT_ALLOWED
            raise ApiError(
                403, "NOT_TEAM_MEMBER", "你不在该团队中", {"team_id": team_id}
            )
        return True


class IsPlatformAdmin(BasePermission):
    """平台级超管：生成团队管理员密钥、查看全部团队。"""

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if not user.is_superuser:
            raise ApiError(403, "ROLE_NOT_ALLOWED", "仅平台管理员可执行该操作")
        return True
