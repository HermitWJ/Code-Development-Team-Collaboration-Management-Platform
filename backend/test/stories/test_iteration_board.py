"""迭代看板接口的单元测试。"""

from datetime import timedelta
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from apps.stories.models import Iteration, Project, Story
from apps.teams.models import TeamCounter, TeamMember
from apps.teams.services import create_team

User = get_user_model()


class IterationBoardTests(TestCase):
    """迭代看板：分类过滤、进度口径与按负责人分组。"""

    def setUp(self):
        self.owner = User.objects.create_user(username="iter-owner", password="x")
        self.member = User.objects.create_user(
            username="hermit", password="x", first_name="何同学"
        )
        self.team = create_team(self.owner, "迭代团队", "IT")
        TeamMember.objects.create(
            team=self.team, user=self.member, role=TeamMember.ROLE_MEMBER
        )
        self.project = Project.objects.create(
            team=self.team, name="迭代项目", slug="iter-proj", main_branch="main"
        )
        today = timezone.localdate()
        self.iteration = Iteration.objects.create(
            team=self.team,
            name="20261207-20261211",
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=2),
            status=Iteration.STATUS_ACTIVE,
        )
        self.story = Story.objects.create(
            team=self.team,
            project=self.project,
            story_no="IT-1",
            no_seq=1,
            type="feat",
            category=Story.CATEGORY_STORY,
            iteration=self.iteration,
            title="迭代看板",
            creator=self.owner,
            assignee=self.member,
            status=Story.STATUS_RELEASED,
            acceptance_criteria=[{"text": "左侧迭代卡片可点选"}],
        )
        self.bug = Story.objects.create(
            team=self.team,
            project=self.project,
            story_no="IT-2",
            no_seq=2,
            type="fix",
            category=Story.CATEGORY_BUG,
            iteration=self.iteration,
            title="缺陷卡片",
            creator=self.owner,
            assignee=self.member,
            status=Story.STATUS_DEVELOPING,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        # 手工落库的单据不走发号器，这里把计数器对齐到 IT-2，后续 POST 才拿 IT-3
        counter, _ = TeamCounter.objects.get_or_create(team=self.team)
        counter.last_no = 2
        counter.save(update_fields=["last_no"])

    def test_iteration_counts_use_done_over_total(self):
        response = self.client.get(
            f"/api/v1/teams/{self.team.id}/iterations/"
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload), 1)
        counts = payload[0]["counts"]
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["done"], 1)
        self.assertEqual(counts["percent"], 50)
        self.assertEqual(counts["story"], {"total": 1, "done": 1})
        self.assertEqual(counts["bug"], {"total": 1, "done": 0})
        self.assertEqual(payload[0]["status"], "active")
        self.assertEqual(payload[0]["status_label"], "开启中")

    def test_detail_groups_items_by_assignee_with_story_first(self):
        response = self.client.get(
            f"/api/v1/teams/{self.team.id}/iterations/{self.iteration.id}/"
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["groups"]), 1)
        group = payload["groups"][0]
        self.assertEqual(group["assignee"]["username"], "hermit")
        self.assertEqual(group["assignee"]["display_name"], "何同学")
        self.assertEqual([row["category"] for row in group["items"]], ["story", "bug"])
        self.assertEqual(group["story"], {"total": 1, "done": 1})
        self.assertEqual(group["bug"], {"total": 1, "done": 0})

    def test_story_list_filters_category(self):
        response = self.client.get(
            f"/api/v1/teams/{self.team.id}/stories/",
            {"category": Story.CATEGORY_BUG},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["results"][0]["story_no"], "IT-2")
        self.assertEqual(payload["results"][0]["category"], "bug")

    def test_bug_category_forces_fix_type(self):
        response = self.client.post(
            f"/api/v1/teams/{self.team.id}/stories/",
            {"category": Story.CATEGORY_BUG, "type": "feat", "title": "缺陷固定 fix"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["category"], "bug")
        self.assertEqual(response.data["type"], "fix")
        self.assertEqual(response.data["commit_title"].split(":")[0], "fix")

    def test_bug_create_without_type_defaults_fix(self):
        response = self.client.post(
            f"/api/v1/teams/{self.team.id}/stories/",
            {"category": Story.CATEGORY_BUG, "title": "不传类型的缺陷"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["type"], "fix")

    def test_update_category_story_resets_legacy_fix(self):
        response = self.client.patch(
            f"/api/v1/teams/{self.team.id}/stories/{self.bug.id}/",
            {"version": self.bug.version, "category": Story.CATEGORY_STORY},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["category"], "story")
        self.assertEqual(response.data["type"], "feat")
        self.bug.refresh_from_db()
        self.assertEqual(self.bug.type, "feat")

    def test_iteration_rename_duplicate_returns_409(self):
        today = timezone.localdate()
        Iteration.objects.create(
            team=self.team,
            name="20261130-20261204",
            start_date=today - timedelta(days=9),
            end_date=today - timedelta(days=5),
            status=Iteration.STATUS_CLOSED,
        )
        response = self.client.patch(
            f"/api/v1/teams/{self.team.id}/iterations/{self.iteration.id}/",
            {"name": "20261130-20261204"},
            format="json",
        )
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data["code"], "ITERATION_EXISTS")
