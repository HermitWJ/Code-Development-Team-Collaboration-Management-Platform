"""MCP 需求单工具的单元测试。"""

import json
from django.contrib.auth import get_user_model
from apps.mcp.models import McpInvocation, McpToken
from apps.stories.models import Project, Story, StoryTransition
from apps.teams.services import create_team
from .base import McpBaseTest

User = get_user_model()


class StoryToolTests(McpBaseTest):
    def test_create_story_idempotent(self):
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        args = {
            "title": "支持批量导出",
            "type": "feat",
            "description": "按筛选条件导出 CSV",
            "acceptance_criteria": ["字段一致", "异步生成"],
            "idempotency_key": "req-1",
        }
        response1, result1, text1 = self.call(raw, "create_story", args)
        self.assertFalse(result1.get("isError"), text1)
        payload1 = json.loads(text1)
        response2, result2, text2 = self.call(raw, "create_story", args)
        payload2 = json.loads(text2)
        self.assertEqual(payload1["story"]["id"], payload2["story"]["id"])
        self.assertEqual(Story.objects.filter(team=self.team).count(), 1)
        self.assertEqual(payload1["story"]["story_no"], "COL-1")
        self.assertEqual(
            McpInvocation.objects.filter(tool="create_story", ok=True).count(), 2
        )

    def test_create_requires_write_scope(self):
        _, raw = self.issue(self.member, ["story:read"])
        _, result, text = self.call(
            raw,
            "create_story",
            {"title": "无权限", "idempotency_key": "req-2"},
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "SCOPE_NOT_ALLOWED")

    def test_story_team_isolation(self):
        other = User.objects.create_user(username="other", password="x")
        other_team = create_team(other, "别的团队", "OTH")
        other_story = Story.objects.create(
            team=other_team,
            story_no="OTH-1",
            no_seq=1,
            type="feat",
            title="别团队",
            creator=other,
        )
        _, raw = self.issue(self.owner, ["story:read"])
        _, result, text = self.call(
            raw, "get_story", {"story_id": other_story.id}
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "STORY_NOT_FOUND")

    def test_transition_scope_and_confirm(self):
        story = Story.objects.create(
            team=self.team,
            story_no="COL-9",
            no_seq=9,
            type="feat",
            title="流转",
            creator=self.owner,
            assignee=self.member,
            status=Story.STATUS_PENDING_ACCEPT,
        )
        _, member_raw = self.issue(self.member, ["story:read", "story:write"])
        _, result, text = self.call(
            member_raw,
            "transition_story",
            {"story_id": story.id, "action": "accept", "version": 1},
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "SCOPE_NOT_ALLOWED")

        _, owner_raw = self.issue(
            self.owner, ["story:read", "story:write", "story:accept"]
        )
        _, result, text = self.call(
            owner_raw,
            "transition_story",
            {
                "story_id": story.id,
                "action": "accept",
                "version": 1,
                "confirm": "ACCEPT WRONG 1",
            },
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "CONFIRM_MISMATCH")

    def test_member_cannot_bypass_role_with_scope(self):
        story = Story.objects.create(
            team=self.team,
            story_no="COL-11",
            no_seq=11,
            type="feat",
            title="角色门槛",
            creator=self.owner,
            status=Story.STATUS_PENDING_ACCEPT,
        )
        # 直接写入库的令牌可以带 accept，但调用时角色校验仍必须拒绝
        _, raw = self.issue(self.member, ["story:write", "story:accept"])
        _, result, text = self.call(
            raw,
            "transition_story",
            {
                "story_id": story.id,
                "action": "accept",
                "version": 1,
                "confirm": f"ACCEPT {story.story_no} 1",
            },
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "ROLE_NOT_ALLOWED")

    def test_story_read_update_assign_and_archive(self):
        story = Story.objects.create(
            team=self.team,
            project=self.project,
            story_no="COL-50",
            no_seq=50,
            type="feat",
            title="读改派",
            creator=self.owner,
            assignee=self.member,
            branch_name="feat/review",
            status=Story.STATUS_DEVELOPING,
        )
        StoryTransition.objects.create(
            story=story,
            from_status=Story.STATUS_PLANNING,
            to_status=Story.STATUS_DEVELOPING,
            operator=self.owner,
        )
        _, raw = self.issue(
            self.owner,
            [
                "story:read",
                "story:write",
                "story:accept",
                "story:admin",
            ],
        )
        _, result, text = self.call(raw, "list_projects")
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["results"][0]["id"], self.project.id)

        _, result, text = self.call(raw, "list_stories", {"limit": 10})
        self.assertFalse(result.get("isError"), text)
        self.assertIn(
            story.story_no,
            [row["story_no"] for row in json.loads(text)["results"]],
        )

        _, result, text = self.call(raw, "get_story", {"story_id": story.id})
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["story"]["story_no"], story.story_no)

        _, result, text = self.call(
            raw, "get_story_timeline", {"story_id": story.id}
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(len(json.loads(text)["transitions"]), 1)

        _, result, text = self.call(raw, "get_story_gate", {"story_id": story.id})
        self.assertFalse(result.get("isError"), text)
        self.assertIn("gate", json.loads(text))

        _, result, text = self.call(
            raw,
            "update_story",
            {"story_id": story.id, "version": story.version, "title": "已改名"},
        )
        self.assertFalse(result.get("isError"), text)
        story.refresh_from_db()
        self.assertEqual(story.title, "已改名")

        _, result, text = self.call(
            raw,
            "assign_story",
            {
                "story_id": story.id,
                "version": story.version,
                "assignee_id": self.acceptor.id,
            },
        )
        self.assertFalse(result.get("isError"), text)
        story.refresh_from_db()
        self.assertEqual(story.assignee_id, self.acceptor.id)

        _, result, text = self.call(
            raw,
            "transition_story",
            {"story_id": story.id, "action": "submit_test", "version": story.version},
        )
        self.assertFalse(result.get("isError"), text)
        story.refresh_from_db()
        self.assertEqual(story.status, Story.STATUS_PENDING_TEST)

        archive = Story.objects.create(
            team=self.team,
            story_no="COL-51",
            no_seq=51,
            type="feat",
            title="待删除",
            creator=self.owner,
        )
        _, result, text = self.call(
            raw,
            "archive_story",
            {"story_id": archive.id, "confirm": "DELETE COL-51"},
        )
        self.assertFalse(result.get("isError"), text)
        archive.refresh_from_db()
        self.assertTrue(archive.is_deleted)

    def test_submit_test_transition(self):
        story = Story.objects.create(
            team=self.team,
            story_no="COL-10",
            no_seq=10,
            type="feat",
            title="开发完成",
            creator=self.owner,
            assignee=self.member,
            status=Story.STATUS_DEVELOPING,
        )
        _, raw = self.issue(self.member, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "transition_story",
            {"story_id": story.id, "action": "submit_test", "version": 1},
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["to_status"], "pending_test")
        story.refresh_from_db()
        self.assertEqual(story.status, "pending_test")
