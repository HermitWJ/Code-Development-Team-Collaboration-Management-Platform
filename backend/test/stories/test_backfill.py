"""历史 Markdown 说明格式回填启发式的单元测试。"""

from importlib import import_module
from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.test import TestCase
from apps.stories.models import Iteration, Project, Story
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
