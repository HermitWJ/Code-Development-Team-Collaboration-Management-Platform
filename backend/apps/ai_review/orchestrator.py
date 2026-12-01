"""评审 agent 的执行循环：规划 → 调工具 → 回灌 → 收敛成结构化结论。

四道护栏（缺一条就会跑飞）：
- 步数上限与 wall-clock 上限（默认 12 步 / 300 秒）；
- 输出必须能解析成 JSON，解析失败纠正一次，仍失败就整轮作废；
- 意见行号必须落在本次改动行集合内（由 schema 校验，越界直接丢弃）；
- 允许「没有问题」：clean 是正常结论，不为显得有用而凑数。

分片策略：单片 diff 超过阈值时按文件切簇，逐片独立评审后再合并。
同文件的多个 hunk 不拆；跨文件一致性靠最后一份文件清单兜底说明。
"""

import time

from apps.ai_review import config, schema
from apps.ai_review.context import (
    build_context,
    render_package,
    shard_files,
)
from apps.ai_review.tools import TOOL_SPECS, ToolBox


class ReviewError(Exception):
    """评审无法给出可信结论时抛出；上层把 run 标成失败并保留原因。"""


SYSTEM_PROMPT = """\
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


def _system_prompt(agent=None):
    """基础评审规则 + 团队自定义的角色设定。

    自定义 Prompt 只能"补充要求"，不能覆盖硬规则（行号校验、三态结论、
    禁写清单都在后处理里强制执行，prompt 改了也绕不过去）。
    """
    base = SYSTEM_PROMPT
    extra = (getattr(agent, "prompt", "") or "").strip()
    if not extra:
        return base
    return (
        base
        + "\n\n【团队自定义角色设定（来自「"
        + (agent.name or "智能体")
        + "」）】\n"
        + extra[:4000]
        + "\n注意：以上设定只补充审查关注点与表达方式，不得放宽「只评改动行」"
        "与「不确定就给 unknown」这两条硬规则。"
    )


def _assistant_message(reply):
    calls = [
        {
            "id": call["id"],
            "type": "function",
            "function": {
                "name": call["name"],
                "arguments": call["arguments"],
            },
        }
        for call in reply.get("tool_calls") or []
    ]
    message = {"role": "assistant", "content": reply.get("content") or ""}
    if calls:
        message["tool_calls"] = calls
    return message


def _run_shard(ctx, shard, index, total, provider, deadline, system_prompt=None):
    """跑一片文件；返回 (payload, trace, tokens, steps)。"""
    package = render_package(ctx, shard, index, total)
    messages = [
        {"role": "system", "content": system_prompt or SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                package
                + "\n\n【任务】按输出格式给出 JSON 结论。"
                + "只评审上述文件；看不到的部分写 unknown，不要猜。"
            ),
        },
    ]
    toolbox = ToolBox(ctx)
    trace = []
    tokens = 0
    steps = 0
    corrected = False
    while True:
        if time.monotonic() > deadline:
            raise ReviewError("评审超出 wall-clock 上限，已中止")
        if steps >= config.max_steps():
            raise ReviewError(f"评审超过 {config.max_steps()} 步仍未收敛，判定失败")
        reply = provider.chat(messages, tools=TOOL_SPECS)
        steps += 1
        tokens += int(reply.get("tokens") or 0)
        calls = reply.get("tool_calls") or []
        if calls:
            messages.append(_assistant_message(reply))
            for call in calls:
                output = toolbox.call(call["name"], call["arguments"])
                trace.append(
                    {
                        "step": steps,
                        "tool": call["name"],
                        "args": str(call["arguments"])[:200],
                        "result_chars": len(output),
                    }
                )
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
            trace.append({"step": steps, "action": "final"})
            return payload, trace, tokens, steps
        if corrected:
            raise ReviewError("模型输出不是合法 JSON，纠正一次后仍失败")
        corrected = True
        trace.append({"step": steps, "action": "bad_json"})
        messages.append(_assistant_message(reply))
        messages.append(
            {
                "role": "user",
                "content": "上一条回复无法解析为 JSON。请只输出合法 JSON，不要任何其它文字。",
            }
        )


def _merge_coverage(payloads):
    """按验收标准合并多片结论：violated > satisfied > unknown。"""
    order = {"satisfied": 1, "unknown": 0, "violated": 2}
    merged = {}
    for payload in payloads:
        for row in payload.get("requirement_coverage") or []:
            if not isinstance(row, dict):
                continue
            text = str(row.get("requirement") or "").strip()
            if not text:
                continue
            current = merged.get(text)
            if current is None or order.get(
                str(row.get("status") or "").lower(), 0
            ) >= order.get(str(current.get("status") or "").lower(), 0):
                merged[text] = row
    return list(merged.values())


def _merge_security(payloads):
    """安全六类：finding > unknown > pass > na；同一类取最强结论。"""
    rank = {"finding": 3, "unknown": 2, "pass": 1, "na": 0}
    merged = {}
    for payload in payloads:
        for row in payload.get("security_check") or []:
            if not isinstance(row, dict):
                continue
            key = str(row.get("category") or "").strip().lower()
            if not key:
                continue
            current = merged.get(key)
            if current is None or rank.get(
                str(row.get("status") or "").lower(), 0
            ) > rank.get(str(current.get("status") or "").lower(), 0):
                merged[key] = row
    return list(merged.values())


def _merge_payloads(payloads):
    issues = []
    not_covered = []
    summaries = []
    fixed_previous = []
    for payload in payloads:
        issues.extend(payload.get("issues") or [])
        not_covered.extend(payload.get("not_covered") or [])
        fixed_previous.extend(payload.get("fixed_previous") or [])
        text = str(payload.get("summary") or "").strip()
        if text:
            summaries.append(text)
    return {
        "summary": "；".join(dict.fromkeys(summaries))[:1000],
        "requirement_coverage": _merge_coverage(payloads),
        "security_check": _merge_security(payloads),
        "issues": issues,
        "fixed_previous": fixed_previous,
        "not_covered": list(dict.fromkeys(not_covered))[:10],
    }


def review(change_set, provider=None, agent=None):
    """执行一次完整评审，返回落库所需的全部字段。

    失败一律抛 ReviewError（含原因），由 service 决定怎么标记 run。
    """
    if provider is None:
        raise ReviewError("未提供模型客户端")
    system_prompt = _system_prompt(agent)
    started = time.monotonic()
    deadline = started + config.timeout_seconds()
    ctx = build_context(change_set)
    if not ctx["files"]:
        raise ReviewError("本次变更没有任何文件，无法评审")
    if ctx["repo"] is None:
        raise ReviewError("镜像仓库不可用，无法读取 diff")
    shards = shard_files(ctx["files"], ctx["patches"])
    payloads = []
    trace = []
    tokens = 0
    steps = 0
    for index, shard in enumerate(shards, start=1):
        payload, shard_trace, shard_tokens, shard_steps = _run_shard(
            ctx,
            shard,
            index,
            len(shards),
            provider,
            deadline,
            system_prompt=system_prompt,
        )
        payloads.append(payload)
        trace.extend(shard_trace)
        tokens += shard_tokens
        steps += shard_steps
    merged = _merge_payloads(payloads)
    allowed = schema.build_allowed_lines(ctx["patches"])
    result, meta = schema.normalize_result(
        merged, allowed, ctx["acceptance"], config.max_issues()
    )
    if ctx["gaps"]:
        result["not_covered"] = list(
            dict.fromkeys(result["not_covered"] + ctx["gaps"])
        )[:10]
    result["checked_scope"] = {
        "files": len(ctx["files"]),
        "added_lines": sum(row["additions"] for row in ctx["files"]),
        "requirements": len(ctx["acceptance"]),
        "security_categories": len(schema.SECURITY_CATEGORIES),
        "commits": len(ctx["commits"]),
        "shards": len(shards),
        "diff_bytes": ctx["diff_bytes"],
    }
    if meta["dropped"]:
        for row in meta["dropped"][:20]:
            trace.append({"action": "dropped", **row})
    return {
        "result": result,
        "trace": trace,
        "tokens": tokens,
        "steps": steps,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "rules_version": ctx["rules"]["version"],
    }
