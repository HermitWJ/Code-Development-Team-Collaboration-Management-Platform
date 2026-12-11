from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

from apps.accounts.views import (
    PlatformTeamAdminKeyDetailView,
    PlatformTeamAdminKeyListCreateView,
    UserSearchView,
)
from apps.agents.views import McpEndpointView
from apps.code.views import GitWebhookView
from apps.stories.views import (
    BranchSyncView,
    CommitDetailView,
    CommitListView,
    ProjectDetailView,
    ProjectListCreateView,
)
from apps.teams.views import PlatformTeamListView, PlatformTeamOwnerView

urlpatterns = [
    path("api/v1/auth/", include("apps.accounts.urls")),
    path("api/v1/users/search/", UserSearchView.as_view(), name="user-search"),
    # stories 放在 teams 之前，避免子路由被 teams 的前缀吞掉
    path("api/v1/teams/<int:team_id>/stories/", include("apps.stories.urls")),
    # 迭代：左侧卡片列表 + 按负责人分组的迭代看板
    path(
        "api/v1/teams/<int:team_id>/iterations/",
        include("apps.stories.iteration_urls"),
    ),
    # 代码工程：项目仓库、commit 记录、分支同步
    path(
        "api/v1/teams/<int:team_id>/code/projects/",
        ProjectListCreateView.as_view(),
        name="project-list",
    ),
    path(
        "api/v1/teams/<int:team_id>/code/projects/<int:project_id>/",
        ProjectDetailView.as_view(),
        name="project-detail",
    ),
    path(
        "api/v1/teams/<int:team_id>/code/commits/",
        CommitListView.as_view(),
        name="commit-list",
    ),
    path(
        "api/v1/teams/<int:team_id>/code/commits/<str:sha>/",
        CommitDetailView.as_view(),
        name="commit-detail",
    ),
    path(
        "api/v1/teams/<int:team_id>/code/sync-branch/",
        BranchSyncView.as_view(),
        name="branch-sync",
    ),
    # 交付部署：流水线、部署记录、增量日志、回退
    path(
        "api/v1/teams/<int:team_id>/delivery/",
        include("apps.delivery.urls"),
    ),
    path("api/v1/teams/", include("apps.teams.urls")),
    # 平台超管：发放/作废团队管理员密钥（密钥不绑定团队，持有者注册后自建团队）
    path(
        "api/v1/platform/team-admin-keys/",
        PlatformTeamAdminKeyListCreateView.as_view(),
        name="platform-team-admin-keys",
    ),
    path(
        "api/v1/platform/team-admin-keys/<int:key_id>/",
        PlatformTeamAdminKeyDetailView.as_view(),
        name="platform-team-admin-key-detail",
    ),
    # 平台超管：团队概览与管理员转让
    path(
        "api/v1/platform/teams/",
        PlatformTeamListView.as_view(),
        name="platform-teams",
    ),
    path(
        "api/v1/platform/teams/<int:team_id>/owner/",
        PlatformTeamOwnerView.as_view(),
        name="platform-team-owner",
    ),
    # 站内通知：个人级，不按团队隔离
    path("api/v1/notifications/", include("apps.notifications.urls")),
    # 代码工程扩展：分支实体、提交树、变更详情、仓库检查
    path("api/v1/teams/<int:team_id>/code/", include("apps.code.urls")),
    # Agent 接入：团队自助配置模型凭据（密钥加密落库，接口只回显掩码）
    path("api/v1/teams/<int:team_id>/agents/", include("apps.agents.urls")),
    # 能力外接：团队侧能力目录、令牌签发与调用审计
    path(
        "api/v1/teams/<int:team_id>/mcp/",
        include("apps.mcp.urls_team"),
    ),
    # MCP 能力入口：个人访问令牌 + JSON-RPC（需求单 / 评审 / 部署）
    path("api/v1/mcp/", include("apps.mcp.urls_rpc")),
    # 兼容旧的内嵌评审运行时：仅接受短时会话令牌，待外部评审稳定后下线
    path(
        "api/v1/mcp/",
        McpEndpointView.as_view(),
        name="agent-mcp",
    ),
    # 公开入口：GitHub / GitLab push 事件（无登录态，靠 token + 签名鉴权）
    path(
        "api/v1/webhooks/git/<str:token>/",
        GitWebhookView.as_view(),
        name="git-webhook",
    ),
]

# 开发期由 Django 提供富文本上传的图片/视频；生产应由 Web 服务器托管 MEDIA_ROOT
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
