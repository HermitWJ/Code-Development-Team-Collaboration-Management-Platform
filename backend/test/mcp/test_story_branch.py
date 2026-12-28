"""MCP 需求单分支创建与登记的单元测试。"""

import json
from unittest.mock import patch
from django.core.cache import cache
from apps.code.models import ChangeSet, CodeBranch, ReviewComment
from apps.stories.models import Project, Story, StoryTransition
from .base import McpBaseTest


class StoryBranchTests(McpBaseTest):
    def test_create_story_requires_branch_decision(self):
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "create_story",
            {
                "title": "没说分支",
                "project_id": self.project.id,
                "idempotency_key": "branch-1",
            },
        )
        self.assertTrue(result.get("isError"))
        error = json.loads(text)["error"]
        self.assertEqual(error["code"], "BRANCH_DECISION_REQUIRED")
        self.assertIn("list_project_branches", error["message"])
        self.assertEqual(Story.objects.filter(team=self.team).count(), 0)

    def test_list_project_branches_uses_platform_records(self):
        CodeBranch.objects.create(
            project=self.project,
            name="feature/COL-2",
            base_branch="main",
            head_sha="a" * 40,
        )
        Story.objects.create(
            team=self.team,
            story_no="COL-2",
            no_seq=2,
            type="feat",
            title="已有分支",
            creator=self.owner,
            project=self.project,
            branch_name="feature/COL-2",
        )
        _, raw = self.issue(self.member, ["story:read"])
        _, result, text = self.call(raw, "list_project_branches", {})
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        names = {row["name"] for row in payload["branches"]}
        self.assertEqual(names, {"main", "feature/COL-2"})
        bound = {row["name"]: row["stories"] for row in payload["branches"]}
        self.assertEqual(bound["feature/COL-2"], ["COL-2"])

    def test_create_story_with_existing_branch(self):
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "create_story",
            {
                "title": "走主线",
                "project_id": self.project.id,
                "branch_decision": "existing",
                "branch_name": "main",
                "idempotency_key": "branch-2",
            },
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertEqual(payload["story"]["branch_name"], "main")
        self.assertEqual(payload["story"]["base_branch"], "main")

    def test_create_story_rejects_unknown_existing_branch(self):
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "create_story",
            {
                "title": "错分支",
                "project_id": self.project.id,
                "branch_decision": "existing",
                "branch_name": "feature/not-exist",
                "idempotency_key": "branch-3",
            },
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "BRANCH_NOT_FOUND")

    def test_new_branch_must_be_created_first(self):
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "create_story",
            {
                "title": "还没建分支",
                "project_id": self.project.id,
                "branch_decision": "new",
                "branch_name": "feature/COL-9",
                "idempotency_key": "branch-4",
            },
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "BRANCH_NOT_CREATED")

    def test_none_decision_rejects_branch_name(self):
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "create_story",
            {
                "title": "不绑分支",
                "project_id": self.project.id,
                "branch_decision": "none",
                "branch_name": "feature/ignored",
                "idempotency_key": "branch-5",
            },
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(
            json.loads(text)["error"]["code"], "BRANCH_DECISION_CONFLICT"
        )

    def test_none_decision_clears_branch(self):
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "create_story",
            {
                "title": "不绑分支",
                "project_id": self.project.id,
                "branch_decision": "none",
                "idempotency_key": "branch-6",
            },
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["story"]["branch_name"], "")

    def test_description_defaults_to_markdown(self):
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        markdown = "## 背景\n\n- 支持 **Markdown**\n- 保留 `代码`"
        _, result, text = self.call(
            raw,
            "create_story",
            {
                "title": "Markdown 说明",
                "description": markdown,
                "idempotency_key": "format-1",
            },
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertEqual(payload["story"]["description_format"], "markdown")
        self.assertEqual(payload["story"]["description"], markdown)

    def test_create_story_branch_requires_manager(self):
        _, raw = self.issue(self.member, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "create_story_branch",
            {"project_id": self.project.id, "branch_name": "feature/COL-7"},
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "ROLE_NOT_ALLOWED")

    @patch("apps.mcp.tools.story.git_ops.remote_branches")
    def test_branch_listing_is_cached_with_short_timeout(self, remote):
        self.project.repo_url = "https://example.com/repo.git"
        self.project.save(update_fields=["repo_url"])
        remote.return_value = [{"name": "main", "sha": "a" * 40}]
        cache.clear()
        _, raw = self.issue(self.member, ["story:read"])
        for _ in range(2):
            _, result, text = self.call(raw, "list_project_branches", {})
            self.assertFalse(result.get("isError"), text)
        self.assertEqual(remote.call_count, 1)
        self.assertLessEqual(remote.call_args.kwargs["timeout"], 8)

    @patch("apps.mcp.tools.story.git_ops.remote_branch_head", return_value="c" * 40)
    @patch("apps.mcp.tools.story.git_ops.ensure_mirror")
    def test_create_branch_detects_remote_only_branch(self, ensure_mirror, head):
        self.project.repo_url = "https://example.com/repo.git"
        self.project.save(update_fields=["repo_url"])
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "create_story_branch",
            {"project_id": self.project.id, "branch_name": "feature/remote-only"},
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertFalse(payload["branch"]["created"])
        self.assertEqual(payload["branch"]["head_sha"], "c" * 40)
        ensure_mirror.assert_not_called()


class StoryBranchRegisterTests(McpBaseTest):
    @patch("apps.mcp.tools.story.git_ops.create_remote_branch")
    def test_create_story_branch_registers_branch(self, create_remote):
        create_remote.return_value = {
            "name": "feature/COL-8",
            "base_branch": "main",
            "head_sha": "b" * 40,
            "created": True,
        }
        _, raw = self.issue(self.owner, ["story:read", "story:write"])
        _, result, text = self.call(
            raw,
            "create_story_branch",
            {"project_id": self.project.id, "branch_name": "feature/COL-8"},
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertTrue(payload["branch"]["created"])
        self.assertEqual(
            payload["next"]["arguments"]["branch_decision"], "new"
        )
        self.assertEqual(
            payload["next"]["arguments"]["branch_name"], "feature/COL-8"
        )
        self.assertTrue(
            CodeBranch.objects.filter(
                project=self.project, name="feature/COL-8"
            ).exists()
        )
