"""需求单推进原子性与验收同步的单元测试。"""

from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from apps.common.exceptions import ApiError
from apps.stories import services
from apps.stories.models import Iteration, Project, Story
from apps.stories.services import advance_to_pending_accept, perform_transition
from apps.teams.services import create_team

User = get_user_model()


class AdvanceStoryAtomicTests(TestCase):
    def test_failure_rolls_back_previous_steps(self):
        user = User.objects.create_user(username="advance", password="x")
        team = create_team(user, "推进团队", "AD")
        story = Story.objects.create(
            team=team,
            story_no="AD-1",
            no_seq=1,
            type="feat",
            title="推进",
            creator=user,
            assignee=user,
            status=Story.STATUS_PLANNING,
        )
        real = services.perform_transition
        calls = {"count": 0}

        def flaky(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 3:
                raise ApiError(409, "BOOM", "第三步失败")
            return real(*args, **kwargs)

        with patch("apps.stories.services.perform_transition", side_effect=flaky):
            with self.assertRaises(ApiError):
                advance_to_pending_accept(story, user, "owner", "测试回滚")
        story.refresh_from_db()
        self.assertEqual(story.status, Story.STATUS_PLANNING)
        self.assertEqual(
            Story.objects.get(id=story.id).status, Story.STATUS_PLANNING
        )


class AcceptSyncTests(TestCase):
    @patch("apps.code.review_service.release_gate_error")
    @patch("apps.code.sync_service.schedule_project_sync")
    def test_accept_schedules_project_sync(self, schedule, _gate):
        user = User.objects.create_user(username="acceptor", password="x")
        team = create_team(user, "验收团队", "AC")
        project = Project.objects.create(
            team=team, name="项目", slug="proj", main_branch="main"
        )
        story = Story.objects.create(
            team=team,
            project=project,
            story_no="AC-1",
            no_seq=1,
            type="feat",
            title="验收同步",
            creator=user,
            status=Story.STATUS_PENDING_ACCEPT,
        )
        with self.captureOnCommitCallbacks(execute=True):
            perform_transition(story, user, "owner", "accept", 1, "")
        schedule.assert_called_once_with(project.id, source="accept")
