"""同步服务：把远程仓库的提交同步进平台。

链路：镜像仓库 → 迁出点(merge-base) → 增量落库 → 回填需求单关联。
同一 sha 重复同步不会产生重复记录，落库以 (项目, 分支, sha) 去重。
"""

import logging
import threading

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.code import git_ops
from apps.code.models import CodeBranch, SyncTask
from apps.common.exceptions import ApiError
from apps.stories.commit_title import parse_story_no
from apps.stories.models import BranchCommit, Project, Story
from apps.stories.services import build_repo_links

logger = logging.getLogger(__name__)


def resolve_story(project, title):
    """commit 标题里的 --story=1024 反查需求单；解析不出来返回 None。"""
    no_seq = parse_story_no(title)
    if not no_seq:
        return None
    return Story.objects.filter(
        project=project, no_seq=no_seq, is_deleted=False
    ).first()


def upsert_commit(project, branch_name, base_branch, row, stat, fork_point, source):
    """写入或更新一条 commit 记录；返回 1 表示新增，0 表示已存在。"""
    url = build_repo_links(project.repo_url, branch_name, base_branch, row["sha"])["commit"]
    defaults = {
        "base_branch": base_branch,
        "title": row["title"][:255],
        "message": row["message"],
        "author": row["author"],
        "committed_at": parse_datetime(row["committed_at"]) if row["committed_at"] else None,
        "url": url,
        "additions": stat["additions"],
        "deletions": stat["deletions"],
        "files_changed": stat["files_changed"],
        "parent_shas": row["parents"],
        "fork_point_sha": fork_point,
        "source": source,
    }
    obj, created = BranchCommit.objects.get_or_create(
        project=project,
        branch_name=branch_name,
        sha=row["sha"],
        defaults=defaults,
    )
    if not created:
        changed = []
        for field, value in defaults.items():
            if field == "url":
                continue
            if getattr(obj, field) != value:
                setattr(obj, field, value)
                changed.append(field)
        if changed:
            obj.save(update_fields=changed)

    story = resolve_story(project, row["title"])
    if story and obj.story_id != story.id:
        obj.story = story
        obj.save(update_fields=["story"])
    return 1 if created else 0


def sync_branch(project, branch_name, source="manual"):
    """同步一条开发分支：算迁出点 → 拉范围内提交 → 落库 → 更新分支状态。"""
    base = git_ops.validate_branch(project.main_branch or "main")
    branch = git_ops.validate_branch(branch_name)
    repo = git_ops.ensure_mirror(project)

    if branch == base:
        # 主线没有「相对自己」的提交范围，只记录 head；部署预检与分支页都靠它
        head = git_ops.rev_parse(repo, base) or ""
        branch_row, _ = CodeBranch.objects.update_or_create(
            project=project,
            name=branch,
            defaults={
                "base_branch": base,
                "fork_point_sha": head,
                "head_sha": head,
                "commit_count": 0,
                "last_synced_at": timezone.now(),
                "last_sync_status": CodeBranch.STATUS_OK,
                "last_sync_message": "",
            },
        )
        return {
            "created": 0,
            "total": 0,
            "fork_point": head,
            "head": head,
            "branch": branch_row.name,
        }

    fork_point = git_ops.merge_base(repo, base, branch)
    rows = git_ops.branch_commits(repo, base, branch)

    created = 0
    for row in rows:
        stat = git_ops.commit_stat(repo, row["sha"])
        created += upsert_commit(
            project, branch, base, row, stat, fork_point, source
        )

    head = rows[-1]["sha"] if rows else ""
    branch_row, _ = CodeBranch.objects.update_or_create(
        project=project,
        name=branch,
        defaults={
            "base_branch": base,
            "fork_point_sha": fork_point,
            "head_sha": head,
            "commit_count": len(rows),
            "last_synced_at": timezone.now(),
            "last_sync_status": CodeBranch.STATUS_OK,
            "last_sync_message": "",
        },
    )
    return {
        "created": created,
        "total": len(rows),
        "fork_point": fork_point,
        "head": head,
        "branch": branch_row.name,
    }


def calibrate_project(project):
    """定时校准：镜像里的分支 head 与平台记录不一致就重新同步。"""
    repo = git_ops.ensure_mirror(project)
    heads = git_ops.local_branches(repo)
    known = {
        row.name: row.head_sha
        for row in CodeBranch.objects.filter(project=project)
    }
    synced = []
    for name, head in heads.items():
        if known.get(name) == head:
            continue
        sync_branch(project, name, source="calibrate")
        synced.append(name)
    return synced


def sync_project(project, source="auto"):
    """整个项目对齐一次：拉镜像，分支 head 或迁出点变了就重同步。

    没有 webhook 时的兜底：主线合并后 merge-base 会变，即使分支 head 没动，
    也要按新基线重算一遍，页面上的「待合入 / 已合入」才跟得上。
    """
    repo = git_ops.ensure_mirror(project)
    base = project.main_branch or "main"
    heads = git_ops.local_branches(repo)
    stored = {
        row.name: row for row in CodeBranch.objects.filter(project=project)
    }
    synced = []
    for name in sorted(heads):
        live_fork = git_ops.merge_base(repo, base, name)
        row = stored.get(name)
        stale = (
            row is None
            or row.head_sha != heads[name]
            or (live_fork and row.fork_point_sha != live_fork)
        )
        if not stale:
            continue
        sync_branch(project, name, source=source)
        synced.append(name)
    return {
        "project": project.slug,
        "branches": len(heads),
        "synced": synced,
        "created": 0,
    }


def enqueue_branch_sync(project, branch_name, source="manual", payload=None):
    """同一分支只留一个待执行任务，避免连续 push 堆积重复任务。"""
    task = SyncTask.objects.filter(
        project=project,
        branch_name=branch_name,
        kind=SyncTask.KIND_BRANCH,
        status=SyncTask.STATUS_PENDING,
    ).first()
    if task is not None:
        if payload:
            task.payload = {**task.payload, **payload}
            task.save(update_fields=["payload", "updated_at"])
        return task
    return SyncTask.objects.create(
        project=project,
        branch_name=branch_name,
        kind=SyncTask.KIND_BRANCH,
        payload={"source": source, **(payload or {})},
    )


def run_pending_tasks(limit=20):
    """执行待处理的同步任务；返回处理条数。"""
    tasks = list(
        SyncTask.objects.filter(status=SyncTask.STATUS_PENDING).order_by("id")[:limit]
    )
    for task in tasks:
        task.status = SyncTask.STATUS_RUNNING
        task.attempts += 1
        task.save(update_fields=["status", "attempts", "updated_at"])
        try:
            if task.kind == SyncTask.KIND_CALIBRATE:
                calibrate_project(task.project)
            else:
                source = (task.payload or {}).get("source", "manual")
                sync_branch(task.project, task.branch_name, source=source)
            task.status = SyncTask.STATUS_DONE
            task.last_error = ""
        except ApiError as exc:
            task.status = SyncTask.STATUS_FAILED
            task.last_error = exc.message[:255]
        except Exception as exc:  # noqa: BLE001 - worker 不能因单条任务崩掉
            task.status = SyncTask.STATUS_FAILED
            task.last_error = str(exc)[:255]
        task.finished_at = timezone.now()
        task.save(update_fields=["status", "last_error", "finished_at", "updated_at"])
    return len(tasks)


def _run_project_sync(project_id, source):
    from django.db import close_old_connections

    close_old_connections()
    try:
        project = Project.objects.filter(id=project_id).first()
        if project is not None:
            sync_project(project, source=source)
    except Exception:  # noqa: BLE001 - 后台同步失败不能影响验收结果
        logger.exception(
            "后台同步失败：project=%s source=%s", project_id, source
        )
    finally:
        close_old_connections()


def schedule_project_sync(project_id, source="accept"):
    """验收/发布后异步同步整个项目。

    同步要拉远端并重算多个分支，不能塞进验收请求的数据库事务；这里用 daemon
    线程在提交后补一次，即使部署环境没跑 code_sync_worker 也能生效。
    """
    if not project_id:
        return None
    thread = threading.Thread(
        target=_run_project_sync,
        args=(project_id, source),
        name=f"collab-sync-{project_id}",
        daemon=True,
    )
    thread.start()
    return thread


def queue_calibration(projects=None):
    """给开启了同步的项目排一个校准任务。"""
    queryset = Project.objects.filter(sync_enabled=True)
    if projects is not None:
        queryset = queryset.filter(id__in=[p.id for p in projects])
    created = 0
    for project in queryset:
        # 同一个项目只留一个待执行的校准任务，避免 worker 卡住时任务堆积
        SyncTask.objects.filter(
            project=project,
            kind=SyncTask.KIND_CALIBRATE,
            status=SyncTask.STATUS_PENDING,
        ).delete()
        SyncTask.objects.create(
            project=project, kind=SyncTask.KIND_CALIBRATE, payload={"source": "calibrate"}
        )
        created += 1
    return created
