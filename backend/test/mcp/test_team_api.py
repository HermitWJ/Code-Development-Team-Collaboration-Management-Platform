"""MCP 团队接口的单元测试。"""

from rest_framework.authtoken.models import Token
from .base import McpBaseTest


class TeamApiTests(McpBaseTest):
    def auth(self, user):
        token, _ = Token.objects.get_or_create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def test_member_cannot_issue_high_risk_scope(self):
        self.auth(self.member)
        response = self.client.post(
            f"/api/v1/teams/{self.team.id}/mcp/tokens/",
            data={"name": "member", "scopes": ["review:accept"]},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "SCOPE_NOT_ALLOWED")

    def test_owner_token_ttl_and_catalog(self):
        self.auth(self.owner)
        response = self.client.post(
            f"/api/v1/teams/{self.team.id}/mcp/tokens/",
            data={"name": "owner", "scopes": ["review:accept"]},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["token"].startswith("mcp_"))

        response = self.client.post(
            f"/api/v1/teams/{self.team.id}/mcp/tokens/",
            data={"name": "prod", "scopes": ["deploy:prod"]},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertIn("deploy:run", response.json()["token_meta"]["scopes"])

        response = self.client.post(
            f"/api/v1/teams/{self.team.id}/mcp/tokens/",
            data={
                "name": "high-risk-30d",
                "scopes": ["review:accept"],
                "expires_in_days": 30,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["token"].startswith("mcp_"))

        response = self.client.get(f"/api/v1/teams/{self.team.id}/mcp/catalog/")
        self.assertEqual(response.status_code, 200)
        scopes = {row["key"]: row for row in response.json()["scopes"]}
        self.assertTrue(scopes["review:accept"]["allowed"])

    def test_member_catalog_hides_high_risk(self):
        self.auth(self.member)
        response = self.client.get(f"/api/v1/teams/{self.team.id}/mcp/catalog/")
        scopes = {row["key"]: row for row in response.json()["scopes"]}
        self.assertFalse(scopes["review:accept"]["allowed"])
        self.assertTrue(scopes["review:write"]["allowed"])
