"""按需取证的两阶段链路：先扫描可疑点，再逐点取证。

对应"为什么 agent 又快又省"：上下文只装疑点相关代码、同一疑点才付出取证成本、
没疑点的文件一分钱不花。scan / investigate / conclude 三个节点都是纯函数，
换 LangGraph 之类只改调度层，不动节点内部。
"""

import re
import time

from apps.agents import mcp as agent_mcp
from apps.ai_review import config, contracts, providers, rules, schema

# 先做"本地 grep"：命中这些词的改动行更可能出问题，才值得送模型
RISK_HINTS = (
    "team",
    "permission",
    "auth",
    "role",
    "token",
    "password",
    "secret",
    "sql",
    "execute",
    "eval",
    "subprocess",
    "os.system",
    "objects.get",
    "objects.filter",
    "request.",
    "upload",
    "os.path",
    "open(",
    "except",
)

KIND_DIMENSION = {
    "authz": "security",
    "secret": "security",
    "sql": "security",
    "exec": "security",
    "xss": "security",
    "path": "security",
    "nil": "reliability",
    "logic": "reliability",
    "perf": "reliability",
}

MAX_CANDIDATES = 6
MAX_SUSPICIONS = 4
MAX_INVESTIGATE = 4
LINES_PER_FILE = 30
LINE_WIDTH = 160

SCAN_SYSTEM = """你是资深代码评审员，负责在有限预算内找出最值得人工确认的风险点。
规则：
- 只针对本次新增/修改的行做判断，不要评审未改动的代码；
- 优先看：越权与缺失的归属校验、空值/异常未处理、密钥硬编码、SQL 拼接、命令执行、边界条件、需求明显未实现；
- 不确定就标 unknown，绝不编造行号；
- 只输出 JSON，不要解释。"""

SCAN_TEMPLATE = """【需求单】{title}
描述：{description}
验收标准：
{acceptance}

【候选改动（文件 + 新增行，行号: 内容）】
{digest}

【任务】找出最多 {max_suspicions} 个最值得人工确认的可疑点，并顺带给出需求符合度与安全六项。
注意：
- 只输出 suspicions，不要输出 issues；
- 如果上面的片段只是文件头/import/常量声明，看不出逻辑，就返回空数组并把状态标 unknown，不要猜；
- 每条疑点必须能指到上面出现过的行号。
输出 JSON：
{{
  "summary": "一句话结论",
  "suspicions": [
    {{"file_path": "...", "line_no": 12, "kind": "authz|nil|secret|sql|exec|logic",
      "why": "为什么可疑（一句话）", "confidence": "high|mid|low"}}
  ],
  "requirement_coverage": [{{"requirement": "验收标准原文", "status": "satisfied|violated|unknown"}}],
  "security_check": [{{"category": "authz|xss|secret|sql|path|exec", "status": "pass|finding|unknown", "note": ""}}]
}}
没有可疑点就给空数组，不要为了凑数编问题。"""

INVESTIGATE_SYSTEM = """你是代码评审的核实者。只做一件事：用工具确认或否证给定的疑点。
- 只针对疑点涉及的代码，不要扩大范围；
- 解释得通就 confirmed=false，不要为了报问题硬判；
- 只输出 JSON。"""

INVESTIGATE_TEMPLATE = """你在核实一个代码评审疑点，可用工具读取仓库（最多 {max_steps} 步）。
【改动行】{path}:{line_no}
【代码】
{snippet}
【疑点】{kind} — {why}

判断它是否真的会出问题。只有确认存在才报；解释得通就给 confirmed=false。
输出 JSON：
{{"confirmed": true/false,
  "issue": {{"file_path": "{path}", "line_no": {line_no}, "severity": "p0|p1|p2",
             "title": "一句话", "evidence": "证据", "suggestion": "改法",
             "confidence": "high|mid|low", "violates": "对应验收标准或规则，可为空"}},
  "note": "核实结论一句话"}}
issue 在 confirmed=false 时给 null。"""


def _added_lines(patch):
    """从 unified diff 里取新增行及其在新文件中的行号。"""
    rows = []
    new_no = 0
    for line in (patch or "").splitlines():
        if line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            if match:
                new_no = int(match.group(1))
            continue
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            rows.append((new_no, line[1:]))
            new_no += 1
        elif line.startswith("-"):
            continue
        else:
            new_no += 1
    return rows


def _risk_score(lines):
    score = 0
    for _, text in lines:
        low = text.lower()
        if any(hint in low for hint in RISK_HINTS):
            score += 3
    return score


def _line_weight(text):
    low = text.lower().strip()
    if not low:
        return -3
    if low.startswith(("import ", "from ", "#")) or low.startswith(('"', "'")):
        return -2
    weight = 0
    if low.startswith(("def ", "class ", "async def ")):
        weight += 4
    if any(hint in low for hint in RISK_HINTS):
        weight += 3
    if any(key in low for key in ("return", "raise", "except", "if ", "for ")):
        weight += 1
    if len(low) > 40:
        weight += 1
    return weight


def _pick_lines(lines, limit=LINES_PER_FILE):
    """新文件的头 30 行往往全是 import，必须按"信息量"抽，不能只取开头。"""
    if len(lines) <= limit:
        return lines
    picked = {}
    for row in lines[:4] + lines[-4:]:
        picked[row[0]] = row
    ranked = sorted(lines, key=lambda row: _line_weight(row[1]), reverse=True)
    for row in ranked:
        if len(picked) >= limit:
            break
        picked[row[0]] = row
    return [picked[no] for no in sorted(picked)]


def pick_candidates(ctx, is_low_value, limit=MAX_CANDIDATES):
    """本地预筛：命中风险词的改动行越多，越值得送进扫描。"""
    ranked = []
    for row in ctx["files"]:
        if is_low_value(row["path"]):
            continue
        lines = _added_lines(ctx["patches"].get(row["path"]))
        if not lines:
            continue
        ranked.append(
            {
                "path": row["path"],
                "lines": _pick_lines(lines),
                "total_lines": len(lines),
                "score": _risk_score(lines) + min(row["additions"], 60) // 10,
            }
        )
    ranked.sort(key=lambda item: item["score"], reverse=True)
    return ranked[:limit]


def render_digest(candidates):
    blocks = []
    for item in candidates:
        head = f"### {item['path']}（新增 {item['total_lines']} 行"
        if item["total_lines"] > len(item["lines"]):
            head += f"，只列前 {len(item['lines'])} 行"
        head += "）"
        body = "\n".join(
            f"+{no}: {text.strip()[:LINE_WIDTH]}" for no, text in item["lines"]
        )
        blocks.append(head + "\n" + body)
    return "\n\n".join(blocks) or "（没有可送审的改动行）"


def _acceptance_text(ctx):
    items = ctx.get("acceptance") or []
    if not items:
        return "（需求单还没有验收标准）"
    return "\n".join(
        f"- {item.get('text')}" if isinstance(item, dict) else f"- {item}"
        for item in items
    )


def _chat_json(ctx, provider, messages, tools=None, session=None, max_steps=1,
               deadline=None, budget=None):
    """跑一个小循环直到拿到合法 JSON；返回 (payload, tokens, steps, trace)。"""
    tokens = 0
    steps = 0
    trace = []
    if tools and session is None:
        session = agent_mcp.ToolSession(
            ctx,
            spec={
                "tools": {
                    "mode": "auto",
                    "allow": [
                        item["function"]["name"] for item in tools
                    ],
                    "max_calls": 8,
                }
            },
        )
    while steps < max_steps:
        if deadline is not None and time.monotonic() > deadline:
            raise providers.ProviderError("超出时限")
        if budget and tokens >= budget:
            raise providers.ProviderError("超出 token 预算")
        reply = provider.chat(messages, tools=tools)
        steps += 1
        tokens += int(reply.get("tokens") or 0)
        calls = reply.get("tool_calls") or []
        if calls and session is not None:
            from apps.ai_review.orchestrator import _assistant_message

            # 必须复用统一格式化：tool_calls 要带 type=function，否则接口 422
            messages.append(_assistant_message(reply))
            for call in calls:
                output = session.call(call["name"], call["arguments"])
                trace.append({"step": steps, "tool": call["name"]})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": output,
                    }
                )
            continue
        payload = schema.parse_payload(reply.get("content"))
        if payload is not None:
            return payload, tokens, steps, trace
        messages.append({"role": "assistant", "content": reply.get("content") or ""})
        messages.append(
            {"role": "user", "content": "只输出 JSON，不要任何解释或代码块标记。"}
        )
    # 工具循环用完还没给出结论：退化为一次无工具调用，避免整点报废
    if tools:
        reply = provider.chat(messages, tools=None)
        tokens += int(reply.get("tokens") or 0)
        steps += 1
        payload = schema.parse_payload(reply.get("content"))
        if payload is not None:
            return payload, tokens, steps, trace
    raise providers.ProviderError("该疑点未给出结构化结论")


def _fallback_verdict(ctx, provider, item, snippet, deadline, budget):
    """工具循环失败后的兜底：极简消息、无工具、只要一个 JSON。"""
    messages = [
        {"role": "system", "content": INVESTIGATE_SYSTEM},
        {
            "role": "user",
            "content": (
                "只根据下面这段代码判断疑点是否成立，不要调用工具。\n"
                f"【代码】\n{snippet}\n\n"
                f"【疑点】{item.get('why') or item.get('title') or ''}\n"
                '输出 JSON：{"confirmed": true/false, "issue": null 或 '
                '{"file_path","line_no","severity","title","evidence","suggestion",'
                '"confidence","violates"}, "note": "一句话"}'
            ),
        },
    ]
    return _chat_json(
        ctx, provider, messages, tools=None, max_steps=1,
        deadline=deadline, budget=budget,
    )


def _snippet(ctx, path, line_no, width=12):
    rows = _added_lines(ctx["patches"].get(path) or "")
    picked = [row for row in rows if abs(row[0] - line_no) <= width]
    if not picked:
        return "（该行不在新增行内，请结合 diff 判断）"
    return "\n".join(f"{no}: {text.strip()[:LINE_WIDTH]}" for no, text in picked)


def _rule_questions(rule_findings):
    """规则里"像但不确凿"的命中，转成给人确认的问题，不进意见区。"""
    return [
        {
            "file_path": item["file_path"],
            "line_no": item["line_no"],
            "dimension": item.get("dimension", "security"),
            "question": item["title"],
            "why_not_ai": "规则命中但需要确认调用链/中间件是否有兜底",
            "hint": f"查看 {item['file_path']}:{item['line_no']} 及其调用方",
        }
        for item in rule_findings
    ]


def _merge_issues(rule_issues, model_issues):
    """规则命中优先：同文件同行以确定性结论为准，避免模型重复报。"""
    taken = {
        (item.get("file_path"), int(item.get("line_no") or 0))
        for item in rule_issues
    }
    merged = list(rule_issues)
    for item in model_issues:
        key = (item.get("file_path"), int(item.get("line_no") or 0))
        if key in taken:
            continue
        taken.add(key)
        merged.append(item)
    return merged


def run(
    ctx,
    provider,
    system_prompt,
    deadline,
    report,
    is_low_value,
    token_budget=None,
    spec=None,
    session=None,
    remote=None,
):
    """三层评审：规则全扫（0 token）→ 疑点扫描 → 逐点取证。

    session 由编排器创建：工具授权来自智能体 Spec，取证循环通过 MCP 调用。
    """
    rule_findings, rule_stats = rules.scan(ctx, is_low_value)
    certain_rules = [
        item for item in rule_findings if item.get("confidence") == "certain"
    ]
    suspected_rules = [
        item for item in rule_findings if item.get("confidence") != "certain"
    ]
    rule_stats["certain"] = len(certain_rules)
    rule_stats["suspected"] = len(suspected_rules)
    contract_findings, contract_stats = contracts.scan(ctx)
    certain_rules.extend(contract_findings)
    report(
        14,
        f"规则全扫 {rule_stats['files']} 个文件（确定 {len(certain_rules)} 处），"
        f"契约检查 {contract_stats['files']} 个文件（命中 {contract_stats['findings']} 处）",
    )
    candidates = pick_candidates(ctx, is_low_value)
    report(16, f"扫描 {len(candidates)} 个最可疑的文件")
    if not candidates:
        return (
            {
                "summary": "本次改动没有可送模型的新增行",
                "issues": certain_rules,
                "open_questions": _rule_questions(suspected_rules),
                "requirement_coverage": [],
                "security_check": [],
                "not_covered": ["没有命中风险特征的改动行"],
            },
            [],
            0,
            0,
            {
                "files": 0,
                "suspicions": 0,
                "confirmed": 0,
                "rules": rule_stats,
                "contract": contract_stats,
            "sampled_files": len(candidates),
            "sampled_lines": sum(len(item["lines"]) for item in candidates),
            },
        )

    story = ctx.get("story") or {}
    messages = [
        {"role": "system", "content": system_prompt + "\n\n" + SCAN_SYSTEM},
        {
            "role": "user",
            "content": SCAN_TEMPLATE.format(
                title=story.get("title") or "未关联需求单",
                description=(story.get("description") or "（无）")[:600],
                acceptance=_acceptance_text(ctx),
                digest=render_digest(candidates),
                max_suspicions=MAX_SUSPICIONS,
            ),
        },
    ]
    payload, tokens, steps, trace = _chat_json(
        ctx, provider, messages, tools=None, max_steps=1,
        deadline=deadline, budget=token_budget,
    )
    # 兼容旧格式：直接给了最终结论就不再取证
    if "issues" in payload and "suspicions" not in payload:
        kept, weak = [], []
        for item in payload.get("issues") or []:
            if str(item.get("confidence") or "").lower() in (
                "low",
                "mid",
                "medium",
            ):
                weak.append(
                    {
                        "file_path": item.get("file_path", ""),
                        "line_no": int(item.get("line_no") or 0),
                        "dimension": item.get("dimension", "reliability"),
                        "question": item.get("title") or "疑似问题",
                        "why_not_ai": "模型只给了低置信度判断，未取证",
                        "hint": item.get("evidence") or "",
                    }
                )
            else:
                kept.append(item)
        payload["issues"] = _merge_issues(certain_rules, kept)
        payload["open_questions"] = (
            payload.get("open_questions") or []
        ) + _rule_questions(suspected_rules) + weak
        return payload, trace, tokens, steps, {
            "files": len(candidates),
            "suspicions": 0,
            "confirmed": len(payload.get("issues") or []),
            "rules": rule_stats,
            "contract": contract_stats,
            "sampled_files": len(candidates),
            "sampled_lines": sum(len(item["lines"]) for item in candidates),
        }

    tool_specs = session.tool_specs() if session is not None else []

    suspicions = (payload.get("suspicions") or [])[:MAX_SUSPICIONS]
    confirmed = []
    open_questions = []
    dismissed = []
    for index, item in enumerate(suspicions[:MAX_INVESTIGATE], start=1):
        report(
            30 + int(55 * (index - 1) / max(1, len(suspicions))),
            f"取证 {index}/{len(suspicions)}：{item.get('file_path')}",
        )
        try:
            verdict, part_tokens, part_steps, part_trace = _chat_json(
                ctx,
                provider,
                [
                    {"role": "system", "content": INVESTIGATE_SYSTEM},
                    {
                        "role": "user",
                        "content": INVESTIGATE_TEMPLATE.format(
                            path=item.get("file_path", ""),
                            line_no=int(item.get("line_no") or 0),
                            snippet=_snippet(
                                ctx,
                                item.get("file_path", ""),
                                int(item.get("line_no") or 0),
                            ),
                            kind=item.get("kind", "logic"),
                            why=item.get("why", ""),
                            max_steps=config.deep_steps(),
                        ),
                    },
                ],
                tools=tool_specs,
                session=session,
                max_steps=config.deep_steps(),
                deadline=deadline,
                budget=token_budget,
            )
        except Exception as exc:  # noqa: BLE001 - 单点失败不影响其它点
            snippet = _snippet(
                ctx, item.get("file_path", ""), int(item.get("line_no") or 0)
            )
            try:
                verdict, part_tokens, part_steps, part_trace = _fallback_verdict(
                    ctx, provider, item, snippet, deadline, token_budget
                )
            except Exception:  # noqa: BLE001 - 兜底也失败才交给人
                open_questions.append(
                    {
                        "file_path": item.get("file_path", ""),
                        "line_no": int(item.get("line_no") or 0),
                        "dimension": item.get("kind", "logic"),
                        "question": item.get("why") or "疑似问题",
                        "why_not_ai": f"取证未完成：{exc}",
                        "hint": f"查看 {item.get('file_path')}:{item.get('line_no')} 及其调用方",
                    }
                )
                continue
        tokens += part_tokens
        steps += part_steps
        trace.extend(part_trace)
        if verdict.get("confirmed") and verdict.get("issue"):
            issue = dict(verdict["issue"])
            issue["confidence"] = "verified"
            issue["dimension"] = KIND_DIMENSION.get(
                item.get("kind"), "reliability"
            )
            confirmed.append(issue)
        else:
            dismissed.append(
                {
                    "file_path": item.get("file_path", ""),
                    "line_no": int(item.get("line_no") or 0),
                    "dimension": item.get("kind", "logic"),
                    "question": item.get("why") or "疑似问题",
                    "conclusion": verdict.get("note") or "核实后不成立",
                }
            )

    verified_rules = []
    for rule in suspected_rules[:2]:
        report(88, f"核实规则命中：{rule['file_path']}:{rule['line_no']}")
        try:
            verdict, part_tokens, part_steps, part_trace = _chat_json(
                ctx,
                provider,
                [
                    {"role": "system", "content": INVESTIGATE_SYSTEM},
                    {
                        "role": "user",
                        "content": (
                            "你在核实一条静态规则的命中，可用工具读仓库（最多 "
                            f"{config.deep_steps()} 步）。\n"
                            f"【位置】{rule['file_path']}:{rule['line_no']}\n"
                            f"【规则】{rule['title']}：{rule['evidence']}\n"
                            "确认调用链、中间件或上层是否已做归属校验。\n"
                            '输出 JSON：{"confirmed": true/false, '
                            '"issue": {"file_path","line_no","severity","title",'
                            '"evidence","suggestion","confidence","violates"} 或 null, '
                            '"note": "结论一句话"}'
                        ),
                    },
                ],
                tools=tool_specs,
                session=session,
                max_steps=config.deep_steps(),
                deadline=deadline,
                budget=token_budget,
            )
        except Exception as exc:  # noqa: BLE001 - 取证失败走兜底
            snippet = _snippet(ctx, rule["file_path"], rule["line_no"])
            try:
                verdict, part_tokens, part_steps, part_trace = _fallback_verdict(
                    ctx,
                    provider,
                    {"why": rule["title"]},
                    snippet,
                    deadline,
                    token_budget,
                )
            except Exception:  # noqa: BLE001 - 兜底也失败才交给人
                open_questions.append(
                    {
                        "file_path": rule["file_path"],
                        "line_no": rule["line_no"],
                        "dimension": rule.get("dimension", "security"),
                        "question": rule["title"],
                        "why_not_ai": f"取证未完成：{exc}",
                        "hint": rule["suggestion"],
                    }
                )
                continue
        tokens += part_tokens
        steps += part_steps
        trace.extend(part_trace)
        if verdict.get("confirmed") and verdict.get("issue"):
            issue = dict(verdict["issue"])
            issue["confidence"] = "verified"
            issue["dimension"] = rule.get("dimension", "security")
            verified_rules.append(issue)
        else:
            dismissed.append(
                {
                    "file_path": rule["file_path"],
                    "line_no": rule["line_no"],
                    "dimension": rule.get("dimension", "security"),
                    "question": rule["title"],
                    "conclusion": verdict.get("note") or "取证后不成立",
                }
            )

    for rule in suspected_rules[2:]:
        open_questions.append(
            {
                "file_path": rule["file_path"],
                "line_no": rule["line_no"],
                "dimension": rule.get("dimension", "security"),
                "question": rule["title"],
                "why_not_ai": "超出本轮取证预算，未核实",
                "hint": rule["suggestion"],
            }
        )

    for item in suspicions[MAX_INVESTIGATE:]:
        open_questions.append(
            {
                "file_path": item.get("file_path", ""),
                "line_no": int(item.get("line_no") or 0),
                "dimension": item.get("kind", "logic"),
                "question": item.get("why") or "疑似问题",
                "why_not_ai": "超出本轮取证预算，未核实",
                "hint": f"查看 {item.get('file_path')}:{item.get('line_no')} 及其调用方",
            }
        )

    return (
        {
            "summary": payload.get("summary") or "",
            "issues": _merge_issues(certain_rules, confirmed + verified_rules),
            "requirement_coverage": payload.get("requirement_coverage") or [],
            "security_check": payload.get("security_check") or [],
            "open_questions": open_questions,
            "dismissed": dismissed,
            "not_covered": [
                f"{row['file_path']}:{row['line_no']} {row['why_not_ai']}"
                for row in open_questions
            ],
        },
        trace,
        tokens,
        steps,
        {
            "files": len(candidates),
            "suspicions": len(suspicions),
            "confirmed": len(confirmed),
            "rules": rule_stats,
            "contract": contract_stats,
            "sampled_files": len(candidates),
            "sampled_lines": sum(len(item["lines"]) for item in candidates),
        },
    )
