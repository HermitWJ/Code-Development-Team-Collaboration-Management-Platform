"""首次部署后创建管理员与默认团队。

幂等：用户已存在时默认不重置密码（--reset-password 才会改）。
"""

import re
import secrets

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.teams.models import Team, TeamCounter, TeamMember

SLUG_RE = re.compile(r"^[A-Z0-9]{2,16}$")


class Command(BaseCommand):
    help = "创建平台管理员与默认团队（首次部署用）"

    def add_arguments(self, parser):
        parser.add_argument("--username", default="admin")
        parser.add_argument("--password", default="")
        parser.add_argument("--email", default="")
        parser.add_argument("--team-name", default="默认团队")
        parser.add_argument("--team-slug", default="TEAM")
        parser.add_argument("--reset-password", action="store_true")

    def handle(self, *args, **options):
        username = (options["username"] or "").strip()
        if not username:
            raise CommandError("--username 不能为空")
        password = options["password"] or secrets.token_urlsafe(12)
        email = (options["email"] or "").strip()
        slug = (options["team_slug"] or "TEAM").upper()
        if not SLUG_RE.fullmatch(slug):
            raise CommandError("团队前缀只能是 2-16 位大写字母或数字")

        User = get_user_model()
        created_user = False
        password_changed = False

        with transaction.atomic():
            user = User.objects.filter(username=username).first()
            if user is None:
                user = User.objects.create_superuser(
                    username=username, email=email, password=password
                )
                created_user = True
                password_changed = True
            else:
                changed = []
                if options["reset_password"]:
                    user.set_password(password)
                    changed.append("password")
                    password_changed = True
                if not user.is_staff:
                    user.is_staff = True
                    changed.append("is_staff")
                if not user.is_superuser:
                    user.is_superuser = True
                    changed.append("is_superuser")
                if changed:
                    user.save(update_fields=changed)

            team, created_team = Team.objects.get_or_create(
                slug=slug,
                defaults={"name": options["team_name"] or "默认团队", "owner": user},
            )
            if created_team:
                TeamMember.objects.get_or_create(
                    team=team,
                    user=user,
                    defaults={"role": TeamMember.ROLE_OWNER},
                )
            else:
                member = TeamMember.objects.filter(team=team, user=user).first()
                if member is None:
                    TeamMember.objects.create(
                        team=team,
                        user=user,
                        role=(
                            TeamMember.ROLE_OWNER
                            if team.owner_id == user.id
                            else TeamMember.ROLE_MEMBER
                        ),
                    )
            TeamCounter.objects.get_or_create(team=team)

        self.stdout.write("")
        self.stdout.write("=== 平台初始账号 ===")
        self.stdout.write(f"ADMIN_USER={username}")
        if password_changed:
            self.stdout.write(f"ADMIN_PASSWORD={password}")
        else:
            self.stdout.write("ADMIN_PASSWORD=（用户已存在，未重置；需要重置加 --reset-password）")
        self.stdout.write(f"TEAM_NAME={team.name}")
        self.stdout.write(f"TEAM_SLUG={team.slug}")
        self.stdout.write(f"TEAM_CREATED={'yes' if created_team else 'no'}")
        if not created_user:
            self.stdout.write("USER_EXISTED=yes")
