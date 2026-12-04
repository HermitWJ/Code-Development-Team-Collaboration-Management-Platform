"""评审 agent 的只读工具集。

约束（与设计稿一致）：
- 只能读：show / grep / log / diff，不 checkout、不写工作区；
- 单次读 ≤ 200 行、整轮读 ≤ 6 次；搜索 ≤ 5 次、每次 ≤ 20 条；
- 工具异常一律转成 {"error": ...} 回灌模型，不抛给外层——
  agent 自己会换一种查法，抛异常等于整轮评审报废。
"""

import json

from apps.agents.catalog import tool_specs as _catalog_tool_specs
from apps.ai_review import config
from apps.ai_review.context import plain_text
from apps.code import git_ops

DENY_MARKERS = (
    ".env",
    ".local.",
    "/.git/",
    ".venv/",
    "node_modules/",
    "id_rsa",
    ".pem",
    ".key",
)

READ_MAX_LINES = 200
SEARCH_MAX = 20

# 兼容旧引用：工具目录已统一到 apps.agents.catalog，避免两处清单漂移
TOOL_SPECS = _catalog_tool_specs()


def _json(data):
    return json.dumps(data, ensure_ascii=False)[:6000]


def _denied(path):
    text = f"/{path}".replace("\\", "/").lower()
    return any(marker in text for marker in DENY_MARKERS)


class ToolBox:
    """绑定一个变更集的工具实例；预算用尽后返回错误提示而不是继续读。"""

    def __init__(self, ctx):
        self.ctx = ctx
        self.change_set = ctx["change_set"]
        self.repo = ctx["repo"]
        self.head = self.change_set.head_sha
        self.reads = 0
        self.searches = 0

    def call(self, name, arguments):
        try:
            args = arguments or {}
            if isinstance(args, str):
                args = json.loads(args or "{}")
            handler = getattr(self, f"_tool_{name}", None)
            if handler is None:
                return _json({"error": f"未知工具 {name}"})
            return handler(args)
        except Exception as exc:  # noqa: BLE001 - 工具失败要回灌给模型
            return _json({"error": f"{type(exc).__name__}: {exc}"})

    # -- 具体工具 ---------------------------------------------------------
    def _tool_get_story_context(self, args):
        story = self.ctx["story"]
        if not story:
            return _json({"error": "该变更集未关联需求单"})
        data = dict(story)
        data["description"] = plain_text(story.get("description"), 1500)
        data["acceptance"] = self.ctx["acceptance"]
        return _json(data)

    def _tool_get_story_commits(self, args):
        return _json(self.ctx["commits"])

    def _tool_list_changes(self, args):
        return _json(
            [
                {
                    "path": row["path"],
                    "additions": row["additions"],
                    "deletions": row["deletions"],
                    "binary": row.get("binary", False),
                }
                for row in self.ctx["files"]
            ]
        )

    def _tool_read_file(self, args):
        if self.reads >= config.max_file_reads():
            return _json({"error": "本轮读取次数已用尽，请直接给结论"})
        path = str(args.get("path") or "").strip().lstrip("/")
        if not path or _denied(path):
            return _json({"error": "该路径不允许读取"})
        if self.repo is None:
            return _json({"error": "镜像仓库不可用"})
        start = int(args.get("start") or 1)
        end = args.get("end")
        self.reads += 1
        data = git_ops.show_file(
            self.repo,
            self.head,
            path,
            start=start,
            end=end,
            max_lines=min(READ_MAX_LINES, config.max_file_lines()),
        )
        if data is None:
            return _json({"error": f"文件不存在或读取失败：{path}"})
        return _json(data)

    def _tool_search_code(self, args):
        if self.searches >= 5:
            return _json({"error": "本轮搜索次数已用尽，请直接给结论"})
        pattern = str(args.get("pattern") or "").strip()
        if not pattern:
            return _json({"error": "pattern 不能为空"})
        if self.repo is None:
            return _json({"error": "镜像仓库不可用"})
        self.searches += 1
        rows = git_ops.grep(
            self.repo,
            self.head,
            pattern,
            glob=args.get("glob") or None,
            limit=SEARCH_MAX,
        )
        return _json({"count": len(rows), "rows": rows})

    def _tool_get_file_history(self, args):
        path = str(args.get("path") or "").strip().lstrip("/")
        if not path or _denied(path):
            return _json({"error": "该路径不允许读取"})
        if self.repo is None:
            return _json({"error": "镜像仓库不可用"})
        rows = git_ops.recent_commits(self.repo, self.head, limit=30, path=path)
        return _json(
            [
                {"sha": row["sha"][:10], "title": row["title"], "author": row["author"]}
                for row in rows[-5:]
            ]
        )

    def _tool_get_team_rules(self, args):
        return _json(self.ctx["rules"])
