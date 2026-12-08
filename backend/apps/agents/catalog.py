"""MCP 工具目录：平台侧「能授权哪些能力」的唯一来源。

这里是元数据，不是实现：工具真正怎么读仓库在 ToolSession 里。新增能力
只需要在目录登记一条，平台配置页自动出现勾选项，运行时自动可发现。
"""

# 工具作用域：当前只有评审只读；后续可扩 workspace:read / story:write
SCOPE_REVIEW_READ = "review:read"

# 能力包（按功能类型注册）：页面按包折叠展示，包内工具可一键全选。
# 新增一类能力时在这里登记一个包，再把工具挂到 pack 上，前端自动分组。
TOOL_PACKS = [
    {
        "key": "aicr_review",
        "label": "AICR 评审能力",
        "summary": "读取变更集、需求单、代码上下文与团队规则，供评审类智能体使用。",
        "scenes": ["code_review", "pr_assistant", "requirement_review"],
        # 自定义场景按关键词识别，避免只能选预置枚举才适配能力包
        "keywords": ["评审", "审查", "review", "代码", "aicr"],
        "scope": SCOPE_REVIEW_READ,
    },
]

PACK_BY_KEY = {item["key"]: item for item in TOOL_PACKS}

TOOL_CATALOG = [
    {
        "name": "get_story_context",
        "title": "读取需求单",
        "description": "读取本变更集关联需求单的标题、描述、验收标准与状态流转。",
        "scope": SCOPE_REVIEW_READ,
        "pack": "aicr_review",
        "read_only": True,
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_story_commits",
        "title": "读取关联提交",
        "description": "读取该需求单关联的全部 commit 标题、作者与规模。",
        "scope": SCOPE_REVIEW_READ,
        "pack": "aicr_review",
        "read_only": True,
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "list_changes",
        "title": "列出变更文件",
        "description": "列出本次变更涉及的文件与增删行数。",
        "scope": SCOPE_REVIEW_READ,
        "pack": "aicr_review",
        "read_only": True,
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "read_file",
        "title": "读取文件片段",
        "description": (
            "读取仓库中某个文件的片段（默认 head 版本）。"
            "用于查看 diff 之外的必要上下文，例如权限装饰器、调用方。"
        ),
        "scope": SCOPE_REVIEW_READ,
        "pack": "aicr_review",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "仓库相对路径"},
                "start": {"type": "integer", "description": "起始行，从 1 开始"},
                "end": {"type": "integer", "description": "结束行（含）"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "search_code",
        "title": "搜索代码",
        "description": (
            "在当前 head 的代码里按扩展正则搜索，返回文件、行号与命中行。"
            "用于判断是否已有同类实现、是否已有团队归属校验写法。"
        ),
        "scope": SCOPE_REVIEW_READ,
        "pack": "aicr_review",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "扩展正则"},
                "glob": {
                    "type": "string",
                    "description": "可选路径过滤，如 backend/apps/**/*.py",
                },
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "get_file_history",
        "title": "读取文件历史",
        "description": "读取某个文件最近的提交标题与作者，判断是否同一处反复返工。",
        "scope": SCOPE_REVIEW_READ,
        "pack": "aicr_review",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "get_team_rules",
        "title": "读取团队规则",
        "description": "读取团队评审规则库（人工沉淀的必须项与禁止项）。",
        "scope": SCOPE_REVIEW_READ,
        "pack": "aicr_review",
        "read_only": True,
        "parameters": {"type": "object", "properties": {}},
    },
]

TOOL_NAMES = tuple(item["name"] for item in TOOL_CATALOG)
TOOL_BY_NAME = {item["name"]: item for item in TOOL_CATALOG}


def _public_tool(item):
    return {
        "name": item["name"],
        "title": item["title"],
        "description": item["description"],
        "scope": item["scope"],
        "pack": item["pack"],
        "read_only": item["read_only"],
    }


def tool_packs():
    """按功能类型聚合的工具包：配置页渲染成折叠卡片，包内可全选。

    目录里登记了但没挂工具的包不返回，避免出现空卡片。
    """
    buckets = {}
    for item in TOOL_CATALOG:
        buckets.setdefault(item["pack"], []).append(_public_tool(item))
    rows = []
    for pack in TOOL_PACKS:
        tools = buckets.get(pack["key"]) or []
        if not tools:
            continue
        rows.append(
            {
                "key": pack["key"],
                "label": pack["label"],
                "summary": pack["summary"],
                "scenes": list(pack["scenes"]),
                "keywords": list(pack.get("keywords") or []),
                "scope": pack["scope"],
                "tools": tools,
                "tool_count": len(tools),
            }
        )
    return rows


def packs_for_scene(scene):
    """某个接入场景适配的能力包 key 列表（未登记的场景返回空）。"""
    return [item["key"] for item in TOOL_PACKS if scene in item["scenes"]]


def tool_specs(names=None):
    """转成 OpenAI tools 格式；names=None 表示全部，空列表表示没有工具。"""
    wanted = set(TOOL_NAMES) if names is None else set(names)
    specs = []
    for item in TOOL_CATALOG:
        if item["name"] not in wanted:
            continue
        specs.append(
            {
                "type": "function",
                "function": {
                    "name": item["name"],
                    "description": item["description"],
                    "parameters": item["parameters"],
                },
            }
        )
    return specs


def mcp_tools(names=None):
    """转成 MCP tools/list 的返回格式。"""
    wanted = set(TOOL_NAMES) if names is None else set(names)
    rows = []
    for item in TOOL_CATALOG:
        if item["name"] not in wanted:
            continue
        rows.append(
            {
                "name": item["name"],
                "title": item["title"],
                "description": item["description"],
                "inputSchema": item["parameters"],
                "annotations": {"readOnlyHint": item["read_only"]},
            }
        )
    return rows


def is_read_only(name):
    row = TOOL_BY_NAME.get(name)
    return bool(row and row["read_only"])
