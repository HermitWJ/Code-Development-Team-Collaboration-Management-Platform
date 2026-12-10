"""MCP scope 与团队角色门槛的唯一来源。

scope 只回答「令牌能申请哪些能力」，角色回答「这个人现在能不能做最终
决定」。两者同时满足才放行，所以降级/移出团队后不需要回改令牌。
"""

from apps.common.permissions import OWNER_ROLES, REVIEWER_ROLES
from apps.teams.models import TeamMember

ROLE_LABELS = {
    TeamMember.ROLE_OWNER: "管理员",
    TeamMember.ROLE_ACCEPTOR: "验收负责人",
    TeamMember.ROLE_MEMBER: "成员",
}

# None 表示任意团队成员都可使用
SCOPE_META = {
    "story:read": {
        "label": "读取需求单",
        "description": "项目、需求单、流转流水与验收门禁",
        "min_roles": None,
        "high_risk": False,
    },
    "story:write": {
        "label": "维护需求单",
        "description": "建单、改单、指派、提交测试/验收",
        "min_roles": None,
        "high_risk": False,
    },
    "story:accept": {
        "label": "验收与发布",
        "description": "验收通过/打回、发布需求单",
        "min_roles": REVIEWER_ROLES,
        "high_risk": True,
    },
    "story:admin": {
        "label": "删除需求单",
        "description": "软删除需求单（保留历史流水）",
        "min_roles": OWNER_ROLES,
        "high_risk": True,
    },
    "review:read": {
        "label": "读取评审",
        "description": "变更集、diff、文件、轮次与门禁",
        "min_roles": None,
        "high_risk": False,
    },
    "review:write": {
        "label": "提交评审",
        "description": "刷新变更集、提交轮次、回复与解决意见",
        "min_roles": None,
        "high_risk": False,
    },
    "review:accept": {
        "label": "评审结论",
        "description": "通过/要求修改、确认 AI 的 P0",
        "min_roles": REVIEWER_ROLES,
        "high_risk": True,
    },
    "deploy:read": {
        "label": "读取部署",
        "description": "流水线、部署记录与日志",
        "min_roles": None,
        "high_risk": False,
    },
    "deploy:run": {
        "label": "测试/预发部署",
        "description": "运行测试/预发流水线、取消、回退申请",
        "min_roles": None,
        "high_risk": False,
    },
    "deploy:prod": {
        "label": "生产部署",
        "description": "直接执行生产部署与回退",
        "min_roles": REVIEWER_ROLES,
        "high_risk": True,
    },
}

HIGH_RISK_SCOPES = {
    scope for scope, meta in SCOPE_META.items() if meta["high_risk"]
}

# 高风险 scope 依赖的基础写权限：令牌只勾最终动作时自动补齐，
# 否则对应工具的基础 scope 不满足，工具列表里看不到它。
SCOPE_REQUIRES = {
    "story:accept": ("story:write",),
    "deploy:prod": ("deploy:run",),
}

# 令牌模板：前端一键带出常用组合，真正校验仍以后端为准
TOKEN_TEMPLATES = [
    {
        "key": "read",
        "label": "只读",
        "description": "只查看需求单与评审，不改任何数据",
        "scopes": ["story:read", "review:read", "deploy:read"],
    },
    {
        "key": "dev",
        "label": "开发",
        "description": "建单、推进开发、提交评审轮次、发测试环境",
        "scopes": [
            "story:read",
            "story:write",
            "review:read",
            "review:write",
            "deploy:read",
            "deploy:run",
        ],
    },
    {
        "key": "full",
        "label": "全流程",
        "description": "含验收、评审通过与生产部署，仅管理员/验收负责人可签发",
        "scopes": [
            "story:read",
            "story:write",
            "story:accept",
            "review:read",
            "review:write",
            "review:accept",
            "deploy:read",
            "deploy:run",
            "deploy:prod",
        ],
    },
]


def _min_roles(scope):
    meta = SCOPE_META.get(scope) or {}
    return meta.get("min_roles")


def role_allows(scope, role):
    min_roles = _min_roles(scope)
    if min_roles is None:
        return role in ROLE_LABELS
    return role in min_roles


def scopes_for_role(role):
    """当前角色能签发的全部 scope（按注册顺序）。"""
    return [scope for scope in SCOPE_META if role_allows(scope, role)]


def expand_scopes(scopes):
    """按依赖补齐基础 scope，返回去重后的有序列表。"""
    picked = list(dict.fromkeys(scopes or []))
    result = list(picked)
    for scope in picked:
        for dependency in SCOPE_REQUIRES.get(scope, ()):
            if dependency not in result:
                result.append(dependency)
    return result


def scope_payloads(role):
    rows = []
    for scope, meta in SCOPE_META.items():
        rows.append(
            {
                "key": scope,
                "label": meta["label"],
                "description": meta["description"],
                "high_risk": bool(meta["high_risk"]),
                "allowed": role_allows(scope, role),
                "min_role_label": (
                    "、".join(ROLE_LABELS.get(item, item) for item in meta["min_roles"])
                    if meta.get("min_roles")
                    else "成员"
                ),
            }
        )
    return rows


def templates_for_role(role):
    allowed = set(scopes_for_role(role))
    rows = []
    for tpl in TOKEN_TEMPLATES:
        scopes = [scope for scope in tpl["scopes"] if scope in allowed]
        rows.append(
            {
                "key": tpl["key"],
                "label": tpl["label"],
                "description": tpl["description"],
                "scopes": scopes,
                "allowed": len(scopes) == len(tpl["scopes"]),
            }
        )
    return rows
