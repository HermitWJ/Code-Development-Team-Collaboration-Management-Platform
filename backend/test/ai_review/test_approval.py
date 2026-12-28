"""审批通过后停止 AI 评审的单元测试。"""

from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from apps.ai_review.models import AIReviewRun
from apps.ai_review.service import cancel_for_approval, enqueue_refresh, run_pending
from apps.code.models import ChangeSet, CodeReview
from apps.stories.models import Project, Story
from apps.teams.services import create_team

User = get_user_model()


class ApprovalStopsAIReviewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="ai-owner", password="x")
        self.team = create_team(self.user, "AI 评审团队", "AIR")
        self.project = Project.objects.create(
            team=self.team, name="平台", slug="ai-platform", main_branch="main"
        )
        self.story = Story.objects.create(
            team=self.team,
            project=self.project,
            story_no="AIR-1",
            no_seq=1,
            type="feat",
            title="通过后停止评审",
            creator=self.user,
            status=Story.STATUS_PENDING_ACCEPT,
        )
        self.change_set = ChangeSet.objects.create(
            project=self.project,
            story=self.story,
            branch_name="feat/air",
            base_branch="main",
            head_sha="a" * 40,
            fork_point_sha="b" * 40,
            title="通过后停止评审",
            creator=self.user,
            status=ChangeSet.STATUS_IN_REVIEW,
        )

    def make_run(self, status=AIReviewRun.STATUS_QUEUED):
        return AIReviewRun.objects.create(
            change_set=self.change_set,
            head_sha=self.change_set.head_sha,
            round_no=1,
            status=status,
        )

    def test_cancel_for_approval_cancels_active_runs(self):
        queued = self.make_run()
        running = self.make_run(AIReviewRun.STATUS_RUNNING)

        cancel_for_approval(self.change_set)

        queued.refresh_from_db()
        running.refresh_from_db()
        self.assertEqual(queued.status, AIReviewRun.STATUS_CANCELLED)
        self.assertEqual(running.status, AIReviewRun.STATUS_CANCELLED)

    @patch("apps.ai_review.service.trigger_review")
    @patch("apps.ai_review.service.config_auto_refresh", return_value=True)
    @patch("apps.ai_review.service.config.enabled", return_value=True)
    def test_enqueue_refresh_skipped_after_human_approve(
        self, enabled, auto_refresh, trigger
    ):
        CodeReview.objects.create(
            change_set=self.change_set,
            reviewer=self.user,
            verdict=CodeReview.VERDICT_APPROVE,
            head_sha=self.change_set.head_sha,
            summary="通过",
        )

        self.assertIsNone(enqueue_refresh(self.change_set))
        trigger.assert_not_called()

    @patch("apps.ai_review.service.execute_review")
    def test_run_pending_cancels_when_change_set_approved(self, execute):
        run = self.make_run()
        self.change_set.status = ChangeSet.STATUS_APPROVED
        self.change_set.save(update_fields=["status"])

        run_pending()

        run.refresh_from_db()
        self.assertEqual(run.status, AIReviewRun.STATUS_CANCELLED)
        execute.assert_not_called()
