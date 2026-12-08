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

# 接入场景只是「建议清单」，不是枚举白名单：页面允许输入任意场景名。
# prompt_template 是可选模板，用户点击「套用模板」才写入，不自动灌入。
SCENE_PRESETS = [
    {
        "value": SCENE_CODE_REVIEW,
        "label": "代码评审",
        "summary": "只评改动行的结构化评审，含需求覆盖、安全六类与缺陷冗余。",
        "prompt_template": "",  # 代码评审模板较长，单独由 default_instructions 提供
    },
    {
        "value": SCENE_PR_ASSISTANT,
        "label": "PR 说明生成",
        "summary": "根据变更集与需求单生成可直接粘贴的合并请求说明。",
        "prompt_template": (
            "你是 PR 说明生成助手。基于变更集、需求单与提交记录，"
            "输出可直接粘贴到合并请求的说明。\n"
            "要求：\n"
            "1. 只描述本次变更，不评价未改动内容；\n"
            "2. 结构固定为：变更目的、主要改动、影响范围、验证方式、风险与回滚；\n"
            "3. 信息不足时明确写「未提供」，不要编造；\n"
            "4. 输出 Markdown，不输出多余解释。"
        ),
    },
    {
        "value": "requirement_review",
        "label": "需求评审",
        "summary": "检查需求单的完整性、可测试性与边界，指出缺失的验收标准。",
        "prompt_template": (
            "你是需求评审助手。对照验收标准检查需求单的完整性、可测试性与边界。\n"
            "要求：\n"
            "1. 逐条指出缺失的验收标准、歧义表述与不可验证的描述；\n"
            "2. 每条给出定位（章节或原文）与修改建议；\n"
            "3. 不确定的结论标注「待确认」，不要臆测业务背景；\n"
            "4. 结论按「阻断 / 建议 / 可选」分级。"
        ),
    },
    {
        "value": "test_generation",
        "label": "测试用例生成",
        "summary": "根据需求与变更产出覆盖正常、边界、异常与权限的用例。",
        "prompt_template": (
            "你是测试用例生成助手。根据需求单与变更内容产出可执行的测试用例。\n"
            "要求：\n"
            "1. 覆盖正常路径、边界值、异常输入与权限场景；\n"
            "2. 每条用例包含前置条件、步骤、预期结果；\n"
            "3. 只针对本次变更范围，不扩展到无关模块；\n"
            "4. 输出 Markdown 表格。"
        ),
    },
    {
        "value": "incident_analysis",
        "label": "故障分析",
        "summary": "结合日志、变更与告警定位可能原因，区分已证实与推测。",
        "prompt_template": (
            "你是故障分析助手。根据日志、变更记录与告警信息定位可能原因。\n"
            "要求：\n"
            "1. 区分「已证实」与「推测」，推测必须写明依据；\n"
            "2. 给出最小复现路径与验证方法；\n"
            "3. 不输出未经证实的根因结论；\n"
            "4. 结论按影响面、紧急程度、建议动作组织。"
        ),
    },
    {
        "value": "doc_assistant",
        "label": "文档助手",
        "summary": "根据给定材料撰写或修订技术文档，保持术语一致。",
        "prompt_template": (
            "你是文档助手。根据给定材料撰写或修订技术文档。\n"
            "要求：\n"
            "1. 保持术语与原文一致，不引入未出现的概念；\n"
            "2. 结构清晰，先结论后细节；\n"
            "3. 缺失信息标注「待补充」，不要编造；\n"
            "4. 输出 Markdown。"
        ),
    },
    {
        "value": "data_analysis",
        "label": "数据分析",
        "summary": "按给定口径回答数据问题，说明假设与结论边界。",
        "prompt_template": (
            "你是数据分析助手。根据给定的数据与口径回答问题。\n"
            "要求：\n"
            "1. 先说明口径与假设，再给结论；\n"
            "2. 区分相关性与因果性；\n"
            "3. 数据不足时明确说明，不要外推；\n"
            "4. 关键数字保留来源与计算方式。"
        ),
    },
    {
        "value": SCENE_GENERAL,
        "label": "通用问答",
        "summary": "不限定业务场景的通用助手，按团队 Prompt 自行定义角色。",
        "prompt_template": (
            "你是一名通用问答助手。回答要准确、简洁，先给结论再给依据。\n"
            "信息不足时明确说明缺什么，不要编造事实。"
        ),
    },
]

SCENE_LABELS = {item["value"]: item["label"] for item in SCENE_PRESETS}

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


def scene_label(value):
    """已知场景给中文名，自定义场景原样返回。"""
    text = str(value or "").strip()
    return SCENE_LABELS.get(text, text)


def prompt_template_for(scene):
    """场景的推荐提示词模板；没有登记则返回空串。"""
    text = str(scene or "").strip()
    if text == SCENE_CODE_REVIEW:
        return BASE_REVIEW_INSTRUCTIONS
    for item in SCENE_PRESETS:
        if item["value"] == text:
            return item["prompt_template"]
    return ""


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
    """场景默认规格：平台没配的项都从这里兜底。

    注意 instructions 默认留空：提示词属于「这个智能体自己的配置」，
    不能把代码评审模板灌进其他场景的智能体。代码评审的硬规则由运行时
    在 prompt 为空时兜底注入（见 orchestrator._system_prompt）。
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "scene": scene,
        "instructions": "",
        # 能力模块：Tools + 提示词的功能块，配置时引用而不是逐项勾选
        "modules": [],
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
MAX_MODULES = 8
MODULE_PROMPT_LIMIT = 2000


def normalize_modules(raw):
    """把模块引用压成可入库的结构：只保留登记过的工具名。

    模块来自团队自建的能力模块表；这里再做一次白名单校验，避免模块被
    删除后旧快照仍能调用不存在的工具。
    """
    rows = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:64]
        if not name:
            continue
        tools = []
        for name_item in item.get("tools") or []:
            text = str(name_item or "").strip()
            if text in catalog.TOOL_BY_NAME and text not in tools:
                tools.append(text)
        row = {
            "id": item.get("id"),
            "name": name,
            "kind": str(item.get("kind") or "mcp")[:16],
            "slug": str(item.get("slug") or "")[:32],
            "prompt": str(item.get("prompt") or "").strip()[:MODULE_PROMPT_LIMIT],
            "tools": tools,
            "skill_ref": str(item.get("skill_ref") or "")[:200],
            "max_calls": _as_int(item.get("max_calls"), 0, 30, 8),
        }
        rows.append(row)
        if len(rows) >= MAX_MODULES:
            break
    return rows


def composed_instructions(spec):
    """运行时系统提示词 = 团队自己的指令 + 所选能力模块的补充说明。

    分开放置而不是入库时拼死：模块提示词升级后，重新保存/发布即可生效，
    也不会因为反复归一化把同一段模块说明叠加多次。
    """
    data = spec or {}
    blocks = []
    for module in data.get("modules") or []:
        text = str(module.get("prompt") or "").strip()
        if not text:
            continue
        blocks.append(f"【能力模块 · {module.get('name') or ''}】\n{text}")
    base = (data.get("instructions") or "").strip()
    if not blocks:
        return base
    return (base + "\n\n" + "\n\n".join(blocks)).strip()[: MAX_INSTRUCTIONS + 8000]


def module_tool_names(spec):
    """所选能力模块提供的工具名（去重、保序）。"""
    names = []
    for module in (spec or {}).get("modules") or []:
        for name in module.get("tools") or []:
            text = str(name or "").strip()
            if text in catalog.TOOL_BY_NAME and text not in names:
                names.append(text)
    return names



def _is_full_instructions(text):
    """旧数据里的 prompt 是「补充要求」，新数据里是完整系统提示词。"""
    return "你是一名严谨的代码评审员" in text or "输出格式：" in text


def _compose_instructions(raw_instructions, legacy_prompt, scene=SCENE_CODE_REVIEW):
    """确定最终系统提示词：

    1. 平台显式保存的 instructions 拥有最高优先级，按原文使用；
    2. 旧数据只有 prompt 时：如果它本身是完整提示词就直接用，否则按
       「基础模板 + 团队补充」拼一次，保证迁移后行为不变；
    3. 两者都为空时保持空串——不把评审模板塞给其他场景的智能体。
    """
    explicit = (raw_instructions or "").strip()
    if explicit:
        return explicit[:MAX_INSTRUCTIONS]
    legacy = (legacy_prompt or "").strip()
    if not legacy:
        return ""
    if scene != SCENE_CODE_REVIEW:
        # 非评审场景不叠加评审硬规则，团队写什么就用什么
        return legacy[:MAX_INSTRUCTIONS]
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
    data["modules"] = normalize_modules(source.get("modules"))
    team_prompt = source.get("team_prompt")
    if team_prompt is None:
        team_prompt = legacy_prompt
    team_prompt = str(team_prompt or "").strip()[:4000]
    data["team_prompt"] = team_prompt
    data["instructions"] = _compose_instructions(
        source.get("instructions"),
        team_prompt,
        scene=data["scene"],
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
    """运行时实际可用的工具名；mode=none 或未登记的一律不可用。

    工具来源有两处：智能体自己勾的 tools.allow，以及所选能力模块自带的
    工具；两者取并集，模块让「勾工具」变成「选模块」。
    """
    tools = (spec or {}).get("tools") or {}
    if tools.get("mode") == "none":
        return []
    allow = tools.get("allow")
    if not isinstance(allow, list):
        allow = list(catalog.TOOL_NAMES)
    names = [name for name in allow if name in catalog.TOOL_BY_NAME]
    for name in module_tool_names(spec):
        if name not in names:
            names.append(name)
    return names
