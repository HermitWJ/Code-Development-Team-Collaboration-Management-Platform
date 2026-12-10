"""回填历史 Markdown 说明的格式。

0007 只加字段；这里单独做数据迁移，保证已经执行过 0007 的库（本地开发库、
早期部署环境）也能补跑。判断逻辑保守：出现块级 HTML 标签就当富文本，
否则出现标题/列表/引用/代码块/表格/强调/链接任一特征才标记为 Markdown。
"""

import re

from django.db import migrations

HTML_TAG_RE = re.compile(
    r"<(p|div|br|h[1-6]|ul|ol|li|blockquote|pre|code|table|img|video|figure)\b",
    re.IGNORECASE,
)
MARKDOWN_BLOCK_RE = re.compile(r"(?m)^(?:#{1,6}\s|```|>\s|[-*+]\s|\d+\.\s)")
MARKDOWN_INLINE_RE = re.compile(
    r"\*\*[^*\n]+\*\*|`[^`\n]+`|!?\[[^\]\n]+\]\([^)\s]+\)"
)
TABLE_DIVIDER_RE = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")


def looks_like_markdown(text):
    body = (text or "").strip()
    if not body or HTML_TAG_RE.search(body):
        return False
    if MARKDOWN_BLOCK_RE.search(body) or MARKDOWN_INLINE_RE.search(body):
        return True
    table_lines = [line for line in body.splitlines() if "|" in line]
    return any(
        "-" in line and TABLE_DIVIDER_RE.fullmatch(line) for line in table_lines
    )


def backfill_markdown(apps, schema_editor):
    Story = apps.get_model("stories", "Story")
    rows = Story.objects.exclude(description="").filter(description_format="html")
    for story in rows.iterator():
        if looks_like_markdown(story.description):
            story.description_format = "markdown"
            story.save(update_fields=["description_format"])


class Migration(migrations.Migration):

    dependencies = [
        ("stories", "0007_story_description_format"),
    ]

    operations = [
        migrations.RunPython(backfill_markdown, migrations.RunPython.noop),
    ]
