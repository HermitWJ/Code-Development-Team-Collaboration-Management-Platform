import json
import os
import shutil
import subprocess
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.ai_review.models import AIReviewRun
from apps.code import git_ops
from apps.code.models import ChangeSet, CodeBranch, ReviewComment
from apps.delivery.models import Deployment, Pipeline
from apps.mcp.models import McpInvocation, McpToken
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


class GitTextSanitizeTests(TestCase):
    def test_sanitize_git_text_hides_credentials_and_paths(self):
        raw = (
            "fatal: unable to access "
            "'https://bob:token123@github.com/acme/repo.git/': "
            "C:\\mirror\\team1-demo.git push declined"
        )
        clean = git_ops.sanitize_git_text(raw)
        self.assertNotIn("token123", clean)
        self.assertNotIn("bob", clean)
        self.assertNotIn("C:\\mirror", clean)
        self.assertIn("<path>", clean)

    def test_sanitize_git_text_masks_credentials(self):
        clean = git_ops.sanitize_git_text(
            "remote: Invalid username or password for "
            "https://alice:secret@example.com/acme/repo.git"
        )
        self.assertNotIn("alice", clean)
        self.assertNotIn("secret", clean)
        self.assertIn("<url>", clean)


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


class ReviewToolTests(McpBaseTest):
    def make_change_set(self):
        return ChangeSet.objects.create(
            project=self.project,
            story=Story.objects.create(
                team=self.team,
                story_no="COL-20",
                no_seq=20,
                type="feat",
                title="评审",
                creator=self.owner,
            ),
            branch_name="feat/review",
            base_branch="main",
            head_sha="a" * 40,
            fork_point_sha="b" * 40,
            title="评审",
            creator=self.owner,
        )

    def make_git_change_set(self, with_change_set=True):
        tmp = tempfile.mkdtemp(prefix="mcp-review-")
        self.addCleanup(shutil.rmtree, tmp, True)
        old_root = os.environ.get("GIT_MIRROR_ROOT")
        if old_root is None:
            self.addCleanup(os.environ.pop, "GIT_MIRROR_ROOT", None)
        else:
            self.addCleanup(os.environ.__setitem__, "GIT_MIRROR_ROOT", old_root)
        mirror_root = Path(tmp) / "mirrors"
        os.environ["GIT_MIRROR_ROOT"] = str(mirror_root)

        work = Path(tmp) / "work"
        work.mkdir()
        remote = Path(tmp) / "remote.git"

        def git(*args):
            return subprocess.run(
                ["git", *args],
                cwd=str(work),
                check=True,
                capture_output=True,
                text=True,
            )

        git("init", "-q")
        git("config", "user.email", "mcp@example.com")
        git("config", "user.name", "MCP Test")
        (work / "app.py").write_text(
            "def run():\n    return 1\n", encoding="utf-8"
        )
        git("add", ".")
        git("commit", "-q", "-m", "base")
        git("branch", "-M", "main")
        base = git("rev-parse", "HEAD").stdout.strip()
        git("checkout", "-q", "-b", "feat/review")
        (work / "app.py").write_text(
            "def run():\n    return 2\n", encoding="utf-8"
        )
        git("commit", "-q", "-am", "feat")
        head = git("rev-parse", "HEAD").stdout.strip()
        subprocess.run(
            ["git", "clone", "--bare", str(work), str(remote)],
            check=True,
            capture_output=True,
            text=True,
        )
        self.project.repo_url = str(remote)
        self.project.save(update_fields=["repo_url"])
        mirror = git_ops.mirror_path(self.project)
        mirror.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(remote, mirror)

        story = Story.objects.create(
            team=self.team,
            story_no="COL-30",
            no_seq=30,
            type="feat",
            title="仓库评审",
            creator=self.member,
            assignee=self.member,
            project=self.project,
            branch_name="feat/review",
            base_branch="main",
            status=Story.STATUS_PLANNING,
        )
        if not with_change_set:
            return story
        return ChangeSet.objects.create(
            project=self.project,
            story=story,
            branch_name="feat/review",
            base_branch="main",
            head_sha=head,
            fork_point_sha=base,
            title="仓库评审",
            creator=self.member,
        )

    def test_create_change_set_advances_story_when_explicit(self):
        story = self.make_git_change_set(with_change_set=False)
        _, raw = self.issue(
            self.member,
            ["review:read", "review:write", "story:read", "story:write"],
        )
        _, result, text = self.call(
            raw,
            "create_change_set",
            {"story_id": story.id, "advance_to_pending_accept": True},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertEqual(payload["story"]["status"], "pending_accept")
        self.assertEqual(
            [row["action"] for row in payload["transitions"]],
            ["start", "submit_test", "submit_accept"],
        )
        self.assertTrue(payload["change_set"]["id"])
        self.assertNotIn("warnings", payload)
        story.refresh_from_db()
        self.assertEqual(story.status, "pending_accept")
        self.assertEqual(ChangeSet.objects.filter(story=story).count(), 1)

    def test_create_change_set_default_keeps_status(self):
        story = self.make_git_change_set(with_change_set=False)
        _, raw = self.issue(self.member, ["review:read", "review:write"])
        _, result, text = self.call(
            raw,
            "create_change_set",
            {"story_id": story.id},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        story.refresh_from_db()
        self.assertEqual(story.status, "planning")
        self.assertTrue(payload["change_set"]["id"])
        self.assertTrue(
            any("尚未进入待验收" in item for item in payload.get("warnings", []))
        )

    def test_list_commits_and_commit_diff_without_local_repo(self):
        change_set = self.make_git_change_set()
        _, raw = self.issue(self.member, ["review:read"])

        _, result, text = self.call(
            raw,
            "list_change_set_commits",
            {"change_set_id": change_set.id},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertEqual(len(payload["commits"]), 1)
        sha = payload["commits"][0]["sha"]

        _, result, text = self.call(
            raw,
            "get_commit_diff",
            {"change_set_id": change_set.id, "sha": sha[:8]},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertEqual(payload["sha"], sha)
        self.assertEqual(payload["files"][0]["path"], "app.py")
        self.assertIn("return 2", payload["files"][0]["patch"])

    def test_commit_diff_rejects_sha_outside_change_set(self):
        change_set = self.make_git_change_set()
        _, raw = self.issue(self.member, ["review:read"])
        _, result, text = self.call(
            raw,
            "get_commit_diff",
            {"change_set_id": change_set.id, "sha": "f" * 40},
            endpoint="review",
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(
            json.loads(text)["error"]["code"], "COMMIT_NOT_IN_CHANGE"
        )

    def test_submit_round_advances_story_to_pending_accept(self):
        change_set = self.make_git_change_set()
        _, raw = self.issue(
            self.member,
            ["review:read", "review:write", "story:write"],
        )
        _, result, text = self.call(
            raw,
            "submit_review_round",
            {
                "change_set_id": change_set.id,
                "head_sha": change_set.head_sha,
                "verdict": "clean",
                "summary": "没有发现问题",
                "idempotency_key": "round-advance",
            },
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertEqual(payload["story"]["status"], "pending_accept")
        self.assertEqual(
            [row["action"] for row in payload["story_transitions"]],
            ["start", "submit_test", "submit_accept"],
        )
        self.assertNotIn("warnings", payload)
        change_set.story.refresh_from_db()
        self.assertEqual(change_set.story.status, "pending_accept")

    def test_submit_round_with_issues_does_not_advance_story(self):
        change_set = self.make_git_change_set()
        _, raw = self.issue(
            self.member,
            ["review:read", "review:write", "story:write"],
        )
        _, result, text = self.call(
            raw,
            "submit_review_round",
            {
                "change_set_id": change_set.id,
                "head_sha": change_set.head_sha,
                "verdict": "issues_found",
                "summary": "还有问题",
                "comments": [
                    {
                        "file_path": "app.py",
                        "line_no": 2,
                        "severity": "p2",
                        "body": "返回值不对",
                    }
                ],
                "idempotency_key": "round-issues-no-advance",
            },
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertEqual(payload["story"]["status"], "planning")
        self.assertEqual(payload["story_transitions"], [])
        change_set.story.refresh_from_db()
        self.assertEqual(change_set.story.status, "planning")

    def test_submit_round_and_verdict(self):
        change_set = self.make_git_change_set()
        _, raw = self.issue(self.member, ["review:read", "review:write"])
        _, result, text = self.call(
            raw,
            "submit_review_round",
            {
                "change_set_id": change_set.id,
                "head_sha": change_set.head_sha,
                "verdict": "issues_found",
                "summary": "返回值不对",
                "comments": [
                    {
                        "file_path": "app.py",
                        "line_no": 2,
                        "severity": "p1",
                        "body": "返回值应为 1",
                    }
                ],
                "idempotency_key": "round-1",
            },
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertEqual(payload["counts"]["new"], 1)
        run = AIReviewRun.objects.get(change_set=change_set)
        self.assertEqual(run.origin, AIReviewRun.ORIGIN_EXTERNAL)
        comment = ReviewComment.objects.get(ai_run=run)
        self.assertEqual(comment.issue_state, ReviewComment.STATE_NEW)

        # 重复提交同一幂等键，不新增轮次
        _, result, text = self.call(
            raw,
            "submit_review_round",
            {
                "change_set_id": change_set.id,
                "head_sha": change_set.head_sha,
                "verdict": "issues_found",
                "summary": "返回值不对",
                "comments": [
                    {
                        "file_path": "app.py",
                        "line_no": 2,
                        "severity": "p1",
                        "body": "返回值应为 1",
                    }
                ],
                "idempotency_key": "round-1",
            },
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(AIReviewRun.objects.filter(change_set=change_set).count(), 1)

        # 第二轮声明已修复
        _, result, text = self.call(
            raw,
            "submit_review_round",
            {
                "change_set_id": change_set.id,
                "head_sha": change_set.head_sha,
                "verdict": "clean",
                "summary": "已修复",
                "fixed_previous": [comment.id],
                "idempotency_key": "round-2",
            },
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        comment.refresh_from_db()
        self.assertEqual(comment.issue_state, ReviewComment.STATE_FIXED)

        # 验收负责人下通过结论
        _, acceptor_raw = self.issue(
            self.acceptor,
            ["review:read", "review:write", "review:accept"],
        )
        _, result, text = self.call(
            acceptor_raw,
            "submit_review_verdict",
            {
                "change_set_id": change_set.id,
                "verdict": "approve",
                "summary": "通过",
                "confirm": (
                    f"APPROVE {change_set.id} {change_set.head_sha[:8]}"
                ),
            },
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        change_set.refresh_from_db()
        self.assertEqual(change_set.status, ChangeSet.STATUS_APPROVED)

    def test_review_read_tools(self):
        change_set = self.make_git_change_set()
        _, raw = self.issue(self.member, ["review:read", "review:write"])
        _, result, text = self.call(
            raw,
            "get_change_set_diff",
            {"change_set_id": change_set.id},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        diff = json.loads(text)
        self.assertEqual(diff["files"][0]["path"], "app.py")

        _, result, text = self.call(
            raw,
            "read_repo_file",
            {"change_set_id": change_set.id, "path": "app.py", "start": 1, "end": 5},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)

        _, result, text = self.call(
            raw,
            "search_repo_code",
            {"change_set_id": change_set.id, "pattern": "return"},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertGreaterEqual(json.loads(text)["count"], 1)

        _, result, text = self.call(
            raw,
            "list_review_rounds",
            {"change_set_id": change_set.id},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["rounds"], [])

        _, result, text = self.call(
            raw,
            "get_review_gate",
            {"change_set_id": change_set.id},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertIn("gate", json.loads(text))

        _, result, text = self.call(
            raw,
            "sync_change_set",
            {"change_set_id": change_set.id},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)

        _, result, text = self.call(
            raw,
            "wait_review_update",
            {"change_set_id": change_set.id, "after_round": 0, "timeout_s": 1},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["status"], "pending")

    def test_review_comment_tools(self):
        change_set = self.make_git_change_set()
        _, raw = self.issue(self.member, ["review:read", "review:write"])
        _, result, text = self.call(
            raw,
            "submit_review_round",
            {
                "change_set_id": change_set.id,
                "head_sha": change_set.head_sha,
                "verdict": "issues_found",
                "comments": [
                    {
                        "file_path": "app.py",
                        "line_no": 2,
                        "severity": "p0",
                        "body": "阻断问题",
                    }
                ],
                "idempotency_key": "round-p0",
            },
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        comment = ReviewComment.objects.filter(change_set=change_set).first()
        self.assertIsNotNone(comment)

        _, result, text = self.call(
            raw,
            "reply_review_comment",
            {
                "change_set_id": change_set.id,
                "parent_id": comment.id,
                "body": "收到，马上改",
            },
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)

        _, result, text = self.call(
            raw,
            "resolve_review_comment",
            {"change_set_id": change_set.id, "comment_id": comment.id},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)

        _, result, text = self.call(
            raw,
            "submit_review_round",
            {
                "change_set_id": change_set.id,
                "head_sha": change_set.head_sha,
                "verdict": "issues_found",
                "comments": [
                    {
                        "file_path": "app.py",
                        "line_no": 2,
                        "severity": "p0",
                        "body": "阻断问题仍在",
                    }
                ],
                "idempotency_key": "round-p0-2",
            },
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        latest = (
            ReviewComment.objects.filter(change_set=change_set)
            .order_by("-id")
            .first()
        )
        _, acceptor_raw = self.issue(
            self.acceptor, ["review:read", "review:accept"]
        )
        _, result, text = self.call(
            acceptor_raw,
            "confirm_review_comment",
            {"change_set_id": change_set.id, "comment_id": latest.id},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        latest.refresh_from_db()
        self.assertTrue(latest.confirmed_by_human)

    def test_list_and_get_change_set(self):
        change_set = self.make_change_set()
        _, raw = self.issue(self.member, ["review:read"])
        _, result, text = self.call(
            raw,
            "list_change_sets",
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["total"], 1)

        _, result, text = self.call(
            raw,
            "get_change_set",
            {"change_set_id": change_set.id},
            endpoint="review",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertEqual(payload["change_set"]["head_sha"], "a" * 40)
        self.assertIn("readiness", payload)

    def test_submit_round_stale_head(self):
        change_set = self.make_change_set()
        _, raw = self.issue(self.member, ["review:read", "review:write"])
        _, result, text = self.call(
            raw,
            "submit_review_round",
            {
                "change_set_id": change_set.id,
                "head_sha": "c" * 40,
                "verdict": "clean",
                "idempotency_key": "round-1",
            },
            endpoint="review",
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "STALE_HEAD")

    def test_member_cannot_submit_verdict(self):
        change_set = self.make_change_set()
        _, raw = self.issue(
            self.member, ["review:read", "review:write", "review:accept"]
        )
        _, result, text = self.call(
            raw,
            "submit_review_verdict",
            {
                "change_set_id": change_set.id,
                "verdict": "approve",
                "confirm": f"APPROVE {change_set.id} aaaaaaaa",
            },
            endpoint="review",
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(json.loads(text)["error"]["code"], "ROLE_NOT_ALLOWED")


class DeliveryToolTests(McpBaseTest):
    def setUp(self):
        super().setUp()
        # 每个用例独立日志目录，避免测试库 ID 重置后读到上一次的 1.log
        self._log_root = tempfile.mkdtemp(prefix="mcp-deploy-logs-")
        self.addCleanup(shutil.rmtree, self._log_root, True)
        self._log_override = override_settings(DELIVERY_LOG_ROOT=self._log_root)
        self._log_override.enable()
        self.addCleanup(self._log_override.disable)

    def make_pipeline(self, **kwargs):
        data = {
            "team": self.team,
            "project": self.project,
            "name": "预发",
            "environment": Pipeline.ENV_STAGING,
            "work_dir": "/tmp/app",
            "default_branch": "dev",
            "production_branch": "main",
            "allowed_branches": ["dev", "main"],
            "stages": [
                {
                    "key": "build",
                    "name": "构建",
                    "type": "shell",
                    "command": "echo ok",
                }
            ],
            "enabled": True,
        }
        data.update(kwargs)
        return Pipeline.objects.create(**data)

    def test_list_and_preflight(self):
        pipeline = self.make_pipeline()
        _, raw = self.issue(self.member, ["deploy:read"])
        _, result, text = self.call(
            raw, "list_pipelines", endpoint="delivery"
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["results"][0]["id"], pipeline.id)

        _, result, text = self.call(
            raw,
            "preflight_deploy",
            {"pipeline_id": pipeline.id, "branch": "main"},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertTrue(payload["production"])
        codes = {item["code"] for item in payload["blockers"]}
        self.assertIn("PROD_SCOPE_REQUIRED", codes)
        self.assertIn("PROD_ROLE_REQUIRED", codes)

    def test_run_disabled_pipeline_blocked(self):
        pipeline = self.make_pipeline(enabled=False)
        _, raw = self.issue(self.member, ["deploy:read", "deploy:run"])
        _, result, text = self.call(
            raw,
            "run_pipeline",
            {"pipeline_id": pipeline.id, "idempotency_key": "run-1"},
            endpoint="delivery",
        )
        self.assertTrue(result.get("isError"))
        body = json.loads(text)
        self.assertEqual(body["error"]["code"], "PREFLIGHT_FAILED")
        codes = {
            item["code"] for item in body["error"]["detail"]["blockers"]
        }
        self.assertIn("PIPELINE_DISABLED", codes)

    def test_production_requires_prod_scope(self):
        pipeline = self.make_pipeline()
        _, raw = self.issue(self.member, ["deploy:read", "deploy:run"])
        _, result, text = self.call(
            raw,
            "run_pipeline",
            {
                "pipeline_id": pipeline.id,
                "branch": "main",
                "idempotency_key": "run-2",
            },
            endpoint="delivery",
        )
        self.assertTrue(result.get("isError"))
        body = json.loads(text)
        self.assertEqual(body["error"]["code"], "PREFLIGHT_FAILED")
        codes = {
            item["code"] for item in body["error"]["detail"]["blockers"]
        }
        self.assertIn("PROD_SCOPE_REQUIRED", codes)

    @override_settings(DELIVERY_WORKER="queue")
    def test_run_staging_queued_and_idempotent(self):
        pipeline = self.make_pipeline()
        _, raw = self.issue(self.member, ["deploy:read", "deploy:run"])
        args = {
            "pipeline_id": pipeline.id,
            "branch": "dev",
            "idempotency_key": "run-ok",
        }
        _, result, text = self.call(
            raw, "run_pipeline", args, endpoint="delivery"
        )
        self.assertFalse(result.get("isError"), text)
        first = json.loads(text)["deployment"]
        self.assertEqual(first["status"], "queued")
        _, result, text = self.call(
            raw, "run_pipeline", args, endpoint="delivery"
        )
        self.assertFalse(result.get("isError"), text)
        second = json.loads(text)["deployment"]
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(Deployment.objects.count(), 1)

    @override_settings(DELIVERY_WORKER="queue")
    def test_pipeline_options_deploy_story_log_wait_rollback(self):
        pipeline = self.make_pipeline()
        story = Story.objects.create(
            team=self.team,
            project=self.project,
            story_no="COL-60",
            no_seq=60,
            type="feat",
            title="部署",
            creator=self.owner,
            branch_name="dev",
        )
        CodeBranch.objects.create(
            project=self.project,
            name="dev",
            base_branch="main",
            head_sha="a" * 40,
        )
        _, raw = self.issue(
            self.owner, ["deploy:read", "deploy:run", "deploy:prod"]
        )

        _, result, text = self.call(
            raw, "get_pipeline", {"pipeline_id": pipeline.id}, endpoint="delivery"
        )
        self.assertFalse(result.get("isError"), text)

        _, result, text = self.call(
            raw,
            "get_deploy_options",
            {"pipeline_id": pipeline.id},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertIn("dev", [row["name"] for row in json.loads(text)["results"]])

        _, result, text = self.call(
            raw,
            "deploy_story",
            {
                "story_id": story.id,
                "environment": "staging",
                "idempotency_key": "story-deploy",
            },
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        deployment = json.loads(text)["deployment"]
        self.assertEqual(deployment["status"], "queued")

        _, result, text = self.call(
            raw,
            "get_deployment",
            {"deployment_id": deployment["id"]},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)

        _, result, text = self.call(
            raw,
            "tail_deployment_log",
            {"deployment_id": deployment["id"]},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["lines"], [])

        _, result, text = self.call(
            raw,
            "wait_deployment",
            {"deployment_id": deployment["id"], "timeout_s": 1},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertTrue(json.loads(text).get("pending"))

        Deployment.objects.filter(id=deployment["id"]).update(
            status=Deployment.STATUS_SUCCESS
        )
        _, result, text = self.call(
            raw,
            "rollback_deployment",
            {
                "deployment_id": deployment["id"],
                "confirm": f"ROLLBACK {deployment['id']}",
            },
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["rollback_of"], deployment["id"])

    def test_get_and_cancel_deployment(self):
        pipeline = self.make_pipeline()
        deployment = Deployment.objects.create(
            team=self.team,
            pipeline=pipeline,
            pipeline_name=pipeline.name,
            branch="dev",
            status=Deployment.STATUS_RUNNING,
            operator=self.member,
            operator_name="member",
        )
        _, raw = self.issue(self.member, ["deploy:read", "deploy:run"])
        _, result, text = self.call(
            raw,
            "get_deployment",
            {"deployment_id": deployment.id},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        _, result, text = self.call(
            raw,
            "cancel_deployment",
            {"deployment_id": deployment.id},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertTrue(json.loads(text)["cancel_requested"])
