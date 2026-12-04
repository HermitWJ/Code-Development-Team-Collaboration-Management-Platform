"""智能体规格（Spec）：智能体行为的唯一声明式来源。

设计边界：
- 代码只提供「默认模板」与「归一化/夹紧」逻辑，不写任何团队专属提示词；
- 平台保存的 spec 可以是任意子集，缺失项按场景默认补齐；
- 发布时以 checksum 判定是否需要新版本，运行侧只认已发布版本。

兼容策略：没有 spec 的旧智能体按 provider/model/prompt 实时派生，
行为与旧版完全一致；一旦发布，派生结果被固化成 v1。
"""

import copy
import hashlib
import json

from apps.agents import catalog

SCHEMA_VERSION = 1
SCENE_CODE_REVIEW = "code_review"
SCENE_PR_ASSISTANT = "pr_assistant"
SCENE_GENERAL = "general"

CONTRACT_REVIEW_V1 = "review_v1"
OUTPUT_CONTRACTS = [
    {"value": CONTRACT_REVIEW_V1, "label": "评审结论 v1（需求/安全/意见）"},
]

TOOL_MODES = [
    {"value": "auto", "label": "按授权自动选择"},
    {"value": "none", "label": "不授权工具（单次调用）"},
]

RUNTIMES = [
    {"value": "embedded", "label": "内嵌运行（本系统通用循环）"},
    {"value": "remote", "label": "外部智能体平台（MCP 调用）"},
]

# 评审基础规则：属于平台默认模板，不是某段业务代码的私有逻辑。
# 团队 Prompt 只能补充关注点与表达方式，改不掉这里的硬约束。
BASE_REVIEW_INSTRUCTIONS = """\
你是一名严谨的代码评审员，只评审本次变更新增或修改的行。

你的产出是一份可被逐条核对的结构化结论，不是一篇散文。遵守以下规则：

1. 只对本次改动行提意见；问题必须给出 file_path 与 line_no，且行号必须是新代码侧的行号。
2. 三类维度都要覆盖：
   - 需求符合度：把验收标准逐条对照 diff，给 satisfied / violated / unknown；
   - 安全：六类（authz 越权、xss 富文本、secret 密钥入库、sql 拼接、path 路径穿越、exec 命令执行）逐项给 pass / finding / na；
   - 缺陷与冗余：空值、边界、异常、事务、调用方未同步，以及本次新增实现与仓内既有实现重复。
3. 不确定就不要提。无法判断时明确写 unknown，并说明缺什么信息。宁可少提，不可乱提。
4. 如果确实没有问题，就输出空 issues 并给 clean 结论；不要为了显得有用补充泛泛建议。
5. 不评价未改动的存量代码；不写"建议整体重构"这类无法验收的意见；不输出可直接应用的补丁。
6. 安全结论只能写"可能存在……"并给出定位，不能下"系统存在漏洞"这类审计结论。
7. 严格输出 JSON，不要输出任何解释性文字或 Markdown 代码块。

输出格式：
{
  "summary": "一两句话概括本次变更与结论",
  "requirement_coverage": [
    {"requirement": "验收标准原文", "status": "satisfied|violated|unknown",
     "evidence": "file:line 或空", "confidence": "high|medium|low",
     "missing_info": "unknown 时说明缺什么"}
  ],
  "security_check": [
    {"category": "authz|xss|secret|sql|path|exec",
     "status": "pass|finding|na|unknown", "evidence": "file:line",
     "note": "判定依据；na 必须写理由"}
  ],
  "issues": [
    {"file_path": "...", "line_no": 128, "severity": "p0|p1|p2",
     "category": "correctness|security|redundancy|requirement",
     "title": "一句话问题", "evidence": "为什么这么判断",
     "impact": "会造成什么后果", "suggestion": "怎么改",
     "confidence": "high|medium|low", "needs_human": false,
     "violates": "对应哪条验收标准（可空）", "carried_from": null}
  ],
  "fixed_previous": [上轮意见中本次改动确实已修复的 id],
  "not_covered": ["本次没评什么"]
}

严重级别：p0 会直接出事（越权、数据损坏）；p1 功能缺陷；p2 可维护性问题。
"""

HARD_GUARDRAIL_NOTE = (
    "\n注意：以上设定只补充审查关注点与表达方式，不得放宽「只评改动行」"
    "与「不确定就给 unknown」这两条硬规则。"
)

MANDATORY_DENY_PATHS = (
    ".env",
    ".local.",
    "/.git/",
    ".venv/",
    "node_modules/",
    "id_rsa",
    ".pem",
    ".key",
)


def default_spec(scene=SCENE_CODE_REVIEW):
    """场景默认规格：平台没配的项都从这里兜底。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "scene": scene,
        "instructions": (
            BASE_REVIEW_INSTRUCTIONS if scene == SCENE_CODE_REVIEW else ""
        ),
        "model": {
            "provider": "",
            "base_url": "",
            "model": "",
            "temperature": 0.2,
        },
        "tools": {
            "mode": "auto",
            "allow": list(catalog.TOOL_NAMES),
            "max_calls": 8,
        },
        "output": {"contract": CONTRACT_REVIEW_V1, "strict_json": True},
        "limits": {
            "max_steps": 12,
            "timeout_seconds": 600,
            "token_budget": 60000,
        },
        "guardrails": {
            "read_only": True,
            "deny_paths": list(MANDATORY_DENY_PATHS),
            "require_evidence": True,
        },
        "pricing": {"input_per_1k": 0, "output_per_1k": 0},
    }


def _as_int(value, low, high, fallback):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, number))


def _as_float(value, low, high, fallback):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, number))


TEAM_PROMPT_MARKER = "\n\n【团队自定义角色设定】"
MAX_INSTRUCTIONS = 8000


def _is_full_instructions(text):
    """旧数据里的 prompt 是「补充要求」，新数据里是完整系统提示词。"""
    return "你是一名严谨的代码评审员" in text or "输出格式：" in text


def _compose_instructions(raw_instructions, legacy_prompt):
    """确定最终系统提示词：

    1. 平台显式保存的 instructions 拥有最高优先级，按原文使用；
    2. 旧数据只有 prompt 时：如果它本身是完整提示词就直接用，否则按
       「基础模板 + 团队补充」拼一次，保证迁移后行为不变。
    """
    explicit = (raw_instructions or "").strip()
    if explicit:
        return explicit[:MAX_INSTRUCTIONS]
    legacy = (legacy_prompt or "").strip()
    if not legacy:
        return BASE_REVIEW_INSTRUCTIONS
    if _is_full_instructions(legacy):
        return legacy[:MAX_INSTRUCTIONS]
    return (
        BASE_REVIEW_INSTRUCTIONS
        + TEAM_PROMPT_MARKER
        + "\n"
        + legacy[:4000]
        + HARD_GUARDRAIL_NOTE
    )[:MAX_INSTRUCTIONS]


def normalize_spec(raw, scene=SCENE_CODE_REVIEW, legacy_prompt=""):
    """把任意输入压成一份完整、有界、可执行的规格。"""
    data = copy.deepcopy(default_spec(scene))
    source = raw if isinstance(raw, dict) else {}

    data["scene"] = str(source.get("scene") or scene)[:32]
    team_prompt = source.get("team_prompt")
    if team_prompt is None:
        team_prompt = legacy_prompt
    team_prompt = str(team_prompt or "").strip()[:4000]
    data["team_prompt"] = team_prompt
    data["instructions"] = _compose_instructions(
        source.get("instructions"),
        team_prompt,
    )

    model = source.get("model") if isinstance(source.get("model"), dict) else {}
    data["model"].update(
        {
            "provider": str(model.get("provider") or "")[:24],
            "base_url": str(model.get("base_url") or "")[:255].rstrip("/"),
            "model": str(model.get("model") or "")[:64],
            "temperature": _as_float(model.get("temperature"), 0.0, 1.0, 0.2),
        }
    )

    tools = source.get("tools") if isinstance(source.get("tools"), dict) else {}
    mode = str(tools.get("mode") or "auto")
    if mode not in ("auto", "none"):
        mode = "auto"
    if mode == "none":
        allow = []
    else:
        requested = tools.get("allow")
        if not isinstance(requested, list):
            requested = list(catalog.TOOL_NAMES)
        allow = []
        for name in requested:
            text = str(name or "").strip()
            if text in catalog.TOOL_BY_NAME and text not in allow:
                allow.append(text)
    data["tools"] = {
        "mode": mode,
        "allow": allow,
        "max_calls": _as_int(tools.get("max_calls"), 0, 30, 8),
    }

    output = source.get("output") if isinstance(source.get("output"), dict) else {}
    contract = str(output.get("contract") or CONTRACT_REVIEW_V1)
    if contract not in [item["value"] for item in OUTPUT_CONTRACTS]:
        contract = CONTRACT_REVIEW_V1
    data["output"] = {
        "contract": contract,
        "strict_json": bool(output.get("strict_json", True)),
    }

    limits = source.get("limits") if isinstance(source.get("limits"), dict) else {}
    data["limits"] = {
        "max_steps": _as_int(limits.get("max_steps"), 1, 30, 12),
        "timeout_seconds": _as_int(
            limits.get("timeout_seconds"), 10, 1800, 600
        ),
        "token_budget": _as_int(
            limits.get("token_budget"), 2000, 500000, 60000
        ),
    }

    guard = (
        source.get("guardrails")
        if isinstance(source.get("guardrails"), dict)
        else {}
    )
    deny = []
    for item in guard.get("deny_paths") or []:
        text = str(item or "").strip()
        if text and text not in deny:
            deny.append(text)
    for item in MANDATORY_DENY_PATHS:
        if item not in deny:
            deny.append(item)
    data["guardrails"] = {
        "read_only": True,
        "deny_paths": deny[:40],
        "require_evidence": bool(guard.get("require_evidence", True)),
    }

    pricing = (
        source.get("pricing") if isinstance(source.get("pricing"), dict) else {}
    )
    data["pricing"] = {
        "input_per_1k": _as_float(pricing.get("input_per_1k"), 0, 1000, 0.0),
        "output_per_1k": _as_float(pricing.get("output_per_1k"), 0, 1000, 0.0),
    }
    return data


def spec_checksum(spec):
    payload = json.dumps(spec, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_from_agent(agent):
    """旧智能体（没有 spec）的派生：只读现有列，行为与旧版一致。"""
    scene = getattr(agent, "kind", SCENE_CODE_REVIEW) or SCENE_CODE_REVIEW
    raw = copy.deepcopy(default_spec(scene))
    raw["model"] = {
        "provider": getattr(agent, "provider", "") or "",
        "base_url": getattr(agent, "base_url", "") or "",
        "model": getattr(agent, "model", "") or "",
        "temperature": (getattr(agent, "params", None) or {}).get(
            "temperature", 0.2
        ),
    }
    raw["instructions"] = ""
    return normalize_spec(
        raw,
        scene=scene,
        legacy_prompt=getattr(agent, "prompt", "") or "",
    )


def editable_spec(agent):
    """配置页读取：草稿优先，其次当前版本，最后按旧列派生。"""
    if agent is None:
        return default_spec(SCENE_CODE_REVIEW)
    draft = getattr(agent, "spec", None)
    if isinstance(draft, dict) and draft:
        return copy.deepcopy(draft)
    version = getattr(agent, "active_version", None)
    if version is not None and isinstance(version.spec, dict) and version.spec:
        return copy.deepcopy(version.spec)
    return derive_from_agent(agent)


def build_effective_spec(agent):
    """运行侧取规格：已发布版本优先，其次草稿，最后按旧列派生。

    已保存的 spec 都是归一化过的完整结构，直接复用，不再二次组合，
    否则每次读取都会把团队 Prompt 叠加一遍。
    """
    if agent is None:
        return default_spec(SCENE_CODE_REVIEW)
    version = getattr(agent, "active_version", None)
    if version is not None and isinstance(version.spec, dict) and version.spec:
        return copy.deepcopy(version.spec)
    draft = getattr(agent, "spec", None)
    if isinstance(draft, dict) and draft:
        return copy.deepcopy(draft)
    return derive_from_agent(agent)


def allowed_tools(spec):
    """运行时实际可用的工具名；mode=none 或未登记的一律不可用。"""
    tools = (spec or {}).get("tools") or {}
    if tools.get("mode") == "none":
        return []
    allow = tools.get("allow")
    if not isinstance(allow, list):
        return list(catalog.TOOL_NAMES)
    return [name for name in allow if name in catalog.TOOL_BY_NAME]
