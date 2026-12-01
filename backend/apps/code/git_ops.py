"""Git 只读操作封装。

三条硬约束：
1. 永远用列表参数调用 subprocess，不经过 shell，仓库地址里的字符不会被展开；
2. 只跑白名单里的只读命令，不写回远程仓库；
3. 每次调用都有超时，坏仓库不会把 worker 线程拖死。
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

from django.conf import settings

from apps.common.exceptions import ApiError

GIT_TIMEOUT = 60
CLONE_TIMEOUT = 600
# 读接口里顺手做一次增量拉取的超时：拉不动就用本地镜像，不拖慢页面
READ_FETCH_TIMEOUT = 15
BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9._/\-]+$")
SHORTSTAT_FILES = re.compile(r"(\d+)\s+files? changed")
SHORTSTAT_INSERT = re.compile(r"(\d+)\s+insertions?\(")
SHORTSTAT_DELETE = re.compile(r"(\d+)\s+deletions?\(")
MAX_FILE_PATCH_BYTES = 60 * 1024


def git_binary():
    path = shutil.which("git")
    if not path:
        raise ApiError(400, "GIT_UNAVAILABLE", "服务器未安装 git")
    return path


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
        )
    except subprocess.TimeoutExpired:
        raise ApiError(400, "GIT_TIMEOUT", f"git 命令超时：{args[1] if len(args) > 1 else args[0]}")
    except OSError:
        raise ApiError(400, "GIT_FAILED", "无法执行 git 命令")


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


def ensure_mirror(project):
    """保证本地有一份镜像仓库；没有就克隆，已有就更新。"""
    url = clone_url_of(project)
    if not url:
        raise ApiError(400, "REPO_URL_MISSING", "项目未配置仓库地址")
    git = git_binary()
    path = mirror_path(project)
    if (path / "HEAD").exists():
        # 仓库地址变了，旧镜像里的提交已经对不上，直接作废重建
        current = _run(
            [git, "-C", str(path), "config", "--get", "remote.origin.url"]
        ).stdout.strip()
        if current != url:
            shutil.rmtree(path, ignore_errors=True)
    if not (path / "HEAD").exists():
        result = _run(
            [git, "clone", "--mirror", "--quiet", url, str(path)], timeout=CLONE_TIMEOUT
        )
        if result.returncode != 0:
            raise ApiError(
                400, "GIT_CLONE_FAILED", f"克隆仓库失败：{result.stderr.strip()[:180]}"
            )
        return path
    result = _run(
        [git, "-C", str(path), "remote", "update", "--prune"], timeout=CLONE_TIMEOUT
    )
    if result.returncode != 0:
        raise ApiError(
            400, "GIT_FETCH_FAILED", f"更新仓库失败：{result.stderr.strip()[:180]}"
        )
    return path


def remote_branches(url):
    """列出远端分支：创建项目时用来验证仓库地址是否可用。"""
    git = git_binary()
    result = _run([git, "ls-remote", "--heads", url], timeout=GIT_TIMEOUT)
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


def commit_stat(repo, sha):
    """单个 commit 的增删行数与变更文件数。"""
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "show", "--shortstat", "--format=", sha], timeout=GIT_TIMEOUT
    )
    stat = {"additions": 0, "deletions": 0, "files_changed": 0}
    if result.returncode != 0:
        return stat
    match = SHORTSTAT_FILES.search(result.stdout)
    if match:
        stat["files_changed"] = int(match.group(1))
    match = SHORTSTAT_INSERT.search(result.stdout)
    if match:
        stat["additions"] = int(match.group(1))
    match = SHORTSTAT_DELETE.search(result.stdout)
    if match:
        stat["deletions"] = int(match.group(1))
    return stat


def commit_files(repo, sha):
    """变更文件列表与每个文件的增删行。"""
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "show", "--numstat", "--format=", sha], timeout=GIT_TIMEOUT
    )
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
    """单个文件的 diff 原文；过长截断。patch 实时取，不落库。"""
    git = git_binary()
    result = _run(
        [
            git, "-C", str(repo), "show", "--format=", "--unified=3",
            "--no-color", sha, "--", path,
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


def mirror_if_ready(project):
    """读接口用的镜像入口：有镜像先增量拉一次，拉不动就用手上的版本。

    提交树与需求单视角都强调「基线实时」：主线上刚合并完，页面就该按新基线裁剪。
    所以这里会尝试一次 `remote update`（增量、失败即忽略），而不是等定时校准。
    镜像还不存在时才走克隆；克隆失败返回 None，调用方回退到库里的快照。
    """
    path = mirror_path(project)
    if (path / "HEAD").exists():
        git = git_binary()
        try:
            _run(
                [git, "-C", str(path), "remote", "update", "--prune"],
                timeout=READ_FETCH_TIMEOUT,
            )
        except ApiError:
            # 离线或网络慢：用现有镜像继续，不阻塞页面
            pass
        return path
    try:
        return ensure_mirror(project)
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


def count_commits(repo, spec):
    """某个范围（如 base..branch）的提交条数。"""
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "rev-list", "--count", spec], timeout=GIT_TIMEOUT
    )
    if result.returncode != 0:
        return 0
    try:
        return int(result.stdout.strip() or 0)
    except ValueError:
        return 0


def list_shas(repo, spec):
    """某个范围内的全部提交 sha（只要有拓扑，不取作者时间等明细）。"""
    git = git_binary()
    result = _run(
        [git, "-C", str(repo), "rev-list", spec], timeout=GIT_TIMEOUT
    )
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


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


def recent_commits(repo, ref, limit=50):
    """最近 N 条提交（含父提交列表），用于创建项目时预览主干。"""
    git = git_binary()
    result = _run(
        [
            git, "-C", str(repo), "log", "--reverse", f"--max-count={limit}",
            "--date=iso-strict",
            "--format=%H%x1f%P%x1f%an%x1f%aI%x1f%s%x1f%b%x1e",
            ref,
        ],
        timeout=GIT_TIMEOUT,
    )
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
