"""需求单说明格式的单元测试。

迁移回填与「切格式必须带正文」都是数据正确性问题：
前者决定历史 Markdown 会不会被当 HTML 渲染，后者决定新旧正文会不会串格式。
"""

from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.common.exceptions import ApiError
from apps.stories import services
from apps.stories.models import Iteration, Project, Story
from apps.stories.serializers import StoryUpdateSerializer
from apps.stories.services import advance_to_pending_accept, perform_transition
from apps.teams.models import TeamCounter, TeamMember
from apps.teams.services import create_team

MIGRATION = import_module(
    "apps.stories.migrations.0008_backfill_markdown_description_format"
)
User = get_user_model()


class MarkdownBackfillHeuristicTests(TestCase):
    def test_markdown_shapes_are_detected(self):
        samples = [
            "## 背景",
            "```\ncode\n```",
            "- 第一项\n- 第二项",
            "1. 第一步",
            "> 引用",
            "**粗体**",
            "`行内代码`",
            "[链接](https://example.com)",
            "| 字段 | 含义 |\n| --- | --- |\n| title | 标题 |",
        ]
        for text in samples:
            self.assertTrue(
                MIGRATION.looks_like_markdown(text), f"应识别为 Markdown：{text}"
            )

    def test_html_and_plain_text_stay_html(self):
        samples = [
            "<p>运营需要按月导出项目汇总</p>",
            "<ul><li>第一项</li></ul>",
            "按月份导出 CSV，空结果返回 404",
        ]
        for text in samples:
            self.assertFalse(
                MIGRATION.looks_like_markdown(text), f"不应识别为 Markdown：{text}"
            )

    def test_backfill_marks_only_markdown_rows(self):
        user = User.objects.create_user(username="backfill", password="x")
        team = create_team(user, "回填团队", "BF")
        markdown_story = Story.objects.create(
            team=team,
            story_no="BF-1",
            no_seq=1,
            type="feat",
            title="Markdown",
            creator=user,
            description="## 背景\n\n- 一项",
        )
        html_story = Story.objects.create(
            team=team,
            story_no="BF-2",
            no_seq=2,
            type="feat",
            title="富文本",
            creator=user,
            description="<p>正文</p>",
        )
        MIGRATION.backfill_markdown(django_apps, None)
        markdown_story.refresh_from_db()
        html_story.refresh_from_db()
        self.assertEqual(markdown_story.description_format, "markdown")
        self.assertEqual(html_story.description_format, "html")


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


class DescriptionFormatUpdateTests(TestCase):
    def current(self, fmt="html", description="<p>正文</p>"):
        return SimpleNamespace(
            description_format=fmt, description=description
        )

    def test_switch_format_without_body_is_rejected(self):
        serializer = StoryUpdateSerializer(
            data={"version": 1, "description_format": "markdown"},
            context={"team_id": 1, "story": self.current()},
        )
        with self.assertRaises(ApiError) as raised:
            serializer.is_valid()
        self.assertEqual(raised.exception.code, "DESCRIPTION_REQUIRED")

    def test_switch_format_with_body_keeps_markdown_source(self):
        markdown = "## 标题\n\n**粗体**"
        serializer = StoryUpdateSerializer(
            data={
                "version": 1,
                "description_format": "markdown",
                "description": markdown,
            },
            context={"team_id": 1, "story": self.current()},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["description"], markdown)

    def test_same_format_update_still_sanitizes_html(self):
        serializer = StoryUpdateSerializer(
            data={
                "version": 1,
                "description": "<script>x</script><p>ok</p>",
            },
            context={"team_id": 1, "story": self.current()},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("<script", serializer.validated_data["description"])
        self.assertIn("<p>ok</p>", serializer.validated_data["description"])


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
