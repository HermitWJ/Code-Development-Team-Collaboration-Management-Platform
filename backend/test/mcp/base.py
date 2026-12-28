"""mcp 单元测试共享基类。"""

import json
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from apps.mcp.tokens import issue_token
from apps.stories.models import Project, Story, StoryTransition
from apps.teams.models import TeamMember
from apps.teams.services import create_team

User = get_user_model()


class McpBaseTest(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner", password="x")
        self.acceptor = User.objects.create_user(username="acceptor", password="x")
        self.member = User.objects.create_user(username="member", password="x")
        self.team = create_team(self.owner, "协作团队", "COL")
        TeamMember.objects.create(
            team=self.team, user=self.acceptor, role=TeamMember.ROLE_ACCEPTOR
        )
        TeamMember.objects.create(
            team=self.team, user=self.member, role=TeamMember.ROLE_MEMBER
        )
        self.project = Project.objects.create(
            team=self.team, name="平台", slug="platform", main_branch="main"
        )
        self.client = APIClient()

    def issue(self, user, scopes, days=30):
        row, raw = issue_token(
            self.team,
            user,
            "测试令牌",
            scopes,
            ttl_hours=days * 24,
        )
        return row, raw

    def rpc(self, raw, method, params=None, endpoint="story"):
        return self.client.post(
            f"/api/v1/mcp/{endpoint}/",
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": method,
                    "params": params or {},
                }
            ),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {raw}",
        )

    def call(self, raw, name, arguments=None, endpoint="story"):
        response = self.rpc(
            raw,
            "tools/call",
            {"name": name, "arguments": arguments or {}},
            endpoint=endpoint,
        )
        body = response.json()
        result = body.get("result") or {}
        text = ""
        if result.get("content"):
            text = result["content"][0].get("text") or ""
        return response, result, text
