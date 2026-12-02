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

from apps.ai_review import config, dimensions, quick, schema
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


# 快速档不该把预算花在这些文件上：锁文件、构建产物、迁移、静态资源
LOW_VALUE_HINTS = (
    "package-lock",
    "yarn.lock",
    "pnpm-lock",
    "poetry.lock",
    ".min.",
    "/dist/",
    "/build/",
    "/migrations/",
    "/static/",
    ".svg",
    ".png",
    ".jpg",
    ".map",
)


def _is_low_value(path):
    text = str(path or "").lower()
    return any(hint in text for hint in LOW_VALUE_HINTS)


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


def _source_block(ctx, shard, max_lines=180, max_chars=24000):
    repo = ctx.get("repo")
    change_set = ctx.get("change_set")
    head = getattr(change_set, "head_sha", "") or ""
    if repo is None or not head:
        return ""
    blocks = []
    used = 0
    for path in shard:
        try:
            data = git_ops.show_file(repo, head, path, max_lines=max_lines)
        except Exception:  # noqa: BLE001 - 读不到就退回只看 diff
            continue
        text = (data or {}).get("text") or ""
        if not text:
            continue
        numbered = "\n".join(
            f"{start}: {line}"
            for start, line in enumerate(text.splitlines(), start=1)
        )
        if used + len(numbered) > max_chars:
            break
        used += len(numbered)
        blocks.append(f"\n【文件全文 {path}（前 {max_lines} 行）】\n{numbered}")
    return "".join(blocks)


def _run_shard(
    ctx,
    shard,
    index,
    total,
    provider,
    deadline,
    system_prompt=None,
    tools=TOOL_SPECS,
    max_steps=None,
    token_budget=None,
    include_source=False,
):
    """跑一片文件；返回 (payload, trace, tokens, steps)。

    tools=None 表示单次调用、不给工具：快速档用它把成本压到一次请求。
    """
    package = render_package(ctx, shard, index, total)
    if include_source:
        # 深评直接给文件全文（限行数），省掉"先读再评"的工具步数
        package += _source_block(ctx, shard)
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
    step_limit = max_steps or config.max_steps()
    while True:
        if time.monotonic() > deadline:
            raise ReviewError("评审超出 wall-clock 上限，已中止")
        if token_budget and tokens >= token_budget:
            raise ReviewError(f"超出单轮 token 预算（{token_budget}）")
        if steps >= step_limit:
            raise ReviewError(f"评审超过 {step_limit} 步仍未收敛，判定失败")
        # 最后一步强制收口：不再给工具，只要结论，避免"步数用满就整轮失败"
        force_final = bool(tools) and steps >= step_limit - 1
        if force_final:
            messages.append(
                {
                    "role": "user",
                    "content": "已达步数上限，不要再调用工具，立即按约定输出 JSON 结论。",
                }
            )
        reply = provider.chat(messages, tools=None if force_final else tools)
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


def _finish(ctx, merged, trace, tokens, steps, started, files_total, info, failures):
    """两条链路共用：归一化结论、补未覆盖、拼检查范围。"""
    # 深评只评一个文件，但规则仍应全扫一遍（0 token），否则安全/冗余维度会空着
    scan_info = info.get("scan") or {}
    if not (scan_info.get("rules") or {}).get("files"):
        from apps.ai_review import rules as rule_engine

        rule_findings, rule_stats = rule_engine.scan(ctx, _is_low_value)
        certain = [
            item
            for item in rule_findings
            if item.get("confidence") == "certain"
        ]
        if certain:
            merged["issues"] = list(merged.get("issues") or []) + certain
        weak = [
            item
            for item in rule_findings
            if item.get("confidence") != "certain"
        ]
        if weak:
            merged["open_questions"] = list(
                merged.get("open_questions") or []
            ) + [
                {
                    "file_path": item["file_path"],
                    "line_no": item["line_no"],
                    "dimension": item.get("dimension", "security"),
                    "question": item["title"],
                    "why_not_ai": "规则命中但未取证",
                    "hint": item["suggestion"],
                }
                for item in weak
            ]
        scan_info["rules"] = rule_stats
        info["scan"] = scan_info

    allowed = schema.build_allowed_lines(ctx["patches"])
    result, meta = schema.normalize_result(
        merged, allowed, ctx["acceptance"], config.max_issues()
    )
    # 有分片没跑完时，绝不能对外宣称「未发现问题」——只覆盖了一部分文件
    if failures and result["verdict"] == "clean":
        result["verdict"] = "insufficient_info"
    questions = merged.get("open_questions") or []
    result["open_questions"] = questions[:20]
    result["dismissed"] = (merged.get("dismissed") or [])[:20]
    # 只有无法判断时才说"无法判断"：没有确定性问题但有疑问，同样不能算通过
    if result["verdict"] == "clean" and questions:
        result["verdict"] = "insufficient_info"
    if ctx["gaps"]:
        result["not_covered"] = list(
            dict.fromkeys(result["not_covered"] + ctx["gaps"])
        )[:10]
    scan_info = info.get("scan") or {}
    result["dimensions"] = dimensions.build(
        result,
        scan_info.get("rules") or {},
        scan_info.get("contract") or {},
    )
    result["checked_scope"] = {
        "files": len(ctx["files"]),
        "files_total": files_total,
        "added_lines": sum(row["additions"] for row in ctx["files"]),
        "requirements": len(ctx["acceptance"]),
        "security_categories": len(schema.SECURITY_CATEGORIES),
        "commits": len(ctx["commits"]),
        "diff_bytes": ctx["diff_bytes"],
        **info,
    }
    if failures:
        result["checked_scope"]["shard_errors"] = failures[:5]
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


def review(
    change_set,
    provider=None,
    agent=None,
    on_progress=None,
    mode="fast",
    target_paths=None,
    base_sha=None,
):
    """执行一次评审，返回落库所需的全部字段。

    两档：
    - fast（默认）：只挑改动最大的少数文件，**一次调用、不给工具**，
      十秒级出结论，成本压到最低；
    - deep：只看指定文件，允许工具循环（限步数），用于人点「深入评审」。

    失败一律抛 ReviewError（含原因），由 service 决定怎么标记 run。
    on_progress(percent, text) 用于把阶段进度回传给页面，异常一律吞掉。
    """

    def report(percent, text):
        if on_progress is None:
            return
        try:
            on_progress(int(percent), text)
        except Exception:  # noqa: BLE001 - 进度上报不能影响评审
            pass

    if provider is None:
        raise ReviewError("未提供模型客户端")
    system_prompt = _system_prompt(agent)
    started = time.monotonic()
    deadline = started + config.timeout_seconds()
    report(8, "拉取变更与上下文")
    ctx = build_context(change_set, base_sha=base_sha)
    if not ctx["files"]:
        raise ReviewError("本次变更没有任何文件，无法评审")
    if ctx["repo"] is None:
        raise ReviewError("镜像仓库不可用，无法读取 diff")

    files_total = len(ctx["files"])
    selected = list(ctx["files"])
    targets = [path for path in (target_paths or []) if path]

    if mode == "deep" and targets:
        wanted = set(targets)
        selected = [row for row in selected if row["path"] in wanted]
        if not selected:
            raise ReviewError("指定的文件不在本次变更里")
        shards = [[row["path"]] for row in selected]
        shard_tools = TOOL_SPECS
        shard_steps = config.deep_steps()
    elif mode == "fast":
        # 快速档的文件选择交给 quick.run 的风险预筛（本地 grep → 扫描 → 取证）
        shards = []
        shard_tools = None
        shard_steps = 1
    else:
        limit_files = config.max_files()
        if files_total > limit_files:
            ranked = sorted(
                selected,
                key=lambda row: (row["additions"], row["deletions"]),
                reverse=True,
            )[:limit_files]
            kept = {row["path"] for row in ranked}
            dropped = [row["path"] for row in selected if row["path"] not in kept]
            selected = [row for row in selected if row["path"] in kept]
            ctx["gaps"] = list(ctx["gaps"]) + [
                f"本次共 {files_total} 个文件，只逐文件评审改动最大的 {limit_files} 个；"
                f"未逐文件看：{', '.join(dropped[:6])}"
                + (" 等" if len(dropped) > 6 else "")
            ]
        shards = shard_files(selected, ctx["patches"])
        shard_tools = TOOL_SPECS
        shard_steps = config.max_steps()

    ctx["files"] = selected
    total = len(shards)

    if mode == "fast":
        merged, trace, tokens, steps, stats = quick.run(
            ctx,
            provider,
            system_prompt,
            deadline,
            report,
            _is_low_value,
            token_budget=config.token_budget(),
        )
        rule_stats = stats.get("rules") or {}
        ctx["gaps"] = list(ctx["gaps"]) + [
            f"规则全扫 {rule_stats.get('files', 0)} 个文件，命中 "
            f"{rule_stats.get('certain', 0) + rule_stats.get('suspected', 0)} 处"
            f"（契约检查另有 {(stats.get('contract') or {}).get('findings', 0)} 处）；"
            f"模型侧预筛 {stats['files']} 个文件（共 {files_total} 个），"
            f"发现 {stats['suspicions']} 个疑点、确认 {stats['confirmed']} 个。"
            "未命中风险特征的改动未逐行评审，可按需对单文件点「深入评审」"
        ]
        return _finish(
            ctx,
            merged,
            trace,
            tokens,
            steps,
            started,
            files_total,
            {
                "shards": 0,
                "shards_done": 0,
                "shards_failed": 0,
                "scan": stats,
            },
            [],
        )
    workers = min(config.shard_workers(), total)
    report(18, f"上下文就绪：{len(ctx['files'])} 个文件 / {total} 片，{workers} 路并行")

    shard_timeout = config.shard_timeout()
    failures = []

    def run_one(index, shard):
        now = time.monotonic()
        if now >= deadline:
            raise ReviewError("整体时限已用尽")
        # 单片单独限时：一片卡住只丢这一片，不连累其它片
        shard_deadline = min(deadline, now + shard_timeout)
        return _run_shard(
            ctx,
            shard,
            index,
            total,
            provider,
            shard_deadline,
            system_prompt=system_prompt,
            tools=shard_tools,
            max_steps=shard_steps,
            token_budget=config.token_budget(),
            include_source=(mode == "deep"),
        )

    payloads = [None] * total
    if workers <= 1:
        for index, shard in enumerate(shards, start=1):
            try:
                payloads[index - 1] = run_one(index, shard)
            except Exception as exc:  # noqa: BLE001 - 单片失败不影响其它片
                failures.append({"shard": index, "error": str(exc)[:160]})
            report(
                18 + int(72 * index / total),
                f"{index}/{total} 片完成 · {shard[0]}",
            )
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        completed = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(run_one, index, shard): index
                for index, shard in enumerate(shards, start=1)
            }
            for future in as_completed(futures):
                index = futures[future]
                try:
                    payloads[index - 1] = future.result()
                except Exception as exc:  # noqa: BLE001 - 单片失败不影响其它片
                    failures.append({"shard": index, "error": str(exc)[:160]})
                completed += 1
                report(
                    18 + int(72 * completed / total),
                    f"{completed}/{total} 片完成 · {shards[index - 1][0]}",
                )

    done_payloads = [item for item in payloads if item is not None]
    if not done_payloads:
        reason = failures[0]["error"] if failures else "未知原因"
        raise ReviewError(f"{total} 片全部失败：{reason}")
    if failures:
        ctx["gaps"] = list(ctx["gaps"]) + [
            f"{len(failures)}/{total} 片未完成（{failures[0]['error'][:60]}），"
            "结论只覆盖已完成的片"
        ]

    trace = []
    tokens = 0
    steps = 0
    for payload, shard_trace, shard_tokens, shard_steps in done_payloads:
        trace.extend(shard_trace)
        tokens += shard_tokens
        steps += shard_steps
    payloads = [item[0] for item in done_payloads]
    report(94, "归并结论与校验行号")
    merged = _merge_payloads(payloads)
    return _finish(
        ctx,
        merged,
        trace,
        tokens,
        steps,
        started,
        files_total,
        {
            "shards": len(shards),
            "shards_done": len(done_payloads),
            "shards_failed": len(failures),
        },
        failures,
    )
