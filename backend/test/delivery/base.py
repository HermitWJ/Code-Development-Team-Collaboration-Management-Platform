"""delivery 单元测试共享基类。"""

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from apps.stories.models import Project
from apps.teams.models import Team, TeamMember


class DeliveryTestBase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="delivery-owner", password="Pass12345!"
        )
        self.team = Team.objects.create(
            name="交付隔离测试团队", slug="DISO", owner=self.user
        )
        TeamMember.objects.create(
            team=self.team, user=self.user, role=TeamMember.ROLE_OWNER
        )
        self.project_a = Project.objects.create(
            team=self.team, name="项目甲", slug="PROJ-A", main_branch="master"
        )
        self.project_b = Project.objects.create(
            team=self.team, name="项目乙", slug="PROJ-B", main_branch="main"
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.base = f"/api/v1/teams/{self.team.id}/delivery"

    def make_payload(self, **extra):
        payload = {
            "name": "后端发布",
            "project": self.project_a.id,
            "environment": "staging",
            "work_dir": "/srv/proj-a",
            "default_branch": "master",
            "production_branch": "master",
            "stages": [
                {"key": "pull", "name": "拉取代码", "type": "shell", "command": "git pull"},
                {"key": "engine", "name": "部署", "type": "shell", "command": "echo deploy"},
            ],
        }
        payload.update(extra)
        return payload
