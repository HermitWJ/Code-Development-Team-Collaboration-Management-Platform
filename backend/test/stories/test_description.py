"""需求单说明格式更新校验的单元测试。"""

from types import SimpleNamespace
from django.test import TestCase
from apps.common.exceptions import ApiError
from apps.stories.serializers import StoryUpdateSerializer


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
