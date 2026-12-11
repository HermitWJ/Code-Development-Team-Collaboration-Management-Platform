"""AI 评审服务：触发、幂等、落库与汇总。

三个触发源（设计 §1.3）：
- auto_first：需求单进「待验收」时自动首评；
- auto_refresh：head 变化后自动复评（可开关，受去抖与幂等约束）；
- manual：评审方手动复评，插队优先于自动队列。

四条边界：
1. 只对「待验收」阶段的变更集生效，避免评到 WIP；
2. 同一 (head, prompt_version, rules_version) 的自动评审只跑一次；
3. 新 head 到达时取消旧 run，保证结论永远对应最新代码；
4. AI 不自己关单：只标记「还存不存在」，resolved 由人决定。
"""

import threading

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.agents import service as agents_service
from apps.ai_review import config, orchestrator, providers, schema
from apps.ai_review.context import build_rules_block
from apps.ai_review.models import AIReviewRun
from apps.code import git_ops
from apps.code.models import ChangeSet, CodeReview, ReviewComment
from apps.common.exceptions import ApiError
from apps.notifications.events import EVENT_AI_REVIEW_DONE
from apps.notifications.services import notify
from apps.stories.models import BranchCommit, Story

TRIGGER_VALUES = {choice[0] for choice in AIReviewRun.TRIGGER_CHOICES}


def _require_active(change_set):
    """只评「待验收」的变更集；其它阶段明确拒绝，而不是静默跳过。

    判定一律用服务端权威数据：页面上的对象可能已经过期（用户开着旧页面点了
    "重新评审"，或者需求单刚被打回），所以先按主键回读一次状态与 head。
    """
    fresh = (
        ChangeSet.objects.select_related("story")
        .filter(id=change_set.id)
        .first()
    )
    if fresh is None:
        raise ApiError(404, "CHANGE_SET_NOT_FOUND", "变更集不存在")
    change_set.status = fresh.status
    change_set.head_sha = fresh.head_sha
    story = fresh.story
    if story is None:
        raise ApiError(
            400, "STORY_REQUIRED", "变更集未关联需求单，AI 评审缺少判断依据"
        )
    if story.status != Story.STATUS_PENDING_ACCEPT:
        raise ApiError(
            400,
            "REVIEW_NOT_ACTIVE",
            "只有「待验收」阶段的需求单可以跑 AI 评审",
            {"story_status": story.status},
        )
    if change_set.status in (
        ChangeSet.STATUS_ABANDONED,
        ChangeSet.STATUS_MERGED,
    ):
        raise ApiError(400, "CHANGE_SET_CLOSED", "该变更集已结束，不再评审")
    if not change_set.head_sha:
        raise ApiError(400, "HEAD_MISSING", "变更集还没有 head，请先同步分支")
    return change_set


def _rules_version(change_set):
    return build_rules_block(change_set.project.team)["version"]


def incremental_base(change_set):
    """本轮 diff 的基线：上次已完成的 head（可增量），否则迁出点。"""
    last = (
        change_set.ai_runs.filter(status=AIReviewRun.STATUS_DONE)
        .exclude(head_sha="")
        .order_by("-id")
        .first()
    )
    if (
        last
        and last.head_sha
        and last.head_sha != change_set.head_sha
        and change_set.fork_point_sha
    ):
        try:
            repo = git_ops.mirror_if_ready(change_set.project)
        except Exception:  # noqa: BLE001 - 拿不到仓库就退回全量
            repo = None
        if repo is not None and git_ops.is_ancestor(
            repo, last.head_sha, change_set.head_sha
        ):
            return last.head_sha
    return change_set.fork_point_sha


def _cancel_active(change_set, reason):
    return change_set.ai_runs.filter(
        status__in=AIReviewRun.ACTIVE_STATUSES
    ).update(
        status=AIReviewRun.STATUS_CANCELLED,
        finished_at=timezone.now(),
        error=reason[:500],
    )


def cancel_for_approval(change_set):
    """人工通过即关单：取消排队/运行中的 AI 轮次，停止继续评审。"""
    return _cancel_active(change_set, "人工评审已通过，停止 AI 评审")


def trigger_review(
    change_set,
    actor=None,
    trigger=AIReviewRun.TRIGGER_MANUAL,
    focus="",
    force=False,
    provider=None,
    agent=None,
    agent_id=None,
    mode=AIReviewRun.MODE_FAST,
    target_paths=None,
):
    """创建一轮评审任务并按配置决定是否同步执行。

    幂等只对自动触发生效：手动复评即使 head 没变也允许重跑，
    因为评审人可能只是想换一个关注点再看一遍。
    """
    if not config.enabled():
        raise ApiError(400, "AI_REVIEW_DISABLED", "AI 评审未启用")
    if trigger not in TRIGGER_VALUES:
        raise ApiError(400, "INVALID_TRIGGER", "未知的触发方式")
    _require_active(change_set)

    team = change_set.project.team
    resolved_agent = agent
    if resolved_agent is None and agent_id is None:
        try:
            resolved_agent = agents_service.resolve_agent(team, agent_id=None)
        except providers.ProviderError as exc:
            raise ApiError(400, "AGENT_NOT_READY", str(exc))
    elif resolved_agent is None and agent_id is not None:
        try:
            resolved_agent = agents_service.resolve_agent(
                team, agent_id=agent_id
            )
        except providers.ProviderError as exc:
            raise ApiError(400, "AGENT_NOT_READY", str(exc))
    if resolved_agent is None and not agents_service.env_ready():
        raise ApiError(
            400,
            "AGENT_NOT_CONFIGURED",
            "还没有已发布的「代码评审」智能体，请到「智能体平台」新建并发布一个",
        )

    prompt_version = config.prompt_version()
    rules_version = _rules_version(change_set)
    if trigger != AIReviewRun.TRIGGER_MANUAL and not force:
        reusable = (
            change_set.ai_runs.filter(
                status=AIReviewRun.STATUS_DONE,
                head_sha=change_set.head_sha,
                prompt_version=prompt_version,
                rules_version=rules_version,
            )
            .order_by("-id")
            .first()
        )
        if reusable is not None:
            return reusable

    _cancel_active(change_set, "被新一轮评审取代")
    last_round = (
        change_set.ai_runs.aggregate(value=Max("round_no")).get("value") or 0
    )
    base_sha = incremental_base(change_set)
    run = AIReviewRun.objects.create(
        change_set=change_set,
        head_sha=change_set.head_sha,
        base_sha=base_sha,
        round_no=last_round + 1,
        trigger=trigger,
        focus=(focus or "")[:200],
        mode=(
            AIReviewRun.MODE_DEEP
            if mode == AIReviewRun.MODE_DEEP
            else AIReviewRun.MODE_FAST
        ),
        target_paths=[str(path)[:300] for path in (target_paths or [])][:20],
        status=AIReviewRun.STATUS_QUEUED,
        prompt_version=prompt_version,
        rules_version=rules_version,
        agent=resolved_agent,
        agent_version=(
            resolved_agent.active_version if resolved_agent else None
        ),
        provider=(
            provider.name
            if provider
            else (
                resolved_agent.provider
                if resolved_agent
                else config.provider_name()
            )
        ),
        model=(
            provider.model
            if provider
            else (
                (resolved_agent.model if resolved_agent else "")
                or config.model_name()
            )
        ),
    )
    # 注入的桩（测试/联调）同步执行，便于断言。
    # 真实调用一律走后台线程：大变更要跑几分钟，不能把 HTTP 请求挂死，
    # 也不该在状态流转的事务里占着数据库写锁（SQLite 会直接报 database is locked）。
    # 页面靠轮询读 progress；进程重启由 fail_if_orphaned 收尾。
    if provider is not None:
        execute_review(run, provider=provider)
    elif trigger == AIReviewRun.TRIGGER_MANUAL or config.run_inline():
        transaction.on_commit(lambda: _spawn_background(run.id, provider))
    return run


def _spawn_background(run_id, provider=None):
    """在独立线程里跑一轮评审；异常不外抛，失败由 run 自身记录。"""

    def _run():
        try:
            run = AIReviewRun.objects.get(id=run_id)
        except AIReviewRun.DoesNotExist:
            return
        try:
            execute_review(run, provider=provider)
        except Exception:  # noqa: BLE001 - 后台线程不能把异常抛给调用方
            pass

    threading.Thread(
        target=_run, daemon=True, name=f"ai-review-{run_id}"
    ).start()


def enqueue_first_review(change_set):
    """需求单进入待验收时调用：自动首评。

    任何异常都不外抛——状态流转不应该被 AI 评审拖垮。
    """
    if change_set is None or not config.enabled():
        return None
    try:
        return trigger_review(
            change_set, trigger=AIReviewRun.TRIGGER_AUTO_FIRST
        )
    except Exception:  # noqa: BLE001 - 首评失败不影响验收流程
        return None


def enqueue_refresh(change_set):
    """head 变化后调用：刷新汇总，并按开关决定是否自动复评。"""
    if change_set is None or not config.enabled():
        return None
    if change_set.story is None:
        return None
    if change_set.story.status != Story.STATUS_PENDING_ACCEPT:
        return None
    # 人工已经下过「通过」：关单后不再自动复评，新增提交由人决定是否重开评审
    if change_set.reviews.filter(verdict=CodeReview.VERDICT_APPROVE).exists():
        return None
    if not config_auto_refresh():
        return None
    try:
        return trigger_review(
            change_set, trigger=AIReviewRun.TRIGGER_AUTO_REFRESH
        )
    except Exception:  # noqa: BLE001 - 自动复评失败退化成"提示可手动复评"
        return None


def config_auto_refresh():
    from django.conf import settings

    return bool(getattr(settings, "AI_REVIEW_AUTO_REFRESH", True))


def _set_progress(run, percent, text):
    """写进度：只动这两列，避免把别的字段写回旧值。"""
    percent = max(0, min(99, int(percent)))
    text = (text or "")[:64]
    if run.progress == percent and run.progress_text == text:
        return
    AIReviewRun.objects.filter(id=run.id).update(
        progress=percent, progress_text=text
    )
    run.progress = percent
    run.progress_text = text


def execute_review(run, provider=None):
    """执行一轮评审：读上下文 → agent 循环 → 校验 → 落库。

    失败保持 run 的失败态与原因，绝不落半份意见；无论成败都写一条
    AgentInvocation，保证调用量与失败率可量化。
    """
    # 抢占式启动：只有把 queued 改成 running 的那一方真正执行，
    # 防止后台线程与 worker 同时领到同一轮任务
    claimed = AIReviewRun.objects.filter(
        id=run.id, status=AIReviewRun.STATUS_QUEUED
    ).update(
        status=AIReviewRun.STATUS_RUNNING,
        started_at=timezone.now(),
        progress=5,
        progress_text="准备上下文",
    )
    if not claimed:
        run.refresh_from_db()
        return run
    run.refresh_from_db()
    spec = agents_service.build_spec(run.agent) if run.agent_id else None
    invocation = agents_service.start_invocation(
        run.agent,
        run.change_set.project.team,
        scene="code_review",
        change_set=run.change_set,
        review_run=run,
        mode=run.mode,
        input_summary=f"{run.change_set.branch_name}@{run.head_sha[:10]}",
    )
    client = provider
    remote_runtime = bool(
        run.agent_id and run.agent.runtime == "remote"
    )
    if client is None and not remote_runtime:
        try:
            if run.agent_id:
                client = agents_service.build_provider(run.agent)
            else:
                client = providers.get_provider()
        except providers.ProviderError as exc:
            agents_service.finish_invocation(
                invocation, status="failed", error=str(exc), spec=spec
            )
            return _fail(run, str(exc))
    try:
        outcome = orchestrator.review(
            run.change_set,
            provider=client,
            agent=run.agent,
            on_progress=lambda percent, text: _set_progress(run, percent, text),
            mode=run.mode,
            target_paths=run.target_paths,
            base_sha=run.base_sha or None,
            spec=spec,
            invocation_id=invocation.id if invocation else None,
        )
    except orchestrator.ReviewError as exc:
        agents_service.finish_invocation(
            invocation, status="failed", error=str(exc), spec=spec
        )
        return _fail(run, str(exc))
    except providers.ProviderError as exc:
        agents_service.finish_invocation(
            invocation, status="failed", error=str(exc), spec=spec
        )
        return _fail(run, str(exc))
    except Exception as exc:  # noqa: BLE001 - 未预期异常也要留下可读原因
        agents_service.finish_invocation(
            invocation,
            status="failed",
            error=f"{type(exc).__name__}: {exc}",
            spec=spec,
        )
        return _fail(run, f"{type(exc).__name__}: {exc}")
    agents_service.finish_invocation(
        invocation,
        status="done",
        verdict=outcome["result"].get("verdict", ""),
        tokens_total=outcome.get("tokens") or 0,
        steps=outcome.get("steps") or 0,
        duration_ms=outcome.get("duration_ms") or 0,
        trace=outcome.get("trace") or [],
        tool_rows=outcome.get("tool_rows") or [],
        spec=spec,
    )
    agents_service.mark_used(run.agent)
    _persist(run, outcome)
    return run


def _fail(run, message):
    run.refresh_from_db(fields=["status"])
    if run.status == AIReviewRun.STATUS_CANCELLED:
        # 人工已通过/任务被取消，不能再把取消态覆盖成失败态
        return run
    run.status = AIReviewRun.STATUS_FAILED
    run.error = (message or "")[:500]
    run.progress = 100
    run.progress_text = "评审失败"
    run.finished_at = timezone.now()
    run.save(
        update_fields=[
            "status", "error", "progress", "progress_text", "finished_at",
        ]
    )
    return run


def render_body(issue):
    """行级意见正文：五段式固定模板，保证每条都能被人快速核查。"""
    lines = [f"【问题】{issue['title']}"]
    basis = issue.get("evidence") or ""
    if issue.get("violates"):
        basis = f"对应「{issue['violates']}」；{basis}".strip("；")
    if basis:
        lines.append(f"【依据】{basis}")
    if issue.get("impact"):
        lines.append(f"【影响】{issue['impact']}")
    if issue.get("suggestion"):
        lines.append(f"【建议】{issue['suggestion']}")
    confidence = {"high": "高", "medium": "中", "low": "低"}.get(
        issue.get("confidence"), "中"
    )
    lines.append(f"【置信】{confidence}")
    return "\n".join(lines)


def _match_previous(previous, taken, issue):
    """按文件 + 行号（允许 ±2 行漂移）认领上轮意见，避免重复建行。"""
    candidates = [
        row
        for row in previous
        if row.id not in taken and row.file_path == issue["file_path"]
    ]
    if not candidates:
        return None
    best = min(candidates, key=lambda row: abs(row.line_no - issue["line_no"]))
    if abs(best.line_no - issue["line_no"]) <= 2:
        return best
    return None


def _blame(change_set, issue):
    repo = git_ops.mirror_if_ready(change_set.project)
    if repo is None:
        return ""
    try:
        return git_ops.blame_line(
            repo, change_set.head_sha, issue["file_path"], issue["line_no"]
        )
    except Exception:  # noqa: BLE001 - 归属失败不影响意见本身
        return ""


def _persist(run, outcome):
    run.refresh_from_db(fields=["status"])
    change_set = run.change_set
    change_set.refresh_from_db(fields=["status", "head_sha"])
    # 人工已通过/已关单，或本轮已被取消：不再落任何意见，避免通过后继续冒出新轮次
    if (
        run.status != AIReviewRun.STATUS_RUNNING
        or change_set.status != ChangeSet.STATUS_IN_REVIEW
        or run.head_sha != change_set.head_sha
    ):
        if run.status == AIReviewRun.STATUS_RUNNING:
            run.status = AIReviewRun.STATUS_CANCELLED
            run.error = "变更集已通过或 head 已变化，结果作废"
            run.finished_at = timezone.now()
            run.save(update_fields=["status", "error", "finished_at"])
        return run
    result = outcome["result"]
    previous = list(
        change_set.comments.filter(
            is_ai=True, parent__isnull=True, resolved=False
        ).exclude(ai_run=run)
    )
    prev_by_id = {row.id: row for row in previous}
    fixed_ids = {
        int(item)
        for item in (result.get("fixed_previous") or [])
        if str(item).isdigit() and int(item) in prev_by_id
    }
    matched = set()
    created = 0
    for issue in result["issues"]:
        target = None
        carried = issue.get("carried_from")
        if carried and carried in prev_by_id and carried not in matched:
            target = prev_by_id[carried]
        if target is None:
            target = _match_previous(previous, matched, issue)
        if target is not None:
            matched.add(target.id)
            target.issue_state = "persisting"
            target.line_no = issue["line_no"]
            target.severity = issue["severity"]
            target.body = render_body(issue)
            target.ai_run = run
            target.confidence = issue.get("confidence") or "verified"
            target.save(
                update_fields=[
                    "issue_state",
                    "line_no",
                    "severity",
                    "body",
                    "ai_run",
                    "confidence",
                    "updated_at",
                ]
            )
            continue
        ReviewComment.objects.create(
            change_set=change_set,
            file_path=issue["file_path"],
            line_no=issue["line_no"],
            side=ReviewComment.SIDE_NEW,
            body=render_body(issue),
            severity=issue["severity"],
            is_ai=True,
            issue_state="new",
            ai_run=run,
            confidence=issue.get("confidence") or "verified",
            commit_sha=_blame(change_set, issue),
        )
        created += 1

    stale = 0
    carried = 0
    try:
        repo = git_ops.mirror_if_ready(change_set.project)
    except Exception:  # noqa: BLE001 - 拿不到仓库就一律标过期
        repo = None
    head_sha = change_set.head_sha
    for row in previous:
        if row.id in matched or row.id in fixed_ids:
            continue
        # 增量评审不会覆盖旧 diff：若该行在 head 上仍由同一提交引入，说明代码没动，意见仍存在
        if repo and row.commit_sha and row.line_no:
            try:
                current = git_ops.blame_line(
                    repo, head_sha, row.file_path, row.line_no
                )
            except Exception:  # noqa: BLE001 - 读不到就当过期
                current = ""
            if current and current == row.commit_sha:
                row.issue_state = "persisting"
                row.save(update_fields=["issue_state", "updated_at"])
                carried += 1
                continue
        row.issue_state = "stale"
        row.save(update_fields=["issue_state", "updated_at"])
        stale += 1
    fixed = 0
    for comment_id in fixed_ids:
        if comment_id in matched:
            continue
        row = prev_by_id[comment_id]
        row.issue_state = "fixed"
        row.save(update_fields=["issue_state", "updated_at"])
        fixed += 1

    counts = dict(result.get("counts") or {})
    counts.update(
        {
            "new": created,
            "persisting": len(matched) + carried,
            "fixed": fixed,
            "stale": stale,
        }
    )
    run.verdict = result["verdict"]
    run.summary = result.get("summary", "")
    run.requirement_coverage = result.get("requirement_coverage") or []
    run.security_check = result.get("security_check") or []
    run.checked_scope = result.get("checked_scope") or {}
    run.not_covered = result.get("not_covered") or []
    run.counts = counts
    run.trace = outcome.get("trace") or []
    run.tokens = outcome.get("tokens") or 0
    run.steps = outcome.get("steps") or 0
    run.duration_ms = outcome.get("duration_ms") or 0
    run.rules_version = outcome.get("rules_version") or run.rules_version
    run.open_questions = (result.get("open_questions") or [])[:20]
    run.dimensions = result.get("dimensions") or []
    run.dismissed = result.get("dismissed") or []
    run.status = AIReviewRun.STATUS_DONE
    run.progress = 100
    run.progress_text = "已完成"
    run.finished_at = timezone.now()
    run.save()
    _notify_done(run)


def _notify_done(run):
    change_set = run.change_set
    recipient = change_set.assignee or (
        change_set.story.assignee if change_set.story else None
    )
    if recipient is None:
        return
    verdict_label = {
        AIReviewRun.VERDICT_ISSUES: "发现问题",
        AIReviewRun.VERDICT_CLEAN: "未发现问题",
        AIReviewRun.VERDICT_INSUFFICIENT: "无法判断",
    }.get(run.verdict, "已完成")
    counts = run.counts or {}
    try:
        notify(
            recipient,
            EVENT_AI_REVIEW_DONE,
            title=f"AI 评审完成：{change_set.branch_name}（{verdict_label}）",
            body=(
                f"P0 {counts.get('p0', 0)} · P1 {counts.get('p1', 0)}"
                f" · P2 {counts.get('p2', 0)}"
            ),
            url=(
                f"/teams/{change_set.project.team_id}"
                f"/reviews/{change_set.id}"
            ),
            dedupe_key=f"ai-review-done:{run.id}",
        )
    except Exception:  # noqa: BLE001 - 通知失败不影响评审结果
        return


def run_pending(limit=5):
    """worker 调用：消费排队中的评审任务。"""
    rows = list(
        AIReviewRun.objects.filter(status=AIReviewRun.STATUS_QUEUED)
        .select_related("change_set", "agent")
        .order_by("id")[:limit]
    )
    done = 0
    for run in rows:
        expired = run.head_sha != run.change_set.head_sha
        closed = run.change_set.status != ChangeSet.STATUS_IN_REVIEW
        if expired or closed:
            run.status = AIReviewRun.STATUS_CANCELLED
            run.error = (
                "head 已更新，放弃过期任务"
                if expired
                else "变更集已通过或已结束，停止 AI 评审"
            )
            run.finished_at = timezone.now()
            run.save(update_fields=["status", "error", "finished_at"])
            continue
        execute_review(run)
        done += 1
    return done


def fail_if_orphaned(run):
    """运行态超过「超时 + 2 分钟」还没结束，判定执行已中断。

    典型场景：进程被重启/杀掉，后台线程没了，run 会永远停在 running。
    由读接口顺手收尾，页面就不会一直转圈。
    """
    if run is None or run.status != AIReviewRun.STATUS_RUNNING:
        return run
    started = run.started_at or run.created_at
    if (timezone.now() - started).total_seconds() <= config.timeout_seconds() + 120:
        return run
    run.status = AIReviewRun.STATUS_FAILED
    run.error = "执行中断（服务重启或超时），请重新评审"
    run.progress = 100
    run.progress_text = "已中断"
    run.finished_at = timezone.now()
    run.save(
        update_fields=[
            "status", "error", "progress", "progress_text", "finished_at",
        ]
    )
    return run


def latest_run(change_set):
    return change_set.ai_runs.order_by("-id").first()


def review_summary(change_set):
    """两个常驻汇总（设计 §1.4）：评论按状态分组 + commit 总览。

    纯数据库聚合，head 一变就能实时刷新，不依赖 AI 是否跑完。
    """
    latest = latest_run(change_set)
    comments = list(
        change_set.comments.filter(is_ai=True, parent__isnull=True)
    )
    buckets = {"new": 0, "persisting": 0, "fixed": 0, "stale": 0}
    by_severity = {"p0": 0, "p1": 0, "p2": 0}
    open_items = 0
    for row in comments:
        state = row.issue_state or "new"
        buckets[state] = buckets.get(state, 0) + 1
        if state in ("new", "persisting"):
            by_severity[row.severity] = by_severity.get(row.severity, 0) + 1
            if not row.resolved:
                open_items += 1

    story = change_set.story
    commits = []
    if story is not None:
        per_sha = {}
        for row in comments:
            if row.commit_sha:
                per_sha[row.commit_sha[:10]] = per_sha.get(row.commit_sha[:10], 0) + 1
        for row in BranchCommit.objects.filter(story=story).order_by(
            "-committed_at", "-id"
        )[:50]:
            commits.append(
                {
                    "sha": row.sha[:10],
                    "full_sha": row.sha,
                    "title": row.title,
                    "author": row.author,
                    "branch": row.branch_name,
                    "additions": row.additions,
                    "deletions": row.deletions,
                    "issues": per_sha.get(row.sha[:10], 0),
                }
            )
    return {
        "latest_run": latest,
        "stale": latest is None
        or latest.head_sha != change_set.head_sha
        or latest.status != AIReviewRun.STATUS_DONE,
        "comments": {
            "states": buckets,
            "by_severity": by_severity,
            "open": open_items,
            "total": len(comments),
        },
        "commits": commits,
    }


@transaction.atomic
def record_external_round(
    change_set,
    *,
    token,
    client_name,
    head_sha,
    verdict,
    summary,
    issues,
    fixed_ids,
    checked_scope=None,
    not_covered=None,
    focus="",
):
    """外部 MCP 提交的一轮评审：落 AIReviewRun + 意见，并做轮次承接。

    与平台内评审共用 AIReviewRun / ReviewComment，评审页无需改数据源；
    区别只在于执行者是用户自己的 AI，run 上记录 token 与客户端名。
    """
    # 锁变更集，保证 round_no 不并发撞号
    ChangeSet.objects.select_for_update().filter(pk=change_set.pk).first()
    last_round = (
        change_set.ai_runs.aggregate(value=Max("round_no")).get("value") or 0
    )
    now = timezone.now()
    run = AIReviewRun.objects.create(
        change_set=change_set,
        head_sha=head_sha,
        round_no=last_round + 1,
        trigger=AIReviewRun.TRIGGER_EXTERNAL,
        origin=AIReviewRun.ORIGIN_EXTERNAL,
        external_client=(client_name or "")[:64],
        mcp_token=token,
        focus=(focus or "")[:200],
        mode=AIReviewRun.MODE_DEEP,
        status=AIReviewRun.STATUS_DONE,
        verdict=verdict,
        summary=summary or "",
        checked_scope=checked_scope or {},
        not_covered=not_covered or [],
        provider="mcp",
        model=(client_name or "")[:64],
        progress=100,
        progress_text="外部评审完成",
        started_at=now,
        finished_at=now,
    )

    previous = list(
        change_set.comments.filter(
            is_ai=True, parent__isnull=True, resolved=False
        ).exclude(ai_run=run)
    )
    prev_by_id = {row.id: row for row in previous}
    fixed_ids = {
        int(item)
        for item in (fixed_ids or [])
        if str(item).isdigit() and int(item) in prev_by_id
    }
    matched = set()
    created = 0
    for issue in issues:
        carried = issue.get("carried_from")
        target = (
            prev_by_id.get(carried)
            if carried in prev_by_id and carried not in matched
            else None
        )
        if target is None:
            target = _match_previous(previous, matched, issue)
        if target is not None:
            matched.add(target.id)
            target.issue_state = ReviewComment.STATE_PERSISTING
            target.file_path = issue["file_path"]
            target.line_no = issue["line_no"]
            target.side = issue.get("side") or ReviewComment.SIDE_NEW
            target.severity = issue["severity"]
            target.body = issue["body"]
            target.ai_run = run
            target.confidence = issue.get("confidence") or "verified"
            target.commit_sha = issue.get("commit_sha") or target.commit_sha
            target.save(
                update_fields=[
                    "issue_state",
                    "file_path",
                    "line_no",
                    "side",
                    "severity",
                    "body",
                    "ai_run",
                    "confidence",
                    "commit_sha",
                    "updated_at",
                ]
            )
            continue
        ReviewComment.objects.create(
            change_set=change_set,
            file_path=issue["file_path"],
            line_no=issue["line_no"],
            side=issue.get("side") or ReviewComment.SIDE_NEW,
            body=issue["body"],
            severity=issue["severity"],
            is_ai=True,
            issue_state=ReviewComment.STATE_NEW,
            ai_run=run,
            confidence=issue.get("confidence") or "verified",
            commit_sha=issue.get("commit_sha") or "",
        )
        created += 1

    fixed = 0
    stale = 0
    for row in previous:
        if row.id in matched:
            continue
        if row.id in fixed_ids:
            row.issue_state = ReviewComment.STATE_FIXED
            fixed += 1
        else:
            row.issue_state = ReviewComment.STATE_STALE
            stale += 1
        row.save(update_fields=["issue_state", "updated_at"])

    open_rows = change_set.comments.filter(
        is_ai=True,
        parent__isnull=True,
        resolved=False,
        issue_state__in=[ReviewComment.STATE_NEW, ReviewComment.STATE_PERSISTING],
    )
    by_severity = {"p0": 0, "p1": 0, "p2": 0}
    for row in open_rows:
        by_severity[row.severity] = by_severity.get(row.severity, 0) + 1
    counts = {
        "p0": by_severity.get("p0", 0),
        "p1": by_severity.get("p1", 0),
        "p2": by_severity.get("p2", 0),
        "new": created,
        "persisting": len(matched),
        "fixed": fixed,
        "stale": stale,
    }
    run.counts = counts
    run.save(update_fields=["counts"])
    if change_set.assignee_id and change_set.assignee_id != token.user_id:
        notify(
            change_set.assignee,
            EVENT_AI_REVIEW_DONE,
            title=(
                f"{change_set.branch_name} 第 {run.round_no} 轮评审完成："
                f"{run.get_verdict_display()}"
            ),
            body=(summary or "")[:200],
            url=(
                f"/teams/{change_set.project.team_id}/reviews/"
                f"{change_set.id}"
            ),
            dedupe_key=f"mcp-review-done:{run.id}",
        )
    return run, counts
