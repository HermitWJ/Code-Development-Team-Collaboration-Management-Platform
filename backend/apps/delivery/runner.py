"""部署执行器：串行跑一条流水线的阶段，把输出实时写进日志文件。

可替换的执行后端（DELIVERY_EXECUTOR）：
- `shell`（默认）：真实执行阶段命令，生产/服务器用；
- `demo`：不执行任何命令，按固定节奏输出模拟日志，本地 Windows 与烟测用。

安全边界：
- 命令来自流水线配置（团队管理员维护），请求只能传分支；
- 分支先过字符集校验，再过白名单；
- 同一项目或同一检出工作目录同一时刻只允许一个部署任务；不同项目互不阻塞。
"""

import os
import re
import signal
import subprocess
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib import error as urlerror
from urllib import request as urlrequest

from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from apps.common.exceptions import ApiError
from apps.delivery.models import Deployment, Pipeline, normalize_work_dir
from apps.delivery import deploy_script
from apps.delivery.remote import RemoteShell
from apps.notifications.events import EVENT_DEPLOY_FAILED
from apps.notifications.services import notify

BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")
STAGE_TIMEOUT_DEFAULT = 600
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_READ_LIMIT = 800


def is_valid_branch(branch):
    """git ref 的保守校验：字符集之外，还要挡住 .. 与首尾斜杠等路径穿越写法。"""
    branch = (branch or "").strip()
    if not BRANCH_RE.match(branch):
        return False
    if ".." in branch or "//" in branch:
        return False
    if branch.startswith(("/", ".", "-")) or branch.endswith(("/", ".")):
        return False
    return True

# 正在跑的进程：deployment_id -> Popen，取消时用来立刻杀进程
_ACTIVE = {}
_ACTIVE_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# 日志
# --------------------------------------------------------------------------- #

def log_root():
    root = Path(getattr(settings, "DELIVERY_LOG_ROOT", "") or ".")
    root.mkdir(parents=True, exist_ok=True)
    return root


def log_path(deployment):
    if not deployment.log_file:
        return None
    return log_root() / deployment.log_file


class LogWriter:
    """一行一行追加，写失败不影响部署本身。"""

    def __init__(self, deployment):
        self.deployment = deployment
        self.path = log_path(deployment)
        self.lines = 0
        self.bytes = 0
        if self.path is not None:
            try:
                self.bytes = self.path.stat().st_size
            except OSError:
                self.bytes = 0

    def write(self, text=""):
        line = str(text).replace("\r", "").rstrip("\n")
        if self.path is None or self.bytes >= LOG_MAX_BYTES:
            return
        try:
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()
            self.lines += 1
            self.bytes += len(line.encode("utf-8")) + 1
        except OSError:
            pass


def read_log(deployment, offset=0, limit=LOG_READ_LIMIT):
    """按行增量读取；返回 (本次行, 下一个 offset, 文件总行数)。"""
    path = log_path(deployment)
    if path is None or not path.is_file():
        return [], 0, 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return [], 0, 0
    total = len(lines)
    start = max(0, min(int(offset or 0), total))
    chunk = lines[start : start + limit]
    return chunk, start + len(chunk), total


# --------------------------------------------------------------------------- #
# 变量与校验
# --------------------------------------------------------------------------- #

def _pipeline_vars(pipeline, deployment):
    server = pipeline.server if pipeline.server_id else None
    binding = ((server.facts or {}).get("deploy_binding") or {}) if server else {}
    script = pipeline.engine_script or binding.get("script") or ""
    return {
        "branch": deployment.branch,
        "stable_branch": pipeline.production_branch,
        "work_dir": pipeline.work_dir,
        "repo_url": pipeline.repo_url,
        "script": script,
        "target": getattr(pipeline, "deploy_target", "") or "",
        "deploy_target": getattr(pipeline, "deploy_target", "") or "",
        "pipeline": pipeline.name,
        "environment": pipeline.environment,
        "health_check_url": pipeline.health_check_url,
        "task": str(deployment.id),
        "server_host": server.host if server else "127.0.0.1",
        "ssh_user": server.ssh_user if server else "",
        "deploy_dir": server.deploy_dir if server else "",
    }


def render_template(template, values):
    """只替换已知占位符，避免用户命令里的其它花括号被当成变量。"""

    def _replace(match):
        key = match.group(1)
        return str(values.get(key, match.group(0)))

    return re.sub(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", _replace, template or "")


def _stage_states(stages):
    states = []
    for index, stage in enumerate(stages):
        stages[index] = {**stage, "key": stage.get("key") or f"s{index + 1}"}
        states.append(
            {
                "key": stages[index]["key"],
                "name": stage.get("name") or f"阶段 {index + 1}",
                "status": "pending",
                "started_at": None,
                "finished_at": None,
                "duration_ms": 0,
                "exit_code": None,
            }
        )
    return states


def _now_iso():
    return timezone.localtime().strftime("%Y-%m-%d %H:%M:%S")


def _git(work_dir, *args):
    if not work_dir or not Path(work_dir).is_dir():
        return ""
    try:
        return (
            subprocess.check_output(
                ["git", "-C", work_dir, *args],
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
            .decode("utf-8", "replace")
            .strip()
        )
    except Exception:  # noqa: BLE001
        return ""


def _capture_commit(deployment, work_dir, before=False, remote=None):
    """把服务器工作目录的 HEAD 记进记录；失败不影响部署。"""
    if remote is not None:
        import shlex

        code, output = remote.capture(
            f"git -C {shlex.quote(work_dir)} rev-parse HEAD", timeout=15
        )
        commit = output.strip().splitlines()[-1][:64] if code == 0 and output else ""
        subject = ""
        if commit:
            code, output = remote.capture(
                f"git -C {shlex.quote(work_dir)} log -1 --pretty=%s", timeout=15
            )
            subject = output.strip().splitlines()[-1][:255] if code == 0 else ""
    else:
        commit = _git(work_dir, "rev-parse", "HEAD")[:64]
        subject = _git(work_dir, "log", "-1", "--pretty=%s")[:255] if commit else ""
    if not commit:
        return
    if before:
        deployment.commit_before = commit
        deployment.save(update_fields=["commit_before"])
        return
    deployment.commit_after = commit
    if subject:
        deployment.commit_subject = subject
    deployment.save(update_fields=["commit_after", "commit_subject"])



# --------------------------------------------------------------------------- #
# 启动
# --------------------------------------------------------------------------- #

def _reap_stale(team_id, project_id=None):
    """只清理对应项目里明显超时的僵尸记录，不误伤其它项目的任务。"""
    timeout = int(getattr(settings, "DELIVERY_RUN_TIMEOUT", 1800))
    deadline = timezone.now() - timedelta(seconds=timeout + 600)
    queryset = Deployment.objects.filter(
        team_id=team_id,
        status__in=Deployment.ACTIVE_STATUSES,
        created_at__lt=deadline,
    )
    if project_id is not None:
        queryset = queryset.filter(project_id=project_id)
    queryset.update(
        status=Deployment.STATUS_FAILED,
        error_message="执行器中断，按超时判定为失败",
        finished_at=timezone.now(),
    )


def reap_stale_all():
    """worker 启动时清理所有团队的僵尸任务。"""
    timeout = int(getattr(settings, "DELIVERY_RUN_TIMEOUT", 1800))
    deadline = timezone.now() - timedelta(seconds=timeout + 600)
    return Deployment.objects.filter(
        status__in=Deployment.ACTIVE_STATUSES,
        created_at__lt=deadline,
    ).update(
        status=Deployment.STATUS_FAILED,
        error_message="执行器中断，按超时判定为失败",
        finished_at=timezone.now(),
    )


def start_deployment(pipeline, branch, user, trigger=Deployment.TRIGGER_MANUAL,
                     rollback_of=None, note=""):
    """校验 + 落库 + 起后台线程；返回 Deployment。"""
    branch = (branch or "").strip()
    if not is_valid_branch(branch):
        raise ApiError(
            400, "INVALID_BRANCH", "分支名不合法（只允许字母、数字、. _ - /）"
        )
    if not pipeline.allows_branch(branch):
        raise ApiError(
            403,
            "BRANCH_NOT_ALLOWED",
            f"分支 {branch} 不在该流水线的白名单内",
            {"allowed": pipeline.branch_whitelist()},
        )
    if not pipeline.stages:
        raise ApiError(400, "NO_STAGES", "该流水线还没有配置任何阶段")
    if _executor() != "demo" and pipeline.server_id and not pipeline.server.has_credential:
        raise ApiError(
            400,
            "SERVER_NO_CREDENTIAL",
            "目标服务器还没有配置私钥或密码，请先在「服务器配置」里补充",
        )

    if not pipeline.project_id:
        raise ApiError(400, "PROJECT_REQUIRED", "流水线必须绑定项目后才能发布")

    stages = [dict(stage) for stage in pipeline.stages]

    _reap_stale(pipeline.team_id, project_id=pipeline.project_id)

    from django.db.models import Q

    from apps.stories.models import Project

    with transaction.atomic():
        # 锁粒度收敛到当前项目：不同项目的发布互不等待，同项目仍能串行准入
        Project.objects.select_for_update().filter(pk=pipeline.project_id).first()
        active = Deployment.objects.filter(
            team_id=pipeline.team_id, status__in=Deployment.ACTIVE_STATUSES
        )
        project_q = Q(project_id=pipeline.project_id) | Q(
            pipeline__project_id=pipeline.project_id
        )
        busy_project = active.filter(project_q).first()
        if busy_project is not None:
            raise ApiError(
                409,
                "DEPLOY_BUSY",
                "当前项目已有部署任务正在执行，请等待其结束",
                {"deployment_id": busy_project.id, "scope": "project"},
            )
        norm_work_dir = normalize_work_dir(pipeline.work_dir)
        busy_dir = next(
            (
                row
                for row in active.select_related("pipeline")
                .only("id", "pipeline__server_id", "pipeline__work_dir")
                if row.pipeline
                and row.pipeline.server_id == pipeline.server_id
                and normalize_work_dir(row.pipeline.work_dir) == norm_work_dir
            ),
            None,
        )
        if busy_dir is not None:
            raise ApiError(
                409,
                "DEPLOY_BUSY",
                "目标工作目录正被其它流水线部署占用，请等待其结束",
                {"deployment_id": busy_dir.id, "scope": "work_dir"},
            )

        deployment = Deployment.objects.create(
            team_id=pipeline.team_id,
            pipeline=pipeline,
            project_id=pipeline.project_id,
            pipeline_name=pipeline.name,
            environment=pipeline.environment,
            project_name=pipeline.project.name if pipeline.project else "",
            server_name=pipeline.server.name if pipeline.server_id else "",
            executor=(
                Deployment.EXECUTOR_SSH
                if pipeline.server_id
                else Deployment.EXECUTOR_LOCAL
            ),
            branch=branch,
            status=Deployment.STATUS_QUEUED,
            trigger=trigger,
            operator=user if getattr(user, "is_authenticated", False) else None,
            operator_name=(getattr(user, "first_name", "") or getattr(user, "username", ""))
            if user
            else "",
            stage_states=_stage_states(stages),
            stages_snapshot=stages,
            note=note or "",
            rollback_of=rollback_of,
        )
        deployment.log_file = f"{deployment.id}.log"
        deployment.save(update_fields=["log_file"])

    if _worker_mode() == "queue":
        # 独立 worker 轮询领取；平台自身重启不会杀掉执行进程
        return deployment

    thread = threading.Thread(
        target=_execute,
        args=(deployment.id,),
        daemon=True,
        name=f"delivery-{deployment.id}",
    )
    thread.start()
    return deployment


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #

def _execute(deployment_id):
    close_old_connections()
    try:
        deployment = Deployment.objects.select_related(
            "pipeline", "pipeline__server"
        ).get(pk=deployment_id)
        _run(deployment)
    except Exception as exc:  # noqa: BLE001
        try:
            deployment = Deployment.objects.get(pk=deployment_id)
            deployment.status = Deployment.STATUS_FAILED
            deployment.error_message = str(exc)[:255]
            deployment.finished_at = timezone.now()
            if deployment.started_at:
                deployment.duration_ms = int(
                    (deployment.finished_at - deployment.started_at).total_seconds() * 1000
                )
            states = deployment.stage_states or []
            for state in states:
                if state.get("status") == "running":
                    state["status"] = "failed"
            deployment.stage_states = states
            deployment.save()
            _finish_pipeline(deployment)
        except Exception:  # noqa: BLE001
            pass
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE.pop(deployment_id, None)
        connection.close()


def execute_deployment(deployment_id):
    """独立 worker 入口：跑一条已领取的部署。"""
    _execute(deployment_id)


def _sync_skill(writer, server, pipeline=None):
    """部署前对齐平台托管的内置引擎；自定义入口绝不自动覆盖。"""

    binding = (server.facts or {}).get("deploy_binding") or {}
    mode = binding.get("mode")
    if mode in ("custom", "existing"):
        writer.write(f"[ok] 使用已绑定部署入口：{binding.get('script') or '-'}（跳过自动下发）")
        return

    script_in_use = (pipeline.engine_script if pipeline else "") or binding.get("script") or ""
    deploy_dir = (server.deploy_dir or "").rstrip("/")
    managed_paths = {
        f"{deploy_dir}/deploy.sh",
        f"{deploy_dir}/.collab/engine/scripts/deploy.sh",
        f"{deploy_dir}/skill/collab-deploy/scripts/deploy.sh",
    }
    if script_in_use and script_in_use not in managed_paths:
        writer.write(f"[ok] 使用流水线指定的脚本 {script_in_use}，跳过平台脚本自动同步")
        return
    if not mode and not server.skill_digest:
        # 从未通过平台托管过的机器，不擅自往 deploy.sh 写文件
        writer.write("[info] 服务器未绑定平台托管部署脚本，跳过自动同步")
        return

    try:
        digest = deploy_script.managed_engine_digest()
    except Exception as exc:  # noqa: BLE001
        writer.write(f"[warn] 计算部署脚本指纹失败，跳过同步：{exc}")
        return
    if not digest:
        writer.write("[warn] 平台侧找不到部署脚本，跳过同步")
        return
    current_digest = binding.get("engine_digest") or (
        server.skill_digest if mode != "builtin" else server.skill_digest
    )
    if digest == (server.skill_digest or "") or digest == (binding.get("engine_digest") or ""):
        writer.write(f"[ok] 部署引擎已是最新（{digest[:8]}）")
        return
    writer.write(f"[info] 部署引擎版本不一致（{str(current_digest or '')[:8] or '未下发'} → {digest[:8]}），同步托管引擎 …")
    try:
        if mode == "builtin":
            deploy_script.sync_builtin_engine(server)
            new_binding = {**binding, "engine_digest": digest}
            facts = dict(server.facts or {})
            facts["deploy_binding"] = new_binding
            server.facts = facts
            server.save(update_fields=["facts"])
        else:
            # 历史服务器未使用薄分发器：不静默覆盖自定义脚本，提示显式下发
            writer.write("[warn] 服务器使用历史脚本布局，为避免覆盖自定义内容已跳过自动同步；请在「服务器配置」重新下发")
            return
    except Exception as exc:  # noqa: BLE001
        writer.write(f"[warn] 同步托管部署引擎失败，本次沿用远端现有脚本：{exc}")
        return
    writer.write("[ok] 托管部署引擎已更新")


def _run(deployment):
    pipeline = deployment.pipeline
    writer = LogWriter(deployment)
    deployment.status = Deployment.STATUS_RUNNING
    deployment.started_at = timezone.now()
    deployment.save(update_fields=["status", "started_at"])

    writer.write("=" * 68)
    writer.write(f"流水线   : {deployment.pipeline_name}（{deployment.environment}）")
    writer.write(f"目标分支 : {deployment.branch}")
    writer.write(f"操作人   : {deployment.operator_name or '-'}")
    writer.write(f"开始时间 : {_now_iso()}")
    writer.write(f"工作目录 : {pipeline.work_dir if pipeline else '-'}")
    if pipeline and getattr(pipeline, "deploy_target", ""):
        writer.write(f"部署目标 : {pipeline.deploy_target}")
    if pipeline and pipeline.project:
        writer.write(f"所属项目 : {pipeline.project.name}（ID {pipeline.project_id}）")
    if deployment.executor == Deployment.EXECUTOR_SSH:
        writer.write(
            f"执行位置 : {deployment.server_name or '（服务器已删除）'} · SSH 远程"
        )
    else:
        writer.write("执行位置 : 平台本机")
    writer.write("=" * 68)

    if pipeline is None:
        raise RuntimeError("流水线已被删除，本次部署无法继续")

    remote = None

    try:
        use_remote = (
            deployment.executor == Deployment.EXECUTOR_SSH
            and _executor() != "demo"
        )
        if use_remote:
            server = pipeline.server if pipeline.server_id else None
            if server is None:
                raise RuntimeError("目标服务器已被删除，无法执行远程部署")
            writer.write(
                f"[info] 连接 {server.ssh_user}@{server.host}:{server.ssh_port} …"
            )
            remote = RemoteShell(server)
            remote.connect()
            writer.write(f"[ok] SSH 已连接（{remote.fingerprint}）")
            _sync_skill(writer, server, pipeline=pipeline)

        _capture_commit(deployment, pipeline.work_dir, before=True, remote=remote)
        values = _pipeline_vars(pipeline, deployment)
        # 阶段配置以「开始那一刻」的快照为准，运行期间改流水线不影响本次执行
        commands = deployment.stages_snapshot or pipeline.stages or []
        states = list(deployment.stage_states or [])

        timeout_total = int(getattr(settings, "DELIVERY_RUN_TIMEOUT", 1800))
        deadline = time.time() + timeout_total
        failed_stage = None

        for index, state in enumerate(states):
            stage = commands[index] if index < len(commands) else {}
            if _cancel_requested(deployment.id):
                _mark_stage(state, "canceled")
                _save_states(deployment, states)
                deployment.status = Deployment.STATUS_CANCELED
                deployment.exit_code = -2
                writer.write("!!! 收到取消请求，部署已中止")
                break
            if time.time() > deadline:
                _mark_stage(state, "timeout")
                _save_states(deployment, states)
                deployment.status = Deployment.STATUS_TIMEOUT
                deployment.exit_code = -9
                deployment.error_message = f"整体超时（>{timeout_total}s）"
                writer.write(f"!!! 整体执行超时（>{timeout_total}s）")
                break

            _mark_stage(state, "running")
            state["started_at"] = _now_iso()
            _save_states(deployment, states)

            name = state.get("name") or f"阶段 {index + 1}"
            if stage.get("enabled") is False:
                _mark_stage(state, "skipped")
                state["exit_code"] = 0
                state["started_at"] = state["finished_at"] = _now_iso()
                _save_states(deployment, states)
                writer.write("")
                writer.write(f"--- [{index + 1}/{len(states)}] {name}（引擎能力接管，已让位跳过）")
                continue
            kind = (stage.get("type") or "shell").lower()
            command = render_template(stage.get("command") or "", values)
            timeout = int(stage.get("timeout") or STAGE_TIMEOUT_DEFAULT)
            writer.write("")
            writer.write(f"--- [{index + 1}/{len(states)}] {name}")
            if command:
                writer.write(f"$ {command}" if kind == "shell" else f"GET {command}")

            started = time.time()
            if kind == "http":
                code = _run_http_check(
                    writer,
                    command or values["health_check_url"],
                    int(stage.get("expect") or 200),
                    timeout,
                    remote=remote,
                )
            elif _executor() == "demo":
                code = _run_demo(writer, command, index, deployment)
            else:
                code = _run_shell(
                    writer,
                    deployment,
                    command,
                    pipeline.work_dir,
                    timeout,
                    remote=remote,
                )

            state["duration_ms"] = int((time.time() - started) * 1000)
            state["finished_at"] = _now_iso()
            state["exit_code"] = code
            optional = bool(stage.get("optional"))
            if code == 0:
                _mark_stage(state, "success")
                writer.write(f"[ok] {name} 完成（{state['duration_ms']}ms）")
                if (state.get("key") or "").lower() in ("pull", "checkout", "fetch"):
                    _capture_commit(deployment, pipeline.work_dir, remote=remote)
            elif optional:
                _mark_stage(state, "skipped")
                writer.write(f"[warn] {name} 失败但允许跳过（exit={code}），继续后续阶段")
            else:
                _mark_stage(state, "failed")
                writer.write(f"[error] {name} 失败（exit={code}），部署中止")
                deployment.status = Deployment.STATUS_FAILED
                deployment.exit_code = code
                deployment.error_message = f"{name}失败（exit={code}）"
                failed_stage = state
                break
            _save_states(deployment, states)

        if failed_stage is None and deployment.status == Deployment.STATUS_RUNNING:
            deployment.status = Deployment.STATUS_SUCCESS
            deployment.exit_code = 0

        deployment.finished_at = timezone.now()
        if deployment.started_at:
            deployment.duration_ms = int(
                (deployment.finished_at - deployment.started_at).total_seconds()
                * 1000
            )
        deployment.log_lines = writer.lines
        deployment.save()
        if not deployment.commit_after:
            _capture_commit(deployment, pipeline.work_dir, remote=remote)
    finally:
        if remote is not None:
            remote.close()

    writer.write("")
    writer.write("=" * 68)
    writer.write(f"部署结束，状态: {deployment.get_status_display().upper()}")
    writer.write("=" * 68)

    _finish_pipeline(deployment)
    _after_finish(deployment, pipeline)


def _save_states(deployment, states):
    deployment.stage_states = states
    deployment.save(update_fields=["stage_states"])


def _mark_stage(state, status):
    state["status"] = status


def _executor():
    return (getattr(settings, "DELIVERY_EXECUTOR", "shell") or "shell").lower()


def _worker_mode():
    return (getattr(settings, "DELIVERY_WORKER", "thread") or "thread").lower()


def _cancel_requested(deployment_id):
    return Deployment.objects.filter(
        pk=deployment_id, cancel_requested=True
    ).exists()


def _finish_pipeline(deployment):
    Pipeline.objects.filter(pk=deployment.pipeline_id).update(
        last_status=(
            Pipeline.STATUS_SUCCESS
            if deployment.status == Deployment.STATUS_SUCCESS
            else Pipeline.STATUS_FAILED
        ),
        last_run_at=deployment.finished_at or timezone.now(),
        last_operator=deployment.operator_name or "",
    )


def _after_finish(deployment, pipeline):
    """失败通知 + 自动回退；任何异常都不该影响已落库的部署结论。"""
    try:
        if deployment.status in (
            Deployment.STATUS_FAILED,
            Deployment.STATUS_TIMEOUT,
        ):
            _notify_failure(deployment)
        if (
            deployment.status == Deployment.STATUS_FAILED
            and pipeline is not None
            and pipeline.auto_rollback
            and deployment.rollback_of_id is None
            and deployment.branch != pipeline.production_branch
            and pipeline.production_branch
        ):
            rollback = start_deployment(
                pipeline,
                pipeline.production_branch,
                deployment.operator,
                trigger=Deployment.TRIGGER_ROLLBACK,
                rollback_of=deployment,
                note=f"自动回退自 #{deployment.id}",
            )
            writer = LogWriter(deployment)
            writer.write(
                f"[warn] 已自动发起回退：#{rollback.id} → {pipeline.production_branch}"
            )
    except Exception:  # noqa: BLE001
        pass


def _notify_failure(deployment):
    target = deployment.operator
    if target is None and deployment.pipeline and deployment.pipeline.created_by:
        target = deployment.pipeline.created_by
    if target is None:
        return
    notify(
        user=target,
        event_type=EVENT_DEPLOY_FAILED,
        title=f"部署失败：{deployment.pipeline_name}",
        body=(
            f"分支 {deployment.branch} 部署失败"
            f"（{deployment.error_message or '未知原因'}），"
            f"记录 #{deployment.id} 可查看完整日志。"
        ),
        url=f"/teams/{deployment.team_id}/deployments?open={deployment.id}",
        dedupe_key=f"deploy-failed-{deployment.id}",
    )


# --------------------------------------------------------------------------- #
# 阶段执行
# --------------------------------------------------------------------------- #

def _run_demo(writer, command, index, deployment):
    time.sleep(0.12)
    writer.write(f"[demo] 模拟执行第 {index + 1} 个阶段（未触碰服务器）")
    time.sleep(0.12)
    lowered = (command or "").lower()
    stable = deployment.pipeline.production_branch if deployment.pipeline else ""
    # 联调分支失败、生产分支成功：用来演示「失败自动回退」而不影响回退本身
    if "demo-fail-if-not-prod" in lowered:
        if deployment.branch != stable:
            writer.write("[demo] 非生产分支命中失败标记，返回退出码 1")
            return 1
        writer.write("[demo] 生产分支放行，返回退出码 0")
        return 0
    if "demo-fail" in lowered or "exit 1" in lowered:
        writer.write("[demo] 命中失败标记，返回退出码 1")
        return 1
    writer.write("[demo] 输出正常，返回退出码 0")
    return 0


def _run_http_check(writer, url, expect, timeout, remote=None):
    if not url:
        writer.write("[warn] 未配置健康检查地址，跳过")
        return 0
    if _executor() == "demo" and remote is None:
        writer.write(f"[demo] 跳过真实健康检查（{url}），按成功处理")
        return 0
    if remote is not None:
        import shlex

        limit = max(1, min(timeout, 60))
        command = (
            f"curl -s -o /dev/null -w '%{{http_code}}' --max-time {limit} "
            f"{shlex.quote(url)}"
        )
        code, output = remote.capture(command, timeout=limit + 15)
        text = (output or "").strip().splitlines()
        text = text[-1] if text else ""
        if not text.isdigit():
            writer.write("[error] 服务器上无法完成健康检查（缺少 curl 或请求失败）")
            return 1
        status = int(text)
    else:
        try:
            with urlrequest.urlopen(url, timeout=max(1, min(timeout, 60))) as response:
                status = response.status
        except urlerror.HTTPError as exc:
            status = exc.code
        except Exception as exc:  # noqa: BLE001
            writer.write(f"[error] 健康检查请求失败：{exc}")
            return 1
    writer.write(f"[info] 健康检查返回 {status}（期望 {expect}）")
    return 0 if status == expect else 1


def _run_shell(writer, deployment, command, workdir, timeout, remote=None):
    if not command:
        writer.write("[warn] 阶段命令为空，跳过")
        return 0

    base_env = {
        "PYTHONUNBUFFERED": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "DEPLOY_TASK": str(deployment.id),
        "DEPLOY_BRANCH": deployment.branch,
        "DEPLOY_PROJECT_ID": str(deployment.project_id or ""),
        "DEPLOY_OPERATOR": deployment.operator_name or "",
        "DEPLOY_STABLE_BRANCH": deployment.pipeline.production_branch
        if deployment.pipeline
        else "",
    }
    pip_index = getattr(settings, "DELIVERY_PIP_INDEX_URL", "")
    npm_registry = getattr(settings, "DELIVERY_NPM_REGISTRY", "")
    if pip_index:
        base_env["PIP_INDEX_URL"] = pip_index
    if npm_registry:
        base_env["NPM_CONFIG_REGISTRY"] = npm_registry
        base_env["YARN_REGISTRY"] = npm_registry

    if remote is not None:
        last_check = {"at": 0.0}

        def cancel_check():
            # 每 2 秒读一次库即可，避免远端命令期间把数据库打满
            if time.time() - last_check["at"] < 2:
                return False
            last_check["at"] = time.time()
            return _cancel_requested(deployment.id)

        try:
            return remote.run(
                command,
                workdir=workdir,
                env=base_env,
                timeout=timeout,
                writer=writer.write,
                cancel_check=cancel_check,
            )
        except Exception as exc:  # noqa: BLE001
            writer.write(f"[error] 远端执行失败：{exc}")
            return -1

    env = dict(os.environ)
    env.update(base_env)
    if workdir and not Path(workdir).is_dir():
        writer.write(f"[error] 本机工作目录不存在：{workdir}（拒绝回落到平台目录执行命令）")
        return 97
    cwd = workdir if workdir else None
    popen_kwargs = {
        "shell": True,
        "cwd": str(cwd) if cwd else None,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "bufsize": 1,
        "env": env,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
    else:
        popen_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )

    try:
        proc = subprocess.Popen(command, **popen_kwargs)
    except Exception as exc:  # noqa: BLE001
        writer.write(f"[error] 无法启动命令：{exc}")
        return -1

    with _ACTIVE_LOCK:
        _ACTIVE[deployment.id] = proc

    def pump():
        try:
            for line in proc.stdout:
                writer.write(line.rstrip("\n"))
        except Exception:  # noqa: BLE001
            pass

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()

    started = time.time()
    code = None
    while True:
        code = proc.poll()
        if code is not None:
            break
        if time.time() - started > timeout:
            writer.write(f"!!! 阶段超时（>{timeout}s），强制终止")
            _terminate(proc)
            code = -9
            break
        if _cancel_requested(deployment.id):
            writer.write("!!! 收到取消请求，终止当前阶段")
            _terminate(proc)
            code = -2
            break
        time.sleep(0.4)

    reader.join(timeout=5)
    return code


def _terminate(proc):
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- #
# 取消
# --------------------------------------------------------------------------- #

def request_cancel(deployment):
    if not deployment.is_active:
        raise ApiError(400, "NOT_RUNNING", "该部署已结束，不能取消")
    deployment.cancel_requested = True
    deployment.save(update_fields=["cancel_requested"])
    with _ACTIVE_LOCK:
        proc = _ACTIVE.get(deployment.id)
    if proc is not None:
        _terminate(proc)
    return deployment
