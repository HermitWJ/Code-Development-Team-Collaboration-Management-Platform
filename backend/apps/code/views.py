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
from pathlib import Path

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.code import git_ops
from apps.code.models import CodeBranch
from apps.code.serializers import CodeBranchSerializer
from apps.code.sync_service import enqueue_branch_sync, sync_branch
from apps.common.exceptions import ApiError
from apps.common.mixins import TeamContextMixin
from apps.common.permissions import IsTeamMember
from apps.stories.models import BranchCommit, Project
from apps.teams.models import TeamMember
from apps.teams.serializers import validate_repo_url

MANAGER_ROLES = {TeamMember.ROLE_OWNER, TeamMember.ROLE_ADMIN}
GRAPH_NODE_LIMIT = 500
PREVIEW_LIMIT = 50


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


class CodeGraphView(TeamContextMixin, APIView):
    """分支提交树：返回节点与父提交关系，前端据此画树。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def get(self, request, team_id):
        team, _ = self.get_team_context(request)
        project = get_project(team, request.query_params.get("project_id"))
        branch = (request.query_params.get("branch") or "").strip()
        base = (request.query_params.get("base") or project.main_branch or "main").strip()
        if not branch:
            raise ApiError(400, "INVALID_PARAM", "请指定分支")
        rows = list(
            BranchCommit.objects.filter(project=project, branch_name=branch)
            .select_related("story")
            .order_by("committed_at", "id")
        )
        nodes = []
        for row in rows[:GRAPH_NODE_LIMIT]:
            nodes.append(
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
                    "refs": [branch],
                }
            )
        branch_row = CodeBranch.objects.filter(project=project, name=branch).first()
        return Response(
            {
                "branch": branch,
                "base_branch": base,
                "fork_point": branch_row.fork_point_sha if branch_row else "",
                "head": branch_row.head_sha if branch_row else "",
                "status": (
                    branch_row.last_sync_status if branch_row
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
        repo = git_ops.ensure_mirror(row.project)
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
    """手动立即同步一条分支，不等 worker。"""

    permission_classes = [IsAuthenticated, IsTeamMember]

    def post(self, request, team_id):
        team, _ = self.get_team_context(request, required_roles=MANAGER_ROLES)
        project = get_project(team, request.data.get("project_id"))
        branch = (request.data.get("branch_name") or "").strip()
        if not branch:
            raise ApiError(400, "INVALID_PARAM", "请指定分支")
        result = sync_branch(project, branch, source="manual")
        return Response(result, status=201)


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
