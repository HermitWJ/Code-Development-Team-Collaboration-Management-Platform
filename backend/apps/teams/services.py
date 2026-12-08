from django.contrib.auth import get_user_model
from django.db import transaction

from apps.common.exceptions import ApiError
from apps.teams.models import Team, TeamCounter, TeamMember


@transaction.atomic
def create_team(user, name, slug, git_repo_url=""):
    """建团、写入 owner、初始化计数器，三件事在一个事务里。"""
    team = Team.objects.create(
        name=name, slug=slug, owner=user, git_repo_url=git_repo_url
    )
    TeamMember.objects.create(team=team, user=user, role=TeamMember.ROLE_OWNER)
    TeamCounter.objects.create(team=team, last_no=0)
    return team


@transaction.atomic
def add_member(team, user_id, role):
    User = get_user_model()
    if not User.objects.filter(id=user_id).exists():
        raise ApiError(404, "USER_NOT_FOUND", "找不到该用户", {"user_id": user_id})
    ensure_admin_slot(team, role)
    _, created = TeamMember.objects.get_or_create(
        team=team, user_id=user_id, defaults={"role": role}
    )
    if not created:
        raise ApiError(409, "MEMBER_EXISTS", "该用户已在团队中")
    return TeamMember.objects.select_related("user").get(team=team, user_id=user_id)


def ensure_admin_slot(team, role, exclude_user_id=None):
    """默认一个团队只有一个管理员：再加 admin 前先查重。

    创建者（owner）不占管理员名额；调整角色时把自己排除在外。
    """
    if role != TeamMember.ROLE_ADMIN:
        return
    rows = TeamMember.objects.filter(team=team, role=TeamMember.ROLE_ADMIN)
    if exclude_user_id:
        rows = rows.exclude(user_id=exclude_user_id)
    if rows.exists():
        raise ApiError(409, "ADMIN_EXISTS", "该团队已有管理员，请先取消原管理员角色")


@transaction.atomic
def remove_member(team, user_id):
    membership = TeamMember.objects.filter(team=team, user_id=user_id).first()
    if membership is None:
        raise ApiError(404, "MEMBER_NOT_FOUND", "该用户不在团队中")
    if membership.role == TeamMember.ROLE_OWNER:
        raise ApiError(409, "CANNOT_REMOVE_OWNER", "不能移除团队创建者")
    membership.delete()
