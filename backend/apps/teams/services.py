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
    _, created = TeamMember.objects.get_or_create(
        team=team, user_id=user_id, defaults={"role": role}
    )
    if not created:
        raise ApiError(409, "MEMBER_EXISTS", "该用户已在团队中")
    return TeamMember.objects.select_related("user").get(team=team, user_id=user_id)


@transaction.atomic
def transfer_owner(team, user_id):
    """把团队管理员（owner）转给另一名成员；原管理员降为普通成员。

    平台超管用它"赋予其他管理员"，团队内不提供自助转让，避免出现两个管理员。
    """
    target = (
        TeamMember.objects.select_related("user")
        .filter(team=team, user_id=user_id)
        .first()
    )
    if target is None:
        raise ApiError(404, "MEMBER_NOT_FOUND", "该用户不在团队中")
    if target.role == TeamMember.ROLE_OWNER:
        raise ApiError(409, "ALREADY_OWNER", "该成员已经是团队管理员")

    current = TeamMember.objects.filter(
        team=team, role=TeamMember.ROLE_OWNER
    ).exclude(user_id=user_id).first()
    if current is not None:
        current.role = TeamMember.ROLE_MEMBER
        current.save(update_fields=["role"])

    target.role = TeamMember.ROLE_OWNER
    target.save(update_fields=["role"])
    team.owner = target.user
    team.save(update_fields=["owner"])
    return target


@transaction.atomic
def remove_member(team, user_id):
    membership = TeamMember.objects.filter(team=team, user_id=user_id).first()
    if membership is None:
        raise ApiError(404, "MEMBER_NOT_FOUND", "该用户不在团队中")
    if membership.role == TeamMember.ROLE_OWNER:
        raise ApiError(409, "CANNOT_REMOVE_OWNER", "不能移除团队管理员")
    membership.delete()
