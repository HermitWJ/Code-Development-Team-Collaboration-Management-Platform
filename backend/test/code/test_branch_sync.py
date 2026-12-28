"""主分支同步与分支记录的单元测试。"""

from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from apps.code import sync_service
from apps.code.models import CodeBranch
from apps.stories.models import Project
from apps.teams.services import create_team

User = get_user_model()


class MainBranchSyncTests(TestCase):
    """主线 head 必须落库：生产部署预检靠它拿 expected_commit。"""

    def setUp(self):
        self.user = User.objects.create_user(username="sync-owner", password="x")
        self.team = create_team(self.user, "同步团队", "SYN")
        self.project = Project.objects.create(
            team=self.team, name="平台", slug="sync-platform", main_branch="main"
        )

    @patch("apps.code.sync_service.git_ops.ensure_mirror")
    @patch("apps.code.sync_service.git_ops.rev_parse", return_value="a" * 40)
    def test_sync_main_branch_records_head(self, rev_parse, ensure_mirror):
        result = sync_service.sync_branch(self.project, "main")

        row = CodeBranch.objects.get(project=self.project, name="main")
        self.assertEqual(row.head_sha, "a" * 40)
        self.assertEqual(row.fork_point_sha, "a" * 40)
        self.assertEqual(row.commit_count, 0)
        self.assertEqual(result["head"], "a" * 40)

    @patch("apps.code.sync_service.git_ops.ensure_mirror")
    @patch("apps.code.sync_service.git_ops.rev_parse", return_value="b" * 40)
    @patch(
        "apps.code.sync_service.git_ops.local_branches",
        return_value={"main": "b" * 40, "feat/dev": "c" * 40},
    )
    @patch("apps.code.sync_service.git_ops.merge_base", return_value="c" * 40)
    @patch("apps.code.sync_service.git_ops.branch_commits", return_value=[])
    def test_sync_project_records_main(
        self, branch_commits, merge_base, local_branches, rev_parse, ensure_mirror
    ):
        sync_service.sync_project(self.project)

        row = CodeBranch.objects.get(project=self.project, name="main")
        self.assertEqual(row.head_sha, "b" * 40)

    @patch("apps.code.sync_service.git_ops.ensure_mirror")
    @patch("apps.code.sync_service.git_ops.rev_parse", return_value="d" * 40)
    @patch(
        "apps.code.sync_service.git_ops.local_branches",
        return_value={"main": "d" * 40},
    )
    def test_calibrate_updates_main_head(
        self, local_branches, rev_parse, ensure_mirror
    ):
        CodeBranch.objects.create(
            project=self.project,
            name="main",
            base_branch="main",
            head_sha="old",
            fork_point_sha="old",
        )

        sync_service.calibrate_project(self.project)

        row = CodeBranch.objects.get(project=self.project, name="main")
        self.assertEqual(row.head_sha, "d" * 40)
