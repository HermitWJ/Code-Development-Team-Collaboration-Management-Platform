"""代码工程域的接口。

三类接口：
1. 读接口（需登录 + 是团队成员）：分支列表、分支提交树、commit 变更详情；
2. 管理接口（需团队管理者）：手动同步、仓库连通性检查、创建前预览；
3. 公开入口：GitHub / GitLab push webhook（无登录态，靠 token + 签名鉴权）。
"""

import hashlib
import hmac
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from django.core.cache import cache
from rest_framework.views import APIView

from apps.code import git_ops
from apps.code.models import CodeBranch
from apps.code.serializers import CodeBranchSerializer
from apps.code.sync_service import enqueue_branch_sync, sync_branch, sync_project
from apps.common.exceptions import ApiError
from apps.common.mixins import TeamContextMixin
from apps.common.permissions import IsTeamMember
from apps.stories.models import BranchCommit, Project, Story
from apps.teams.models import TeamMember
from apps.teams.serializers import validate_repo_url

MANAGER_ROLES = {TeamMember.ROLE_OWNER, TeamMember.ROLE_ADMIN}
GRAPH_NODE_LIMIT = 500
# 基线树只给最近 N 条现算统计：每条一次 git 调用，全量算会让接口变慢
GRAPH_BASE_STATS_LIMIT = 30
# 提交树读接口的短缓存（秒）：够挡住连续刷新，又不至于看到过期数据
GRAPH_CACHE_SECONDS = 15
PREVIEW_LIMIT = 50
# 自动同步节流：项目 id -> 上次自动同步时间戳（进程内即可，丢了最多多同步一次）
_AUTO_SYNC_AT = {}


def get_project(team, project_id):
    if not project_id:
        raise ApiError(400, "INVALID_PARAM", "请指定项目")
    project = Project.objects.filter(id=project_id, team=team).first()
    if project is None:
        raise ApiError(404, "PROJECT_NOT_FOUND", "项目不存在")
    return project


def verify_signature(request, body):
    """校验 webhook 签名；没有配置 secret 一律拒绝（失败即关闭）。"""
    secret = os.environ.get("GIT_WEBHOOK_SECRET", "")
    if not secret:
        return False
    github_signature = request.headers.get("X-Hub-Signature-256") or ""
    if github_signature:
        expected = "sha256=" + hmac.new(
            secret.encode("utf-8"), body, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, github_signature)
    gitlab_token = request.headers.get("X-Gitlab-Token") or ""
    if gitlab_token:
        return hmac.compare_digest(secret, gitlab_token)
    return False


class CodeBranchListView(TeamContextMixin, APIView):
    """分支列表：每条分支带迁出点、当前 head 与上次同步结果。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, _ = self.get_team_context(request)
        project = get_project(team, request.query_params.get("project_id"))
        rows = CodeBranch.objects.filter(project=project)
        return Response(
            {
                "results": CodeBranchSerializer(rows, many=True).data,
                "summary": {
                    "branches": rows.count(),
                    "commits": sum(row.commit_count for row in rows),
                    "pending": rows.filter(
                        last_sync_status=CodeBranch.STATUS_PENDING
                    ).count(),
                    "failed": rows.filter(
                        last_sync_status=CodeBranch.STATUS_FAILED
                    ).count(),
                },
            }
        )


def _has_stat(meta):
    """库里那条统计是否可信：全零说明当年同步时是合并提交，需要现算。"""
    return bool(meta.additions or meta.deletions or meta.files_changed)


class CodeGraphView(TeamContextMixin, APIView):
    """分支提交树：以镜像仓库的实时拓扑为准，默认为「分支 vs 基线」的实时迁出点。

    - 默认基线：git merge-base(基线分支, 开发分支)，主线上午合并了新改动时，
      这里会立刻按新基线裁剪，不再基于上次同步落库的旧迁出点；
    - 手动基线：传 base_sha 指定某个提交作为基线，用于「只看某次合并之后」的场景；
    - 镜像不可用时回退到库里的快照，并在响应里标 source=store。
    """

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, _ = self.get_team_context(request)
        project = get_project(team, request.query_params.get("project_id"))
        branch = (request.query_params.get("branch") or "").strip()
        base_branch = (
            request.query_params.get("base") or project.main_branch or "main"
        ).strip()
        manual_base = (request.query_params.get("base_sha") or "").strip()
        if not branch:
            raise ApiError(400, "INVALID_PARAM", "请指定分支")

        branch_row = CodeBranch.objects.filter(project=project, name=branch).first()
        stored_fork = branch_row.fork_point_sha if branch_row else ""

        repo = git_ops.mirror_if_ready(project)
        # 分支不在镜像里（历史演示分支等）时按无仓库处理，回退到库里的快照
        head_marker = ""
        if repo is not None:
            head_marker = git_ops.rev_parse(repo, branch)
            if not head_marker:
                repo = None
        # 短缓存：key 带上 head，提交一变立刻失效
        cache_key = (
            f"graph:{project.id}:{branch}:{base_branch}:{manual_base}:{head_marker}"
        )
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)
        if repo is not None:
            live_fork = git_ops.merge_base(repo, base_branch, branch) or stored_fork
            source = "live"
            baseline_sha = live_fork
            if manual_base:
                if not git_ops.commit_exists(repo, manual_base):
                    raise ApiError(400, "INVALID_PARAM", "指定的基线提交不存在")
                baseline_sha = git_ops.rev_parse(repo, manual_base)
                source = "manual"

            rows = (
                git_ops.branch_commits(repo, baseline_sha, branch)
                if baseline_sha
                else []
            )
            # rebase/squash 合并后 SHA 会变，用 patch 等价性识别「已合入基线」的提交。
            # 注意 git cherry 只列出"不在上游"的提交，已在上游历史里的（普通 merge 或
            # 用旧基线看）不会出现，所以还要用基线自身的历史补一刀。
            merged_map = (
                git_ops.cherry_status(repo, base_branch, branch)
                if rows
                else {}
            )
            # git cherry 会列出「head 有、upstream 没有」的提交：
            # 出现在结果里且符号为 '-' = 已合入；根本不在结果里 = 已在基线历史中，同样算已合入
            pending_by_sha = None
            if rows and not merged_map:
                # cherry 不可用时退回一次范围查询，避免把全部提交判成已合入
                pending_by_sha = set(
                    git_ops.rev_list(
                        repo, f"{baseline_sha}..{branch}", exclude=base_branch
                    )
                )

            def _is_merged(sha):
                if pending_by_sha is not None:
                    return sha not in pending_by_sha
                if sha in merged_map:
                    return bool(merged_map[sha])
                return True
            head = git_ops.rev_parse(repo, branch) or (
                rows[-1]["sha"] if rows else ""
            )
            candidates = [
                {
                    "sha": row["sha"],
                    "short_sha": row["sha"][:8],
                    "title": row["title"],
                    "committed_at": row["committed_at"],
                }
                for row in git_ops.recent_commits(repo, base_branch, limit=30)
            ]
            stats = {
                row.sha: row
                for row in BranchCommit.objects.filter(
                    project=project,
                    branch_name=branch,
                    sha__in=[item["sha"] for item in rows],
                ).select_related("story")
            }
            # 还没同步进库、或库里统计为 0（历史合并提交）的：统计直接现算，
            # 避免整列显示 +0 / 0 个文件
            missing = [
                item["sha"]
                for item in rows
                if item["sha"] not in stats or not _has_stat(stats[item["sha"]])
            ][:120]
            # 缺统计的提交：一次 git log 全拿，合并提交再单独补算
            git_stats = (
                git_ops.log_stats(repo, branch, limit=max(1, len(rows)))
                if missing
                else {}
            )
            merge_rows = {
                item["sha"]: item for item in rows
            }
            for sha in missing:
                stat = git_stats.get(sha) or {}
                parents = (merge_rows.get(sha) or {}).get("parents") or []
                if not stat.get("files_changed") and len(parents) > 1:
                    git_stats[sha] = git_ops.commit_stat(repo, sha)
            nodes = []
            for row in rows[:GRAPH_NODE_LIMIT]:
                meta = stats.get(row["sha"])
                live_stat = git_stats.get(row["sha"]) or {}
                stored_ok = meta is not None and _has_stat(meta)
                nodes.append(
                    {
                        "sha": row["sha"],
                        "short_sha": row["sha"][:8],
                        "parents": row["parents"],
                        "title": row["title"],
                        "author": row["author"],
                        "committed_at": row["committed_at"],
                        "additions": (
                            meta.additions
                            if stored_ok
                            else live_stat.get("additions", 0)
                        ),
                        "deletions": (
                            meta.deletions
                            if stored_ok
                            else live_stat.get("deletions", 0)
                        ),
                        "files_changed": (
                            meta.files_changed
                            if stored_ok
                            else live_stat.get("files_changed", 0)
                        ),
                        "story_no": meta.story.story_no if meta and meta.story_id else "",
                        "story_id": meta.story_id if meta else 0,
                        "synced": meta is not None,
                        "merged": _is_merged(row["sha"]),
                        "refs": [branch],
                    }
                )
            baseline = {
                "sha": baseline_sha,
                "short_sha": baseline_sha[:8] if baseline_sha else "",
                "source": source,
                "live_fork_point": live_fork,
                "stored_fork_point": stored_fork,
                "outdated": bool(stored_fork and live_fork and stored_fork != live_fork),
                "pending_count": sum(
                    1 for row in rows if not _is_merged(row["sha"])
                ),
                "merged_count": sum(
                    1 for row in rows if _is_merged(row["sha"])
                ),
            }
            # 已合入基线的提交不属于"相对基线的提交"：直接从节点里移除，
            # 否则合并后列表还挂着 9 条"已合入"，看起来像没清空
            hidden_merged = sum(1 for node in nodes if node.get("merged"))
            nodes = [node for node in nodes if not node.get("merged")]
            baseline["hidden_merged"] = hidden_merged
            # 全部合入且基线前移时，把库里的迁出点也推进，避免快照/需求单继续用老基线
            if (
                branch_row
                and hidden_merged
                and baseline["pending_count"] == 0
                and live_fork
                and live_fork != stored_fork
            ):
                branch_row.fork_point_sha = live_fork
                branch_row.commit_count = 0
                branch_row.save(
                    update_fields=["fork_point_sha", "commit_count", "updated_at"]
                )

            # 右树与左树同源：都取同一个镜像里的最新基线提交，避免两边对不上
            base_rows = git_ops.recent_commits(repo, base_branch, limit=50)
            # 基线树也要带统计，否则整列显示 +0/0；只对最近 20 条现算，控制请求耗时
            # recent_commits 是"时间正序"（老→新），取最后 N 条才是最近的提交。
            # 统计用一次 git log --numstat 拿全，合并提交没有 numstat 再补算。
            recent_base = base_rows[-GRAPH_BASE_STATS_LIMIT:]
            base_stats = git_ops.log_stats(
                repo, base_branch, limit=GRAPH_BASE_STATS_LIMIT
            )
            for item in recent_base:
                stat = base_stats.get(item["sha"]) or {}
                if not stat.get("files_changed") and len(item.get("parents") or []) > 1:
                    base_stats[item["sha"]] = git_ops.commit_stat(
                        repo, item["sha"]
                    )
            base_nodes = [
                {
                    "sha": item["sha"],
                    "short_sha": item["sha"][:8],
                    "parents": item["parents"],
                    "title": item["title"],
                    "author": item["author"],
                    "committed_at": item["committed_at"],
                    "additions": base_stats.get(item["sha"], {}).get("additions", 0),
                    "deletions": base_stats.get(item["sha"], {}).get("deletions", 0),
                    "files_changed": base_stats.get(item["sha"], {}).get(
                        "files_changed", 0
                    ),
                    "refs": [base_branch],
                }
                for item in base_rows
            ]
            base_head = git_ops.rev_parse(repo, base_branch)
        else:
            # 镜像不可用：回退到库里上次同步的快照
            rows = list(
                BranchCommit.objects.filter(project=project, branch_name=branch)
                .select_related("story")
                .order_by("committed_at", "id")
            )
            nodes = [
                {
                    "sha": row.sha,
                    "short_sha": row.sha[:8],
                    "parents": row.parent_shas or [],
                    "title": row.title,
                    "author": row.author,
                    "committed_at": (
                        row.committed_at.isoformat() if row.committed_at else ""
                    ),
                    "additions": row.additions,
                    "deletions": row.deletions,
                    "files_changed": row.files_changed,
                    "story_no": row.story.story_no if row.story_id else "",
                    "story_id": row.story_id or 0,
                    "synced": True,
                    "merged": False,
                    "refs": [branch],
                }
                for row in rows[:GRAPH_NODE_LIMIT]
            ]
            head = rows[-1].sha if rows else ""
            baseline = {
                "sha": stored_fork,
                "short_sha": stored_fork[:8] if stored_fork else "",
                "source": "store",
                "live_fork_point": "",
                "stored_fork_point": stored_fork,
                "outdated": False,
                "pending_count": len(rows),
                "merged_count": 0,
            }
            candidates = []
            base_nodes = []
            base_head = ""

        payload = {
            "branch": branch,
            "base_branch": base_branch,
            "baseline": baseline,
            "baseline_candidates": candidates,
            "base_nodes": base_nodes,
            "base_head": base_head,
            "fork_point": baseline["sha"],
            "head": head,
            "status": (
                branch_row.last_sync_status
                if branch_row
                else CodeBranch.STATUS_PENDING
            ),
            "synced_at": (
                branch_row.last_synced_at.isoformat()
                if branch_row and branch_row.last_synced_at
                else ""
            ),
            "nodes": nodes,
            "truncated": len(rows) > GRAPH_NODE_LIMIT,
        }
        # 读接口短缓存：提交树是 git 子进程 + 统计，重复打开不该每次重算
        cache.set(cache_key, payload, GRAPH_CACHE_SECONDS)
        return Response(payload)


class CodeStoryBranchView(TeamContextMixin, APIView):
    """需求单视角：每张需求单对应的开发分支、领先基线的实时提交数。

    先按「分支 vs 基线」算一次实时迁出点与提交集，再把提交按归属需求单聚合；
    基线实时计算，主线上新合并后这里立刻反映，不依赖上次同步落库的旧迁出点。
    """

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, _ = self.get_team_context(request)
        project = get_project(team, request.query_params.get("project_id"))
        base_branch = project.main_branch or "main"
        stories = list(
            Story.objects.filter(team=team, project=project, is_deleted=False)
        )
        bound = [story for story in stories if story.branch_name]
        branch_names = sorted({story.branch_name for story in bound})

        repo = git_ops.mirror_if_ready(project)
        branch_info = {}
        for name in branch_names:
            stored = CodeBranch.objects.filter(project=project, name=name).first()
            stored_fork = stored.fork_point_sha if stored else ""
            branch_ready = repo is not None and bool(git_ops.rev_parse(repo, name))
            if branch_ready:
                live_fork = git_ops.merge_base(repo, base_branch, name) or stored_fork
                shas = set(
                    git_ops.list_shas(repo, f"{live_fork}..{name}")
                    if live_fork
                    else []
                )
                # patch 等价性：已合入 main 的提交（rebase 后 SHA 变了也算）不计入「待合入」
                merged_map = (
                    git_ops.cherry_status(repo, base_branch, name)
                    if shas
                    else {}
                )
                pending_shas = {sha for sha in shas if not merged_map.get(sha)}
                ahead = len(pending_shas)
                merged_count = len(shas) - ahead
                head = git_ops.rev_parse(repo, name) or (
                    stored.head_sha if stored else ""
                )
                source = "live"
            else:
                live_fork = stored_fork
                ahead = stored.commit_count if stored else 0
                merged_count = 0
                head = stored.head_sha if stored else ""
                pending_shas = {
                    row.sha
                    for row in BranchCommit.objects.filter(
                        project=project, branch_name=name
                    )
                }
                source = "store"
            branch_info[name] = {
                "name": name,
                "base_branch": base_branch,
                "ahead_count": ahead,
                "merged_count": merged_count,
                "fork_point": live_fork,
                "fork_short_sha": live_fork[:8] if live_fork else "",
                "head_sha": head,
                "head_short_sha": head[:8] if head else "",
                "pending_shas": pending_shas,
                "source": source,
                "outdated": bool(
                    stored_fork and live_fork and stored_fork != live_fork
                ),
                "last_synced_at": (
                    stored.last_synced_at.isoformat()
                    if stored and stored.last_synced_at
                    else ""
                ),
                "status": stored.last_sync_status if stored else "pending",
            }

        story_rows = []
        for story in bound:
            info = branch_info.get(story.branch_name, {})
            pending_shas = info.get("pending_shas") or set()
            is_live = info.get("source") == "live"
            if is_live:
                commit_count = BranchCommit.objects.filter(
                    project=project,
                    branch_name=story.branch_name,
                    story=story,
                    sha__in=pending_shas,
                ).count()
                total_commit_count = BranchCommit.objects.filter(
                    project=project,
                    branch_name=story.branch_name,
                    story=story,
                ).count()
            else:
                commit_count = BranchCommit.objects.filter(
                    project=project,
                    branch_name=story.branch_name,
                    story=story,
                ).count()
                total_commit_count = commit_count
            story_rows.append(
                {
                    "id": story.id,
                    "story_no": story.story_no,
                    "title": story.title,
                    "status": story.status,
                    "type": story.type,
                    "branch_name": story.branch_name,
                    "base_branch": story.base_branch or base_branch,
                    "ahead_count": info.get("ahead_count", 0),
                    "merged_count": info.get("merged_count", 0),
                    "commit_count": commit_count,
                    "total_commit_count": total_commit_count,
                    "fork_short_sha": info.get("fork_short_sha", ""),
                    "outdated": info.get("outdated", False),
                    "source": info.get("source", "store"),
                }
            )

        branches = [
            {key: value for key, value in info.items() if key != "pending_shas"}
            for info in branch_info.values()
        ]
        return Response(
            {
                "base_branch": base_branch,
                "branches": branches,
                "stories": story_rows,
                "unbound_stories": [
                    {
                        "id": story.id,
                        "story_no": story.story_no,
                        "title": story.title,
                        "status": story.status,
                    }
                    for story in stories
                    if not story.branch_name
                ],
            }
        )


class CommitDiffView(TeamContextMixin, APIView):
    """commit 变更详情：文件列表与 diff 实时从镜像仓库取，不落库。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id, sha):
        team, _ = self.get_team_context(request)
        row = (
            BranchCommit.objects.filter(project__team=team, sha=sha)
            .select_related("project")
            .first()
        )
        if row is None:
            raise ApiError(404, "COMMIT_NOT_FOUND", "commit 不存在")
        repo = git_ops.mirror_if_ready(row.project)
        if repo is None:
            raise ApiError(400, "REPO_NOT_READY", "项目镜像仓库还不可用")
        files = git_ops.commit_files(repo, sha)
        for item in files:
            item["patch"] = (
                "" if item["binary"] else git_ops.commit_patch(repo, sha, item["path"])
            )
        return Response(
            {
                "sha": sha,
                "files": files,
                "binary_files": sum(1 for item in files if item["binary"]),
            }
        )


class CodeSyncNowView(TeamContextMixin, APIView):
    """手动立即同步：指定分支就同步一条，不指定就整个项目对齐一次。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id):
        team, _ = self.get_team_context(request, required_roles=MANAGER_ROLES)
        project = get_project(team, request.data.get("project_id"))
        branch = (request.data.get("branch_name") or "").strip()
        if not branch:
            result = sync_project(project, source="manual")
            return Response(result, status=201)
        result = sync_branch(project, branch, source="manual")
        return Response(result, status=201)


class CodeAutoSyncView(TeamContextMixin, APIView):
    """自动同步兜底：没有 webhook 时，进页面顺手把镜像拉一次并对齐基线。

    成员即可触发（只是只读拉取 + 缓存刷新，不改仓库）；同一项目 60 秒内重复
    进入不会反复同步，避免每次刷页面都跑一遍 git。
    """

    permission_classes = [IsAuthenticated, IsTeamMember]
    THROTTLE_SECONDS = 60

    def post(self, request, team_id):
        team, _ = self.get_team_context(request)
        project = get_project(team, request.data.get("project_id"))
        now = time.time()
        last = _AUTO_SYNC_AT.get(project.id, 0)
        if now - last < self.THROTTLE_SECONDS:
            return Response(
                {
                    "skipped": True,
                    "reason": "刚同步过",
                    "next_allowed_in": int(self.THROTTLE_SECONDS - (now - last)),
                }
            )
        _AUTO_SYNC_AT[project.id] = now
        try:
            result = sync_project(project, source="auto")
        except ApiError as exc:
            return Response({"skipped": True, "reason": exc.message}, status=200)
        return Response({**result, "skipped": False})


class RepoInspectView(TeamContextMixin, APIView):
    """创建项目前验证仓库连通性，并列出远端分支。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id):
        team, _ = self.get_team_context(request, required_roles=MANAGER_ROLES)
        url = (request.data.get("repo_url") or "").strip()
        if not url:
            raise ApiError(400, "INVALID_PARAM", "请填写仓库地址")
        validate_repo_url(url)
        branches = git_ops.remote_branches(url)
        return Response({"repo_url": url, "branches": branches})


class RepoPreviewView(TeamContextMixin, APIView):
    """预览目标分支最近的提交树（临时浅克隆，用完即删）。

    读接口：团队成员都能看（提交页右栏的基线树也走这里）；
    创建项目时的「检查仓库」才需要管理者权限（见 RepoInspectView）。
    """

    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id):
        team, _ = self.get_team_context(request)
        url = (request.data.get("repo_url") or "").strip()
        branch = (request.data.get("branch") or "main").strip()
        if not url:
            raise ApiError(400, "INVALID_PARAM", "请填写仓库地址")
        validate_repo_url(url)
        git_ops.validate_branch(branch)

        workdir = Path(tempfile.mkdtemp(prefix="collab-preview-"))
        try:
            git = git_ops.git_binary()
            result = git_ops.run_git(
                [
                    git, "clone", "--depth", "50", "--single-branch",
                    "--branch", branch, "--quiet", url, str(workdir),
                ],
                timeout=180,
            )
            if result.returncode != 0:
                raise ApiError(
                    400,
                    "REPO_UNREACHABLE",
                    f"仓库或分支不可达：{result.stderr.strip()[:180]}",
                )
            rows = git_ops.recent_commits(workdir, branch, limit=PREVIEW_LIMIT)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

        nodes = [
            {
                "sha": row["sha"],
                "short_sha": row["sha"][8:16],
                "parents": row["parents"],
                "title": row["title"],
                "author": row["author"],
                "committed_at": row["committed_at"],
            }
            for row in rows
        ]
        return Response({"branch": branch, "nodes": nodes})


@method_decorator(csrf_exempt, name="dispatch")
class GitWebhookView(APIView):
    """GitHub / GitLab push 事件入口。

    没有登录态：URL 里的 token 定位项目，签名校验负责鉴权；
    验签不过直接 401，不解析任何内容；只入队不执行，立刻返回 202，
    避免 GitHub 因超时重投同一个事件。
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request, token):
        project = Project.objects.filter(webhook_token=token).first()
        if project is None:
            raise ApiError(404, "WEBHOOK_NOT_FOUND", "webhook 不存在")
        body = request.body or b""
        if not verify_signature(request, body):
            return Response(
                {"code": "INVALID_SIGNATURE", "message": "签名校验失败"}, status=401
            )
        try:
            payload = json.loads(body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return Response(
                {"code": "INVALID_PAYLOAD", "message": "报文不是合法 JSON"}, status=400
            )
        event = (
            request.headers.get("X-GitHub-Event")
            or request.headers.get("X-Gitlab-Event")
            or ""
        )
        if event not in ("push", "Push Hook"):
            # 事件头缺失时按 payload 判断：有分支 ref 就按 push 处理
            ref = payload.get("ref") or ""
            branch = ref.split("refs/heads/")[-1] if "refs/heads/" in ref else ""
            if event or not branch:
                return Response({"accepted": True, "ignored": event}, status=202)
        if payload.get("deleted"):
            # 分支被删除：不需要同步，只记录已接收
            return Response({"accepted": True, "deleted": True}, status=202)
        ref = payload.get("ref") or ""
        branch = ref.split("refs/heads/")[-1] if "refs/heads/" in ref else ""
        if not branch:
            return Response({"accepted": True}, status=202)
        task = enqueue_branch_sync(
            project,
            branch,
            source="webhook",
            payload={"after": payload.get("after", "")},
        )
        return Response(
            {"accepted": True, "queued": branch, "task": task.id}, status=202
        )
