"""Git 操作封装。

三条硬约束：
1. 永远用列表参数调用 subprocess，不经过 shell，仓库地址里的字符不会被展开；
2. 默认只跑白名单里的只读命令；唯一例外是 create_remote_branch 的
   `git push <url> <sha>:refs/heads/<branch>`，只在用户明确要求新建开发分支时调用；
3. 每次调用都有超时，坏仓库不会把 worker 线程拖死。
"""

try:  # Windows 没有 fcntl：本地开发退化到 msvcrt，仍保持互斥语义
    import fcntl
except ImportError:  # pragma: no cover - 仅 Windows 走这里
    fcntl = None
    import msvcrt

import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from django.conf import settings

from apps.common.exceptions import ApiError

logger = logging.getLogger(__name__)

BRANCH_PROBE_TIMEOUT = 8
URL_RE = re.compile(r"(?i)\b(?:https?|ssh|git)://[^\s'\"]+")
SECRET_PARAM_RE = re.compile(
    r"(?i)(token|password|passwd|secret|access_key)=([^\s&]+)"
)
WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s'\"]+")
UNIX_PATH_RE = re.compile(r"(?<![\w.])/(?:[^\s/'\"]+/)+[^\s/'\"]+")


def sanitize_git_text(text, paths=()):
    """对外错误只给脱敏片段：整段 URL 与服务器绝对路径都替换成占位符。

    URL 里可能带用户名/token，路径会暴露镜像目录结构，二者都不能回给调用方。
    """
    cleaned = URL_RE.sub("<url>", text or "")
    cleaned = SECRET_PARAM_RE.sub(r"\1=***", cleaned)
    for path in paths:
        if path:
            cleaned = cleaned.replace(str(path), "<repo>")
    cleaned = WINDOWS_PATH_RE.sub("<path>", cleaned)
    cleaned = UNIX_PATH_RE.sub("<path>", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()[:180]


def _lock_file(handle):
    """非阻塞排它锁；拿不到锁抛 OSError（调用方据此判定他人正在拉取）。"""
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)


def _unlock_file(handle):
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return
    try:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:  # pragma: no cover - 文件已关闭时无需解锁
        pass
from apps.common.validators import BRANCH_PATTERN, is_safe_clone_source

GIT_TIMEOUT = 60
CLONE_TIMEOUT = 300
# 读接口里顺手做一次增量拉取的超时：GitHub 抖动时一次握手能拖到 20 秒以上，
# 卡在 15 秒会把本来能拉通的请求判成失败，所以放宽到 45 秒（后台线程，不挡页面）
READ_FETCH_TIMEOUT = 45
# 后台拉取冷却：同一镜像 60 秒内只拉一次，避免每次翻页都等网络
READ_FETCH_INTERVAL = 60
# 远端操作的重试次数与退避基数：网络抖一下就断的请求，重连一次基本就通了
GIT_RETRY_ATTEMPTS = 3
GIT_RETRY_BACKOFF = 3
# 镜像仓库应有的 refspec；缺了它 fetch 只会写 FETCH_HEAD，refs 永远长不出来
MIRROR_REFSPEC = "+refs/*:refs/*"
# 成功克隆/更新过的标记：空壳目录（克隆被打断）没有它，不能被当成可用镜像
MIRROR_MARKER = ".collab-mirror-ok"
_FETCH_LOCK = threading.Lock()
_FETCHING = set()
_LAST_FETCH = {}
SHORTSTAT_PATTERN = re.compile(
    r"(\d+) files? changed"
    r"(?:, (\d+) insertions?\(\+\))?"
    r"(?:, (\d+) deletions?\(-\))?"
)
MAX_FILE_PATCH_BYTES = 60 * 1024


def git_binary():
    path = shutil.which("git")
    if not path:
        raise ApiError(400, "GIT_UNAVAILABLE", "服务器未安装 git")
    return path


def _git_env():
    """git 子进程的公共环境。

    私有仓库缺凭证时不能让 git 卡在账号密码提示上；连接假死也要尽快失败，
    交给上层重试，否则 worker 线程会一直挂到 gunicorn 的 timeout 被杀。
    """
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=15")
    env.setdefault("GIT_HTTP_LOW_SPEED_LIMIT", "1000")
    env.setdefault("GIT_HTTP_LOW_SPEED_TIME", "30")
    return env


def _run(args, timeout=GIT_TIMEOUT):
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            encoding="utf-8",
            errors="replace",
            env=_git_env(),
        )
    except subprocess.TimeoutExpired:
        raise ApiError(400, "GIT_TIMEOUT", f"git 命令超时：{args[1] if len(args) > 1 else args[0]}")
    except OSError:
        raise ApiError(400, "GIT_FAILED", "无法执行 git 命令")


def _run_net(args, timeout=GIT_TIMEOUT, attempts=GIT_RETRY_ATTEMPTS):
    """远端操作带重试：GitHub 抖动时重连一次通常就好了。"""
    result = None
    for index in range(attempts):
        try:
            result = _run(args, timeout=timeout)
        except ApiError:
            if index == attempts - 1:
                raise
        else:
            if result.returncode == 0:
                return result
        if index < attempts - 1:
            time.sleep(GIT_RETRY_BACKOFF * (index + 1))
    return result


def _try_lock(path):
    """镜像级互斥：gunicorn 多个 worker 和同步 worker 会同时拉同一个仓库。"""
    try:
        handle = open(str(path / ".collab-fetch.lock"), "a+")
    except OSError:
        return None
    try:
        _lock_file(handle)
    except OSError:
        handle.close()
        return None
    return handle


def _git_config(path, key):
    result = _run([git_binary(), "-C", str(path), "config", "--get", key])
    return result.stdout.strip() if result.returncode == 0 else ""


def _mirror_ready(path, url=None):
    """镜像是不是一份能用的仓库。

    只看 HEAD 存在不够：克隆被打断会留下空壳（没有 refspec、没有 ref），
    之后每次 fetch 只写 FETCH_HEAD，refs 永远长不出来，页面就一直拿不到提交树。
    所以还要求「这份镜像是成功克隆/更新过的」。
    """
    if not (path / "HEAD").exists():
        return False
    if url and _git_config(path, "remote.origin.url") != url:
        return False
    refspec = _git_config(path, "remote.origin.fetch")
    refs = _run(
        [git_binary(), "-C", str(path), "for-each-ref", "--count=1", "refs/"]
    ).stdout.strip()
    if not refspec:
        # 对象还在、只是缺 refspec：补上即可，不必整仓重克隆
        if not refs:
            return False
        _run(
            [git_binary(), "-C", str(path), "config",
             "remote.origin.fetch", MIRROR_REFSPEC]
        )
        return True
    if refs:
        return True
    # 远端确实还没有提交时也是合法的空镜像，但只有成功克隆过才算数
    return (path / MIRROR_MARKER).exists()


def _clone_mirror(url, path):
    git = git_binary()
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(path, ignore_errors=True)
    result = _run_net(
        [git, "clone", "--mirror", "--quiet", url, str(path)],
        timeout=CLONE_TIMEOUT,
        attempts=2,
    )
    if result.returncode != 0:
        shutil.rmtree(path, ignore_errors=True)
        raise ApiError(
            400, "GIT_CLONE_FAILED", f"克隆仓库失败：{result.stderr.strip()[:180]}"
        )
    if _git_config(path, "remote.origin.fetch") != MIRROR_REFSPEC:
        _run(
            [git, "-C", str(path), "config", "remote.origin.fetch", MIRROR_REFSPEC]
        )
    (path / MIRROR_MARKER).touch()
    return path


def _fetch_mirror(path, timeout=READ_FETCH_TIMEOUT, attempts=2):
    """增量拉取；别的进程正在拉时返回 None，调用方直接用本地 refs。"""
    handle = _try_lock(path)
    if handle is None:
        return None
    try:
        result = _run_net(
            [git_binary(), "-C", str(path), "remote", "update", "--prune"],
            timeout=timeout,
            attempts=attempts,
        )
        if result is not None and result.returncode == 0:
            (path / MIRROR_MARKER).touch()
        return result
    finally:
        try:
            _unlock_file(handle)
        finally:
            handle.close()


def validate_branch(name):
    branch = (name or "").strip()
    if not BRANCH_PATTERN.fullmatch(branch):
        raise ApiError(400, "INVALID_PARAM", "分支名包含非法字符")
    return branch


def mirror_root():
    """镜像仓库根目录；生产用 GIT_MIRROR_ROOT 指到大盘，本地默认项目内目录。"""
    root = os.environ.get("GIT_MIRROR_ROOT") or str(Path(settings.BASE_DIR) / ".git-mirrors")
    Path(root).mkdir(parents=True, exist_ok=True)
    return Path(root)


def mirror_path(project):
    return mirror_root() / f"team{project.team_id}-{project.slug}.git"


def clone_url_of(project):
    """私有仓库用 clone_url（可带只读 Deploy Key 的 SSH 地址），否则用仓库地址。"""
    return (project.clone_url or project.repo_url or "").strip()


def safe_remote_url(url):
    """执行 git 前的地址兜底校验。

    序列化层已经拦过一次，这里再兜一层：数据库里可能存着早期写入、
    或绕过接口直接改库的值，不能让 `ext::` 之类的地址进到 git 参数里。
    """
    text = (url or "").strip()
    if not text:
        raise ApiError(400, "REPO_URL_MISSING", "项目未配置仓库地址")
    if not is_safe_clone_source(text):
        raise ApiError(400, "INVALID_REPO_URL", "仓库地址不合法")
    return text


def ensure_mirror(project):
    """保证本地有一份镜像仓库；没有就克隆，已有就更新。"""
    url = safe_remote_url(clone_url_of(project))
    path = mirror_path(project)
    if not _mirror_ready(path, url):
        # 地址变了，或者上次克隆被打断只留下空壳：旧镜像对不上，直接作废重建
        return _clone_mirror(url, path)
    result = _fetch_mirror(path, timeout=CLONE_TIMEOUT, attempts=2)
    if result is not None and result.returncode != 0:
        raise ApiError(
            400, "GIT_FETCH_FAILED", f"更新仓库失败：{result.stderr.strip()[:180]}"
        )
    return path


def remote_branches(url, timeout=GIT_TIMEOUT, attempts=GIT_RETRY_ATTEMPTS):
    """列出远端分支：创建项目时用来验证仓库地址是否可用。"""
    url = safe_remote_url(url)
    git = git_binary()
    result = _run_net(
        [git, "ls-remote", "--heads", url], timeout=timeout, attempts=attempts
    )
    if result.returncode != 0:
        raise ApiError(400, "REPO_UNREACHABLE", "仓库不可达，请检查地址与只读凭证")
    rows = []
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        sha, ref = parts[0].strip(), parts[1].strip()
        if ref.startswith("refs/heads/"):
            rows.append({"name": ref[len("refs/heads/"):], "sha": sha})
    return rows


def remote_branch_head(url, branch, timeout=BRANCH_PROBE_TIMEOUT):
    """远端某条分支的 head；不存在返回空串。

    建分支前必须先看远端：只看本地镜像会把「远端已有、本地没拉过」判成不存在，
    随后 push 被拒，错误被误报成「没有写权限」。
    """
    url = safe_remote_url(url)
    branch = validate_branch(branch)
    result = _run_net(
        [
            git_binary(), "ls-remote", "--heads", url,
            f"refs/heads/{branch}",
        ],
        timeout=timeout,
        attempts=1,
    )
    if result.returncode != 0:
        raise ApiError(400, "REPO_UNREACHABLE", "仓库不可达，请检查地址与凭证")
    ref = f"refs/heads/{branch}"
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[1].strip() == ref:
            return parts[0].strip()
    return ""


def create_remote_branch(project, branch, base=""):
    """从基线在远端建一条开发分支。

    平台平时只拿只读 Deploy Key；只有仓库地址本身带写权限（如 HTTPS 令牌）
    时这一步才会成功，失败时返回脱敏后的原因，让用户手动创建。
    """
    branch = validate_branch(branch)
    base = validate_branch(base or project.main_branch or "main")
    url = safe_remote_url(clone_url_of(project))

    remote_head = remote_branch_head(url, branch)
    if remote_head:
        return {
            "name": branch,
            "base_branch": base,
            "head_sha": remote_head,
            "created": False,
        }

    repo = ensure_mirror(project)
    base_sha = rev_parse(repo, base)
    if not base_sha:
        raise ApiError(
            400, "BASE_BRANCH_NOT_FOUND", f"镜像里找不到基线分支 {base}，请先同步仓库"
        )
    result = _run_net(
        [
            git_binary(), "-C", str(repo), "push", url,
            f"{base_sha}:refs/heads/{branch}",
        ],
        timeout=GIT_TIMEOUT,
        attempts=1,
    )
    if result.returncode != 0:
        stderr = sanitize_git_text(result.stderr, [str(repo)])
        logger.warning(
            "create_remote_branch failed: project=%s branch=%s stderr=%s",
            project.id,
            branch,
            stderr,
        )
        manual = f"git checkout -b {branch} {base} && git push -u origin {branch}"
        raise ApiError(
            400,
            "BRANCH_CREATE_FAILED",
            "远端建分支失败，仓库凭据可能没有写权限，请手动创建",
            {
                "branch": branch,
                "base_branch": base,
                "manual_command": manual,
                "reason": "push_rejected",
                "stderr": stderr,
            },
        )
    # 镜像里的 ref 立即补齐，下次 fetch 前页面也能看到这条分支
    _run(
        [git_binary(), "-C", str(repo), "update-ref", f"refs/heads/{branch}", base_sha]
    )
    return {
        "name": branch,
        "base_branch": base,
        "head_sha": base_sha,
        "created": True,
    }


def merge_base(repo, base, branch):
    """迁出点：分支与基线最后一次分叉的那个提交；算不出来返回空串。"""
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "merge-base", base, branch], timeout=GIT_TIMEOUT
    )
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def branch_commits(repo, base, branch, limit=500):
    """基线之后、属于该分支的提交（含父提交列表），时间正序。

    只取 base..branch 范围：main 上的历史不会重复算到每条开发分支头上。
    """
    git = git_binary()
    result = _run(
        [
            git, "-C", str(repo), "log", "--reverse", f"--max-count={limit}",
            "--date=iso-strict",
            "--format=%H%x1f%P%x1f%an%x1f%aI%x1f%s%x1f%b%x1e",
            f"{base}..{branch}",
        ],
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        raise ApiError(400, "GIT_RANGE_FAILED", f"读取 {base}..{branch} 失败")
    rows = []
    for block in result.stdout.split("\x1e"):
        block = block.strip("\n")
        if not block.strip():
            continue
        parts = block.split("\x1f")
        if len(parts) < 5:
            continue
        rows.append(
            {
                "sha": parts[0].strip(),
                "parents": [item for item in parts[1].split() if item],
                "author": parts[2].strip()[:64],
                "committed_at": parts[3].strip(),
                "title": parts[4].strip()[:255],
                "message": parts[5].strip() if len(parts) > 5 else "",
            }
        )
    return rows


def parent_shas(repo, sha):
    """单个提交的父提交列表（合并提交有两个父）。

    `git show --shortstat` 对合并提交默认不输出 diff，凡是需要"这次提交改了什么"
    的地方，都得先知道它有没有父、父是谁。
    """
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "rev-list", "--parents", "-n", "1", sha],
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        return []
    parts = result.stdout.split()
    return parts[1:] if len(parts) > 1 else []


def commit_stat(repo, sha):
    """单个 commit 的增删行数与变更文件数。

    合并提交在 `git show --shortstat` 下没有任何输出（git 默认不展开 merge
    diff），所以统一按「第一父提交 → 本提交」的净差异计算；普通提交与原来的
    结果完全一致，根提交（无父）才回退到 git show。
    """
    git = git_binary()
    parents = parent_shas(repo, sha)
    if parents:
        args = [
            git, "-C", str(repo), "diff", "--shortstat", parents[0], sha,
        ]
    else:
        args = [
            git, "-C", str(repo), "show", "--shortstat", "--format=", sha,
        ]
    result = _run(args, timeout=GIT_TIMEOUT)
    stat = {"additions": 0, "deletions": 0, "files_changed": 0}
    if result.returncode != 0:
        return stat
    match = SHORTSTAT_PATTERN.search(result.stdout)
    if match:
        stat["files_changed"] = int(match.group(1))
        stat["additions"] = int(match.group(2) or 0)
        stat["deletions"] = int(match.group(3) or 0)
    return stat


def commit_files(repo, sha):
    """变更文件列表与每个文件的增删行（合并提交按第一父提交算）。"""
    git = git_binary()
    parents = parent_shas(repo, sha)
    if parents:
        args = [git, "-C", str(repo), "diff", "--numstat", parents[0], sha]
    else:
        args = [
            git, "-C", str(repo), "show", "--numstat", "--format=", sha,
        ]
    result = _run(args, timeout=GIT_TIMEOUT)
    files = []
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added, deleted, path = parts[0].strip(), parts[1].strip(), parts[2].strip()
        files.append(
            {
                "path": path,
                "additions": 0 if added == "-" else int(added or 0),
                "deletions": 0 if deleted == "-" else int(deleted or 0),
                "binary": added == "-",
            }
        )
    return files


def commit_patch(repo, sha, path):
    """单个文件的 diff 原文；过长截断。patch 实时取，不落库。

    合并提交同样要按第一父提交算，否则详情页会显示"这次合并没有改动"。
    """
    git = git_binary()
    parents = parent_shas(repo, sha)
    if parents:
        args = [
            git, "-C", str(repo), "diff", "--unified=3", "--no-color",
            parents[0], sha, "--", path,
        ]
    else:
        args = [
            git, "-C", str(repo), "show", "--format=", "--unified=3",
            "--no-color", sha, "--", path,
        ]
    result = _run(args, timeout=GIT_TIMEOUT)
    if result.returncode != 0:
        return ""
    text = result.stdout
    if len(text.encode("utf-8")) > MAX_FILE_PATCH_BYTES:
        text = text[:MAX_FILE_PATCH_BYTES] + "\n… 内容过长，已截断"
    return text


def range_files(repo, base_sha, head_sha):
    """两个提交之间的变更文件与增删行（评审变更集的统计口径）。

    关闭重命名识别：重命名会拆成「删除旧路径 + 新增新路径」，评审意见才能
    稳定挂在具体文件路径上。
    """
    git = git_binary()
    result = _run(
        [
            git, "-C", str(repo), "diff", "--numstat", "--no-renames",
            base_sha, head_sha,
        ],
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        raise ApiError(400, "GIT_DIFF_FAILED", "读取变更文件失败，请确认基线仍然存在")
    files = []
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added, deleted, path = parts[0].strip(), parts[1].strip(), parts[2].strip()
        files.append(
            {
                "path": path,
                "additions": 0 if added == "-" else int(added or 0),
                "deletions": 0 if deleted == "-" else int(deleted or 0),
                "binary": added == "-",
            }
        )
    return files


def range_patch(repo, base_sha, head_sha, path):
    """变更集里单个文件的 diff 原文；实时取，不落库，过长截断。"""
    git = git_binary()
    result = _run(
        [
            git, "-C", str(repo), "diff", "--unified=3", "--no-color",
            "--no-renames", base_sha, head_sha, "--", path,
        ],
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        return ""
    text = result.stdout
    if len(text.encode("utf-8")) > MAX_FILE_PATCH_BYTES:
        text = text[:MAX_FILE_PATCH_BYTES] + "\n… 内容过长，已截断"
    return text


def local_branches(repo):
    """镜像里各分支当前的 head，用于定时校准。"""
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/"],
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        return {}
    heads = {}
    for line in result.stdout.splitlines():
        parts = line.strip().split(" ")
        if len(parts) == 2:
            heads[parts[0]] = parts[1]
    return heads


def run_git(args, timeout=GIT_TIMEOUT):
    """对外的 git 执行入口（临时克隆等场景用）。"""
    return _run(args, timeout=timeout)


def _kick_remote_update(path):
    """后台拉一次远程；读接口不等待，页面先用本地镜像。"""
    key = str(path)
    with _FETCH_LOCK:
        if key in _FETCHING:
            return
        _FETCHING.add(key)

    def worker():
        try:
            _fetch_mirror(path, timeout=READ_FETCH_TIMEOUT, attempts=2)
        except (ApiError, OSError):
            pass
        finally:
            with _FETCH_LOCK:
                _FETCHING.discard(key)

    threading.Thread(target=worker, daemon=True).start()


def mirror_if_ready(project, block=False):
    """读接口用的镜像入口：默认立即返回本地镜像，远程拉取放后台。

    - block=False（默认）：有本地镜像就直接用，最多每 60 秒在后台拉一次远程；
      页面不被网络阻塞，先用现有提交树出数据。
    - block=True：显式创建/刷新变更集时使用，等远程同步完再算 diff。
    - 镜像不存在时才同步克隆；克隆失败返回 None，调用方回退到库里快照。
    """
    path = mirror_path(project)
    key = str(path)
    if _mirror_ready(path):
        if block:
            try:
                _fetch_mirror(path, timeout=READ_FETCH_TIMEOUT, attempts=2)
            except (ApiError, OSError):
                pass
            _LAST_FETCH[key] = time.time()
            return path
        now = time.time()
        last = _LAST_FETCH.get(key, 0)
        if now - last < READ_FETCH_INTERVAL:
            return path
        _LAST_FETCH[key] = now
        _kick_remote_update(path)
        return path
    try:
        repo = ensure_mirror(project)
        _LAST_FETCH[key] = time.time()
        return repo
    except ApiError:
        return None


def rev_parse(repo, ref):
    """解析 ref 对应的提交 sha；解析不到返回空串。"""
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "rev-parse", "--verify", f"{ref}^{{commit}}"],
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        return ""
    return result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""


def commit_exists(repo, sha):
    """校验一个 sha 是否是该仓库里的提交（手动指定基线时用）。"""
    if not sha or not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
        return False
    return bool(rev_parse(repo, sha))


def list_shas(repo, spec):
    """某个范围内的全部提交 sha（只要有拓扑，不取作者时间等明细）。"""
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "rev-list", spec], timeout=GIT_TIMEOUT
    )
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def rev_list(repo, spec, exclude=None):
    """一个 rev-list 调用；exclude 非空时追加 --not <ref>，避免拉基线全史。"""
    git = git_binary()
    args = [git, "-C", str(repo), "rev-list", spec]
    if exclude:
        args += ["--not", exclude]
    result = _run(args, timeout=GIT_TIMEOUT)
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def log_stats(repo, ref, limit=50):
    """一次 git log 拿多条提交的增删与文件数。

    原来逐条 `commit_stat` 是 2 次子进程/条（parent + diff），50 条要 100 次，
    提交树因此要等好几秒；这里合成 1 次。合并提交没有 numstat，由调用方补算。
    """
    git = git_binary()
    result = _run(
        [
            git, "-C", str(repo), "log", f"-n{max(1, int(limit))}",
            "--numstat", "--format=%x01%H", ref,
        ],
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        return {}
    stats = {}
    current = None
    for raw in result.stdout.splitlines():
        if raw.startswith("\x01"):
            current = raw[1:].strip()
            stats[current] = {"additions": 0, "deletions": 0, "files_changed": 0}
            continue
        if not current or not raw.strip():
            continue
        parts = raw.split("\t")
        if len(parts) < 3:
            continue
        row = stats[current]
        if parts[0].isdigit():
            row["additions"] += int(parts[0])
        if parts[1].isdigit():
            row["deletions"] += int(parts[1])
        row["files_changed"] += 1
    return stats


def cherry_status(repo, upstream, head):
    """按 patch 等价性判断 head 上哪些提交已经合进 upstream。

    rebase / squash 合并后 SHA 会变，`merge-base..branch` 仍会把这些提交算成
    「领先」；`git cherry` 按 patch-id 对比，`-` 表示上游已有等价改动。
    返回 {sha: True(已合入)}，查不到的按未合入处理。
    """
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "cherry", upstream, head], timeout=GIT_TIMEOUT
    )
    if result.returncode != 0:
        return {}
    status = {}
    for line in result.stdout.splitlines():
        line = line.strip()
        if len(line) < 42:
            continue
        sign, sha = line[0], line[2:].strip()
        status[sha] = sign == "-"
    return status


def merge_progress(repo, base_branch, head_sha, fork_point_sha=""):
    """返回 (已合入提交数, 未合入提交数, 是否全部合入)。

    先看 head 是否已是基线的祖先（普通 merge / fast-forward），再按 patch-id
    识别 rebase / squash 后的等价提交。head 等于迁出点视为没有待合入内容。
    """
    if not head_sha:
        return 0, 0, False
    if fork_point_sha and head_sha == fork_point_sha:
        return 0, 0, True
    git = git_binary()
    result = _run(
        [
            git, "-C", str(repo), "merge-base", "--is-ancestor",
            head_sha, base_branch,
        ],
        timeout=GIT_TIMEOUT,
    )
    if result.returncode == 0:
        return 1, 0, True
    status = cherry_status(repo, base_branch, head_sha)
    merged = sum(1 for value in status.values() if value)
    pending = sum(1 for value in status.values() if not value)
    if not status:
        return 0, 0, False
    return merged, pending, pending == 0


def show_file(repo, ref, path, start=1, end=None, max_lines=200):
    """读某个 ref 下的文件片段（只读，不 checkout、不写工作区）。

    AI 评审要看 diff 之外的上下文（例如 view 头部的权限装饰器），
    这块能力只能按需读，不能整文件塞进上下文。
    """
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "show", f"{ref}:{path}"], timeout=GIT_TIMEOUT
    )
    if result.returncode != 0:
        return None
    lines = result.stdout.splitlines()
    total = len(lines)
    start = max(1, int(start or 1))
    stop = total if end is None else min(total, int(end))
    stop = min(stop, start - 1 + max_lines)
    if start > total:
        return {
            "path": path,
            "ref": ref,
            "total_lines": total,
            "start": start,
            "end": start,
            "text": "",
            "truncated": False,
        }
    return {
        "path": path,
        "ref": ref,
        "total_lines": total,
        "start": start,
        "end": stop,
        "text": "\n".join(lines[start - 1:stop]),
        "truncated": stop < total,
    }


def grep(repo, ref, pattern, glob=None, limit=50):
    """在某个 ref 的代码里按扩展正则搜索（只读）。

    冗余判断（仓内是否已有同类实现）和越权判断（是否已有按 team 过滤的
    写法）都依赖它，所以结果必须带行号。
    """
    git = git_binary()
    args = [
        git, "-C", str(repo), "grep", "-n", "-I", "--no-color",
        "-E", "-e", pattern, ref,
    ]
    if glob:
        args += ["--", glob]
    result = _run(args, timeout=GIT_TIMEOUT)
    if result.returncode not in (0, 1):
        return []
    prefix = f"{ref}:"
    rows = []
    for raw in result.stdout.splitlines()[:limit]:
        line = raw[len(prefix):] if raw.startswith(prefix) else raw
        parts = line.split(":", 2)
        if len(parts) < 3:
            continue
        path, line_no, text = parts
        try:
            line_no = int(line_no)
        except ValueError:
            continue
        rows.append({"path": path, "line_no": line_no, "text": text[:300]})
    return rows


def is_ancestor(repo, ancestor, descendant):
    """ancestor 是否为 descendant 的祖先提交（用于判断增量窗口是否可用）。"""
    if not ancestor or not descendant:
        return False
    result = _run(
        [
            git_binary(), "-C", str(repo), "merge-base", "--is-ancestor",
            ancestor, descendant,
        ],
        timeout=GIT_TIMEOUT,
    )
    return result.returncode == 0


def blame_line(repo, ref, path, line_no):
    """某一行在 ref 上由哪个提交引入，用于把意见归属到 commit。"""
    if not path or not line_no:
        return ""
    git = git_binary()
    result = _run(
        [
            git, "-C", str(repo), "blame", "-L", f"{line_no},{line_no}",
            "--porcelain", ref, "--", path,
        ],
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        return ""
    first = result.stdout.splitlines()[0] if result.stdout else ""
    sha = first.split(" ", 1)[0].strip()
    return sha if len(sha) >= 7 else ""


def recent_commits(repo, ref, limit=50, path=None):
    """最近 N 条提交（含父提交列表），用于创建项目时预览主干。

    path 非空时只看该文件的提交历史（AI 评审判断"是否同一处反复返工"）。
    """
    git = git_binary()
    args = [
        git, "-C", str(repo), "log", "--reverse", f"--max-count={limit}",
        "--date=iso-strict",
        "--format=%H%x1f%P%x1f%an%x1f%aI%x1f%s%x1f%b%x1e",
        ref,
    ]
    if path:
        args += ["--", path]
    result = _run(args, timeout=GIT_TIMEOUT)
    if result.returncode != 0:
        raise ApiError(400, "GIT_LOG_FAILED", f"读取 {ref} 的提交失败")
    rows = []
    for block in result.stdout.split("\x1e"):
        block = block.strip("\n")
        if not block.strip():
            continue
        parts = block.split("\x1f")
        if len(parts) < 5:
            continue
        rows.append(
            {
                "sha": parts[0].strip(),
                "parents": [item for item in parts[1].split() if item],
                "author": parts[2].strip()[:64],
                "committed_at": parts[3].strip(),
                "title": parts[4].strip()[:255],
                "message": parts[5].strip() if len(parts) > 5 else "",
            }
        )
    return rows
