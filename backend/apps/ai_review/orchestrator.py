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

from apps.agents import mcp as agent_mcp
from apps.agents import runtime as agent_runtime
from apps.agents import spec as agent_spec
from apps.ai_review import config, dimensions, quick, schema
from apps.ai_review.context import (
    build_context,
    render_package,
    shard_files,
)


class ReviewError(Exception):
    """评审无法给出可信结论时抛出；上层把 run 标成失败并保留原因。"""


# 兼容旧引用：默认工具目录现在由 MCP 能力层统一维护
TOOL_SPECS = agent_mcp.catalog.tool_specs()
# 兼容旧引用：默认指令模板由智能体规格层维护
SYSTEM_PROMPT = agent_spec.BASE_REVIEW_INSTRUCTIONS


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


def _system_prompt(spec=None):
    """系统提示词完全来自智能体规格；规格没写才用场景默认模板。

    兼容旧调用：允许直接传 Agent 实例（测试/外部脚本）。
    """
    if spec is not None and not isinstance(spec, dict):
        spec = agent_spec.build_effective_spec(spec)
    # 模块化配置：团队指令 + 所选能力模块的补充说明一起组成系统提示词
    text = agent_spec.composed_instructions(spec)
    return text or SYSTEM_PROMPT


def _assistant_message(reply):
    # 统一格式在运行时层维护，避免 tool_calls 少 type=function 被接口 422
    return agent_runtime.assistant_message(reply)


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
    spec=None,
    session=None,
    limits=None,
    include_source=False,
    remote=None,
):
    """跑一片文件；返回 (payload, trace, tokens, steps)。

    - 内嵌：交给通用运行时循环，工具通过 MCP ToolSession 调用；
    - 外部：把 manifest/上下文包/会话令牌发给平台，收回结构化结论。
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
    limits = limits or (spec or {}).get("limits") or {}
    if remote:
        change_set = ctx.get("change_set")
        payload = {
            "manifest": remote.get("manifest") or {"spec": spec or {}},
            "input": {
                "change_set_id": getattr(change_set, "id", None),
                "head_sha": getattr(change_set, "head_sha", ""),
                "base_sha": remote.get("base_sha") or "",
                "scene": (spec or {}).get("scene") or "code_review",
                "shard": shard,
                "index": index,
                "total": total,
                "package": package,
            },
            "mcp": {
                "transport": "http-jsonrpc",
                "endpoint": remote.get("mcp_endpoint"),
                "token": remote.get("token"),
                "tools": agent_spec.allowed_tools(spec or {}),
            },
        }
        try:
            data = agent_runtime.invoke_remote(
                remote.get("endpoint"),
                remote.get("platform_token"),
                payload,
                timeout=int(limits.get("timeout_seconds") or 600),
            )
        except agent_runtime.RemoteAgentError as exc:
            raise ReviewError(str(exc))
        result = data.get("payload") if isinstance(data.get("payload"), dict) else data
        if not isinstance(result, dict):
            raise ReviewError("外部平台没有返回结构化评审结论")
        return (
            result,
            data.get("trace") or [{"action": "remote"}],
            int(data.get("tokens") or 0),
            int(data.get("steps") or 0),
        )

    session = session or agent_mcp.ToolSession(ctx, spec=spec or {})
    try:
        outcome = agent_runtime.run_loop(
            provider,
            messages,
            session,
            limits=limits,
            parser=schema.parse_payload,
            deadline=deadline,
        )
    except agent_runtime.AgentLoopError as exc:
        raise ReviewError(str(exc))
    return (
        outcome["payload"],
        outcome["trace"],
        outcome["tokens"],
        outcome["steps"],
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


def _collect_tool_rows(sessions):
    rows = []
    for session in sessions:
        rows.extend(session.calls)
    return rows


def review(
    change_set,
    provider=None,
    agent=None,
    on_progress=None,
    mode="fast",
    target_paths=None,
    base_sha=None,
    spec=None,
    invocation_id=None,
):
    """执行一次评审，返回落库所需的全部字段。

    行为完全由智能体 Spec 决定：
    - instructions 来自 Spec，不再有写死的团队提示词；
    - 工具来自 Spec 的工具授权，经 MCP ToolSession 调用；
    - 步数/超时/token 预算来自 Spec.limits；
    - runtime=remote 时把执行交给外部智能体平台。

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

    if provider is None and (
        agent is None or getattr(agent, "runtime", "") != "remote"
    ):
        raise ReviewError("未提供模型客户端")
    spec = spec or agent_spec.build_effective_spec(agent)
    limits = spec.get("limits") or {}
    system_prompt = _system_prompt(spec)
    started = time.monotonic()
    deadline = started + int(
        limits.get("timeout_seconds") or config.timeout_seconds()
    )
    report(8, "拉取变更与上下文")
    ctx = build_context(change_set, base_sha=base_sha)
    if not ctx["files"]:
        raise ReviewError("本次变更没有任何文件，无法评审")
    if ctx["repo"] is None:
        raise ReviewError("镜像仓库不可用，无法读取 diff")

    tools = agent_spec.allowed_tools(spec)
    tools_meta = spec.get("tools") or {}
    remote = None
    if agent is not None and getattr(agent, "runtime", "") == "remote":
        if not agent.platform_endpoint:
            raise ReviewError("外部平台运行时缺少平台地址")
        remote = {
            "endpoint": agent.platform_endpoint,
            "platform_token": agent.get_platform_token(),
            "mcp_endpoint": agent_runtime.mcp_public_endpoint(),
            "token": agent_mcp.mint_session(
                team_id=change_set.project.team_id,
                agent_id=agent.id,
                change_set_id=change_set.id,
                scene=spec.get("scene") or "code_review",
                invocation_id=invocation_id,
                allow=tools,
                max_calls=int(tools_meta.get("max_calls") or 8),
                base_sha=base_sha or "",
            ),
            "manifest": {
                "manifest_version": 1,
                "agent": {
                    "id": agent.id,
                    "name": agent.name,
                    "scene": agent.kind,
                },
                "spec": spec,
            },
            "base_sha": base_sha or "",
        }

    sessions = []
    files_total = len(ctx["files"])
    selected = list(ctx["files"])
    targets = [path for path in (target_paths or []) if path]

    if mode == "deep" and targets:
        wanted = set(targets)
        selected = [row for row in selected if row["path"] in wanted]
        if not selected:
            raise ReviewError("指定的文件不在本次变更里")
        shards = [[row["path"]] for row in selected]
    elif mode == "fast":
        # 快速档的文件选择交给 quick.run 的风险预筛（本地 grep → 扫描 → 取证）；
        # 外部平台运行时由平台自己编排，直接给一份整体上下文包
        shards = (
            [[row["path"] for row in selected]] if remote is not None else []
        )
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

    ctx["files"] = selected
    total = len(shards)

    if mode == "fast" and remote is None:
        session = None
        if remote is None:
            session = agent_mcp.ToolSession(ctx, spec=spec)
            sessions.append(session)
        merged, trace, tokens, steps, stats = quick.run(
            ctx,
            provider,
            system_prompt,
            deadline,
            report,
            _is_low_value,
            token_budget=int(limits.get("token_budget") or config.token_budget()),
            spec=spec,
            session=session,
            remote=remote,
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
        outcome = _finish(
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
        outcome["tool_rows"] = _collect_tool_rows(sessions)
        return outcome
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
        session = None
        if remote is None:
            session = agent_mcp.ToolSession(ctx, spec=spec)
            sessions.append(session)
        return _run_shard(
            ctx,
            shard,
            index,
            total,
            provider,
            shard_deadline,
            system_prompt=system_prompt,
            spec=spec,
            session=session,
            limits=dict(
                limits,
                max_steps=config.deep_steps()
                if mode == "deep"
                else int(limits.get("max_steps") or config.max_steps()),
            ),
            include_source=(mode == "deep"),
            remote=remote,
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
    outcome = _finish(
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
    outcome["tool_rows"] = _collect_tool_rows(sessions)
    return outcome
