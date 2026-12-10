"""需求单说明格式的单元测试。

迁移回填与「切格式必须带正文」都是数据正确性问题：
前者决定历史 Markdown 会不会被当 HTML 渲染，后者决定新旧正文会不会串格式。
"""

from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.common.exceptions import ApiError
from apps.stories import services
from apps.stories.models import Project, Story
from apps.stories.serializers import StoryUpdateSerializer
from apps.stories.services import advance_to_pending_accept, perform_transition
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
