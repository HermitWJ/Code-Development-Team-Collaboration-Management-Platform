"""MCP 代码同步权限校验的单元测试。"""

from rest_framework.authtoken.models import Token
from .base import McpBaseTest


class CodeSyncPermissionTests(McpBaseTest):
    def test_member_can_trigger_sync(self):
        token, _ = Token.objects.get_or_create(user=self.member)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        response = self.client.post(
            f"/api/v1/teams/{self.team.id}/code/sync/",
            {"project_id": self.project.id},
            format="json",
        )
        # 仓库地址为空会 400，但不是 403：同步是只读拉取，成员即可触发
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json().get("code"), "REPO_URL_MISSING")
