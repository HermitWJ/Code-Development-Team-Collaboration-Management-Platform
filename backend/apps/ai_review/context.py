"""上下文包组装：决定"给模型看什么、给多少、缺什么"。

事实只有两处来源：数据库（需求单 / commit / 团队规则）与镜像仓库（diff / 源码）。
这一层不调用模型，也不做判断，只负责忠实地把材料准备好并标注缺口——
信息不足时上游（orchestrator）才知道该给 unknown 而不是硬编结论。
"""

import hashlib
import html
import re

from apps.ai_review import config
from apps.code import git_ops
from apps.stories.models import BranchCommit

TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"[ \t\u3000]+")
MAX_DESCRIPTION = 2000
MAX_COMMITS = 50
DEFAULT_RULES = """\
1. 只在本次改动行范围内提意见，不评价未改动的存量代码；
2. 每个接口必须校验团队归属（team_id），不得只按业务 id 直取数据；
3. 富文本必须经 sanitize_rich_text 后再前端渲染；
4. 不确定的问题不要提；无法判断时明确写 unknown 与缺什么信息；
5. 没有问题时直接给 clean 并列已检查项，不要为凑数补充建议。
"""


def plain_text(markup, limit=MAX_DESCRIPTION):
    """富文本转纯文本：描述栏存的是 bleach 净化后的 HTML。"""
    if not markup:
        return ""
    text = TAG_RE.sub(" ", markup)
    text = html.unescape(text)
    text = SPACE_RE.sub(" ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:limit]


def normalize_acceptance(story):
    """验收标准统一成 [{text}]；兼容字符串数组与对象数组。"""
    items = []
    for raw in getattr(story, "acceptance_criteria", None) or []:
        if isinstance(raw, dict):
            text = str(raw.get("text") or "").strip()
        else:
            text = str(raw or "").strip()
        if text:
            items.append({"text": text[:300]})
    return items


def build_story_block(change_set):
    story = change_set.story
    if story is None:
        return {
            "story": None,
            "acceptance": [],
            "gaps": ["变更集没有关联需求单，需求符合度无法判断"],
        }
    acceptance = normalize_acceptance(story)
    gaps = []
    if not acceptance:
        gaps.append("需求单未填写验收标准，需求符合度无法逐条判定")
    transitions = []
    for row in story.transitions.all()[:5]:
        transitions.append(
            {
                "from": row.from_status,
                "to": row.to_status,
                "remark": (row.remark or "")[:200],
            }
        )
    return {
        "story": {
            "story_no": story.story_no,
            "title": story.title,
            "type": story.type,
            "status": story.status,
            "priority": story.priority,
            "description": plain_text(story.description),
            "branch_name": story.branch_name,
            "transitions": transitions,
        },
        "acceptance": acceptance,
        "gaps": gaps,
    }


def build_commits_block(change_set):
    story = change_set.story
    if story is None:
        return []
    rows = (
        BranchCommit.objects.filter(story=story)
        .order_by("-committed_at", "-id")[:MAX_COMMITS]
    )
    return [
        {
            "sha": row.sha[:10],
            "title": row.title[:200],
            "author": row.author,
            "branch": row.branch_name,
            "additions": row.additions,
            "deletions": row.deletions,
        }
        for row in rows
    ]


def build_rules_block(team):
    raw = (getattr(team, "review_rules", "") or "").strip()
    text = f"{DEFAULT_RULES}\n{raw}".strip() if raw else DEFAULT_RULES
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    return {"text": text[:2000], "version": digest}


def build_diff_block(change_set, repo, base_sha=None):
    """本次变更的文件清单 + 逐文件 patch（单文件超长截断并标注）。

    传入 base_sha 时只算 base..head 的增量：上次评审过的 commit 不重复评。
    """
    head = change_set.head_sha
    base = base_sha or change_set.fork_point_sha
    if repo is None or not head or not base:
        return [], {}, 0, ["镜像仓库不可用或变更集缺少 head/迁出点，无法读取 diff"]
    files = git_ops.range_files(repo, base, head)
    patches = {}
    total = 0
    notes = []
    per_file_cap = max(4, config.max_diff_kb() // 2) * 1024
    for row in files:
        path = row["path"]
        if row.get("binary"):
            patches[path] = f"（二进制文件，未纳入评审：+{row['additions']}/-{row['deletions']}）"
            continue
        text = git_ops.range_patch(repo, base, head, path) or ""
        if len(text) > per_file_cap:
            text = text[:per_file_cap] + "\n…（该文件 diff 过长，已截断）"
            notes.append(f"{path} 的 diff 超出单文件上限，已截断")
        patches[path] = text
        total += len(text.encode("utf-8"))
    return files, patches, total, notes


def build_previous_block(change_set):
    """上一轮 AI 意见（未解决），复评时用于判定 仍存在/已修复/已过期。"""
    last_run = (
        change_set.ai_runs.filter(status="done").order_by("-id").first()
    )
    if last_run is None:
        return []
    rows = (
        change_set.comments.filter(is_ai=True, ai_run=last_run, parent__isnull=True)
        .order_by("file_path", "line_no")
        .values("id", "file_path", "line_no", "severity", "body")
    )
    items = []
    for row in rows:
        title = row["body"].splitlines()[0] if row["body"] else ""
        title = title.replace("【问题】", "").strip()[:160]
        items.append(
            {
                "id": row["id"],
                "file_path": row["file_path"],
                "line_no": row["line_no"],
                "severity": row["severity"],
                "title": title,
            }
        )
    return items


def build_context(change_set, base_sha=None):
    story_block = build_story_block(change_set)
    repo = git_ops.mirror_if_ready(change_set.project)
    files, patches, diff_bytes, diff_notes = build_diff_block(
        change_set, repo, base_sha=base_sha
    )
    rules = build_rules_block(change_set.project.team)
    gaps = list(story_block["gaps"]) + diff_notes
    if base_sha and base_sha != change_set.fork_point_sha:
        diff_notes = list(diff_notes) + [
            f"本轮只看增量 {base_sha[:10]}..{change_set.head_sha[:10]}（上次评审之后的提交）"
        ]
    return {
        "change_set": change_set,
        "base_sha": base_sha or change_set.fork_point_sha,
        "repo": repo,
        "story": story_block["story"],
        "acceptance": story_block["acceptance"],
        "gaps": gaps,
        "commits": build_commits_block(change_set),
        "files": files,
        "patches": patches,
        "diff_bytes": diff_bytes,
        "rules": rules,
        "previous": build_previous_block(change_set),
    }


def shard_files(files, patches, shard_kb=None, max_files=5):
    """按文件切簇：单片不超过 shard_kb，且不超过 max_files 个文件。

    同文件的多个 hunk 不拆（patch 是整文件取的），跨文件才有分片的意义。
    """
    limit = (shard_kb or config.shard_kb()) * 1024
    shards = []
    current = []
    current_bytes = 0
    for row in files:
        path = row["path"]
        size = len((patches.get(path) or "").encode("utf-8"))
        if current and (current_bytes + size > limit or len(current) >= max_files):
            shards.append(current)
            current = []
            current_bytes = 0
        current.append(path)
        current_bytes += size
    if current:
        shards.append(current)
    return shards or [[]]


def render_package(ctx, shard=None, shard_index=1, shard_total=1):
    """把上下文包渲染成 prompt 文本；shard 限定本次只看哪些文件。"""
    lines = []
    story = ctx["story"]
    lines.append("【变更元信息】")
    change_set = ctx["change_set"]
    lines.append(f"分支 {change_set.branch_name} → 基线 {change_set.base_branch}")
    lines.append(f"范围 {change_set.fork_point_sha[:10]}...{change_set.head_sha[:10]}")
    if shard is not None:
        lines.append(f"本次只看第 {shard_index}/{shard_total} 片文件")

    lines.append("\n【需求单】")
    if story:
        lines.append(
            f"{story['story_no']} 《{story['title']}》"
            f" 类型={story['type']} 优先级={story['priority']}"
        )
        if story["description"]:
            lines.append(f"描述：{story['description']}")
        for row in story["transitions"]:
            if row["remark"]:
                lines.append(
                    f"流转 {row['from']}→{row['to']}：{row['remark']}"
                )
    else:
        lines.append("（未关联需求单）")

    lines.append("\n【验收标准】")
    if ctx["acceptance"]:
        for index, item in enumerate(ctx["acceptance"], start=1):
            lines.append(f"{index}. {item['text']}")
    else:
        lines.append("（需求单未填写验收标准：需求符合度只能输出 unknown）")

    if ctx["commits"]:
        lines.append("\n【本需求关联的 commit】")
        for row in ctx["commits"]:
            lines.append(
                f"{row['sha']} {row['title']}"
                f"（{row['author']} +{row['additions']}/-{row['deletions']}）"
            )

    if ctx["previous"]:
        lines.append("\n【上一轮 AI 意见（复评时逐条判定其状态）】")
        for row in ctx["previous"]:
            lines.append(
                f"#{row['id']} {row['severity']} "
                f"{row['file_path']}:{row['line_no']} {row['title']}"
            )

    lines.append("\n【团队规则】")
    lines.append(ctx["rules"]["text"])

    lines.append("\n【本次改动】")
    targets = shard if shard is not None else [r["path"] for r in ctx["files"]]
    for path in targets:
        patch = ctx["patches"].get(path)
        if patch is None:
            continue
        lines.append(f"\n--- 文件：{path} ---")
        lines.append(patch)
    return "\n".join(lines)


def context_stats(ctx, shard=None):
    """本轮实际看到的范围，用于结论卡里的"覆盖"与 checked_scope。"""
    targets = shard if shard is not None else [r["path"] for r in ctx["files"]]
    additions = sum(
        row["additions"] for row in ctx["files"] if row["path"] in targets
    )
    return {
        "files": len(targets),
        "added_lines": additions,
        "requirements": len(ctx["acceptance"]),
        "security_categories": 6,
        "commits": len(ctx["commits"]),
        "diff_bytes": ctx["diff_bytes"],
        "repo_ready": ctx["repo"] is not None,
    }
