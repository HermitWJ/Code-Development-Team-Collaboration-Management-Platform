"""MCP 协议握手与工具列表的单元测试。"""

from datetime import timedelta
from django.utils import timezone
from apps.mcp.models import McpInvocation, McpToken
from .base import McpBaseTest


class McpProtocolTests(McpBaseTest):
    def test_initialize_and_tools_list(self):
        row, raw = self.issue(self.owner, ["story:read", "story:write"])
        response = self.rpc(raw, "initialize", {"clientInfo": {"name": "CodeBuddy"}})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["result"]["protocolVersion"], "2025-03-26")
        self.assertIn("list_project_branches", body["result"]["instructions"])
        self.assertTrue(response["Mcp-Session-Id"])

        response = self.rpc(raw, "tools/list")
        names = {item["name"] for item in response.json()["result"]["tools"]}
        self.assertIn("create_story", names)
        self.assertIn("list_project_branches", names)
        self.assertIn("create_story_branch", names)
        self.assertIn("get_story", names)
        # 没有 story:accept，transition_story 仍可见，但最终动作会在调用时拒绝
        self.assertIn("transition_story", names)

    def test_revoked_and_expired_token(self):
        row, raw = self.issue(self.owner, ["story:read"])
        row.revoked_at = timezone.now()
        row.save(update_fields=["revoked_at"])
        response = self.rpc(raw, "ping")
        self.assertEqual(response.status_code, 401)

        row2, raw2 = self.issue(self.acceptor, ["story:read"], days=1)
        McpToken.objects.filter(id=row2.id).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        response = self.rpc(raw2, "ping")
        self.assertEqual(response.status_code, 401)

    def test_unknown_method_and_bad_token(self):
        _, raw = self.issue(self.owner, ["story:read"])
        body = self.rpc(raw, "nope").json()
        self.assertEqual(body["error"]["code"], -32601)
        response = self.rpc("mcp_000000000000_bad", "ping")
        self.assertEqual(response.status_code, 401)
