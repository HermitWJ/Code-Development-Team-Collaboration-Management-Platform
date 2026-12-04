"""智能体效果度量：把运行时账本聚合成平台页面的可读指标。

口径固定，避免「同一个数字两种算法」：
- 成功率 = done / 全部 invocation（不含运行中）；
- P95 = 已完成调用耗时的 95 分位（样本 < 20 时取最大值，避免误导）；
- 采纳率 = 已解决或已修复的 AI 意见 / 该智能体产生的 AI 意见总数；
- 成本 = token 总量 × Spec 里的单价（未配单价则为 0）。
"""

from datetime import timedelta

from django.db.models import Avg, Count, Q, Sum
from django.utils import timezone

from apps.agents import spec as spec_mod
from apps.agents.models import AgentInvocation, ToolCallLog
from apps.code.models import ReviewComment

VERDICT_LABELS = {
    "issues_found": "发现问题",
    "clean": "未发现问题",
    "insufficient_info": "无法判断",
}


def _percentile(values, ratio):
    if not values:
        return 0
    ordered = sorted(values)
    if len(ordered) < 20:
        return ordered[-1]
    index = min(len(ordered) - 1, int(len(ordered) * ratio))
    return ordered[index]


def empty_metrics(days=30):
    return {
        "days": days,
        "totals": {
            "runs": 0,
            "done": 0,
            "failed": 0,
            "success_rate": 0,
            "tokens": 0,
            "avg_tokens": 0,
            "avg_duration_ms": 0,
            "p95_duration_ms": 0,
            "tool_calls": 0,
            "cost_estimate": 0,
            "avg_steps": 0,
        },
        "verdicts": [],
        "daily": [],
        "tools": [],
        "human": {
            "comments": 0,
            "accepted": 0,
            "acceptance_rate": 0,
            "resolved": 0,
            "fixed": 0,
            "stale": 0,
        },
        "recent": [],
        "version": None,
        "spec_digest": {},
    }


def agent_metrics(agent, days=30):
    days = max(1, min(365, int(days or 30)))
    since = timezone.now() - timedelta(days=days)
    if agent is None:
        return empty_metrics(days)

    qs = AgentInvocation.objects.filter(agent=agent, created_at__gte=since)
    totals_raw = qs.aggregate(
        runs=Count("id"),
        tokens=Sum("tokens_total"),
        cost=Sum("cost_estimate"),
        tools=Sum("tool_calls"),
        avg_duration=Avg("duration_ms"),
        avg_steps=Avg("steps"),
        done=Count("id", filter=Q(status=AgentInvocation.STATUS_DONE)),
        failed=Count("id", filter=Q(status=AgentInvocation.STATUS_FAILED)),
    )
    runs = totals_raw["runs"] or 0
    done = totals_raw["done"] or 0
    failed = totals_raw["failed"] or 0
    durations = [
        int(row)
        for row in qs.exclude(duration_ms=0).values_list(
            "duration_ms", flat=True
        )
    ]
    tokens = int(totals_raw["tokens"] or 0)

    # 每日趋势：先补零再填数，页面不用处理缺口
    daily_map = {}
    for row in qs.values_list("created_at", "status", "tokens_total"):
        day = timezone.localtime(row[0]).date().isoformat()
        item = daily_map.setdefault(
            day, {"date": day, "runs": 0, "failed": 0, "tokens": 0}
        )
        item["runs"] += 1
        item["tokens"] += int(row[2] or 0)
        if row[1] == AgentInvocation.STATUS_FAILED:
            item["failed"] += 1
    daily = []
    today = timezone.localdate()
    for offset in range(days - 1, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        daily.append(
            daily_map.get(day, {"date": day, "runs": 0, "failed": 0, "tokens": 0})
        )

    verdict_rows = qs.values("verdict").annotate(count=Count("id"))
    verdicts = [
        {
            "value": row["verdict"] or "unknown",
            "label": VERDICT_LABELS.get(row["verdict"], "未标注"),
            "count": row["count"],
        }
        for row in verdict_rows
        if row["verdict"]
    ]

    tool_rows = (
        ToolCallLog.objects.filter(
            invocation__agent=agent, created_at__gte=since
        )
        .values("tool")
        .annotate(
            calls=Count("id"),
            errors=Count("id", filter=Q(ok=False)),
            denied=Count("id", filter=Q(denied=True)),
            avg_ms=Avg("latency_ms"),
        )
        .order_by("-calls")[:10]
    )
    tools = [
        {
            "tool": row["tool"],
            "calls": row["calls"],
            "errors": row["errors"],
            "denied": row["denied"],
            "avg_ms": int(row["avg_ms"] or 0),
        }
        for row in tool_rows
    ]

    comments = ReviewComment.objects.filter(
        is_ai=True,
        parent__isnull=True,
        ai_run__agent=agent,
        ai_run__created_at__gte=since,
    )
    comment_total = comments.count()
    resolved = comments.filter(resolved=True).count()
    fixed = comments.filter(issue_state=ReviewComment.STATE_FIXED).count()
    stale = comments.filter(issue_state=ReviewComment.STATE_STALE).count()
    accepted = comments.filter(
        Q(resolved=True) | Q(issue_state=ReviewComment.STATE_FIXED)
    ).count()

    recent = [
        {
            "id": row.id,
            "status": row.status,
            "verdict": row.verdict,
            "scene": row.scene,
            "mode": row.mode,
            "tokens": row.tokens_total,
            "steps": row.steps,
            "tool_calls": row.tool_calls,
            "duration_ms": row.duration_ms,
            "version": row.version.version if row.version_id else 0,
            "version_label": row.version.label if row.version_id else "0.0",
            "error": row.error,
            "created_at": row.created_at,
        }
        for row in qs.select_related("version")[:10]
    ]

    spec = spec_mod.build_effective_spec(agent)
    version = agent.active_version
    return {
        "days": days,
        "totals": {
            "runs": runs,
            "done": done,
            "failed": failed,
            "success_rate": round(done / runs * 100, 1) if runs else 0,
            "tokens": tokens,
            "avg_tokens": int(tokens / runs) if runs else 0,
            "avg_duration_ms": int(totals_raw["avg_duration"] or 0),
            "p95_duration_ms": _percentile(durations, 0.95),
            "tool_calls": int(totals_raw["tools"] or 0),
            "cost_estimate": round(float(totals_raw["cost"] or 0), 6),
            "avg_steps": round(float(totals_raw["avg_steps"] or 0), 1),
        },
        "verdicts": verdicts,
        "daily": daily,
        "tools": tools,
        "human": {
            "comments": comment_total,
            "accepted": accepted,
            "acceptance_rate": round(accepted / comment_total * 100, 1)
            if comment_total
            else 0,
            "resolved": resolved,
            "fixed": fixed,
            "stale": stale,
        },
        "recent": recent,
        "version": (
            {
                "id": version.id,
                "version": version.version,
                "major": version.major,
                "minor": version.minor,
                "label": version.label,
                "checksum": version.checksum,
                "created_at": version.created_at,
            }
            if version
            else None
        ),
        "spec_digest": {
            "scene": spec.get("scene"),
            "tools": spec_mod.allowed_tools(spec),
            "max_steps": (spec.get("limits") or {}).get("max_steps"),
            "token_budget": (spec.get("limits") or {}).get("token_budget"),
            "runtime": agent.runtime,
        },
    }
