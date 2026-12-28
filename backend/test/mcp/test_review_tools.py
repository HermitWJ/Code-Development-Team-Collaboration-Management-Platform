"""MCP 代码评审工具的单元测试。"""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from apps.ai_review.models import AIReviewRun
from apps.code import git_ops
from apps.code.models import ChangeSet, CodeBranch, ReviewComment
from apps.stories.models import Project, Story, StoryTransition
from .base import McpBaseTest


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
