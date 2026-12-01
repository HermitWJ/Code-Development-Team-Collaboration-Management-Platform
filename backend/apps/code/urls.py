from django.urls import path

from apps.code.views import (
    CodeAutoSyncView,
    CodeBranchListView,
    CodeGraphView,
    CodeStoryBranchView,
    CodeSyncNowView,
    CommitDiffView,
    RepoInspectView,
    RepoPreviewView,
)
from apps.ai_review.views import ChangeSetAIReviewView
from apps.code.views_review import (
    ChangeSetCommentListCreateView,
    ChangeSetDetailView,
    ChangeSetDiffView,
    ChangeSetListCreateView,
    ChangeSetReviewCreateView,
    ChangeSetStateView,
    ReviewCommentDetailView,
    ReviewInboxView,
)

urlpatterns = [
    path("branches/", CodeBranchListView.as_view(), name="code-branch-list"),
    path("graph/", CodeGraphView.as_view(), name="code-graph"),
    path(
        "story-branches/",
        CodeStoryBranchView.as_view(),
        name="code-story-branches",
    ),
    path("commits/<str:sha>/diff/", CommitDiffView.as_view(), name="code-commit-diff"),
    path("sync/", CodeSyncNowView.as_view(), name="code-sync-now"),
    path("sync/auto/", CodeAutoSyncView.as_view(), name="code-sync-auto"),
    path("projects/inspect/", RepoInspectView.as_view(), name="code-repo-inspect"),
    path("projects/preview/", RepoPreviewView.as_view(), name="code-repo-preview"),
    # 评审域：变更集 / 评审轮次 / 行级意见 / 按文件 diff
    path(
        "change-sets/",
        ChangeSetListCreateView.as_view(),
        name="change-set-list",
    ),
    path(
        "review-inbox/",
        ReviewInboxView.as_view(),
        name="review-inbox",
    ),
    path(
        "change-sets/<int:change_set_id>/",
        ChangeSetDetailView.as_view(),
        name="change-set-detail",
    ),
    path(
        "change-sets/<int:change_set_id>/state/",
        ChangeSetStateView.as_view(),
        name="change-set-state",
    ),
    path(
        "change-sets/<int:change_set_id>/reviews/",
        ChangeSetReviewCreateView.as_view(),
        name="change-set-review",
    ),
    path(
        "change-sets/<int:change_set_id>/comments/",
        ChangeSetCommentListCreateView.as_view(),
        name="change-set-comment-list",
    ),
    path(
        "change-sets/<int:change_set_id>/comments/<int:comment_id>/",
        ReviewCommentDetailView.as_view(),
        name="change-set-comment-detail",
    ),
    path(
        "change-sets/<int:change_set_id>/diff/",
        ChangeSetDiffView.as_view(),
        name="change-set-diff",
    ),
    # AI 代码评审：触发一轮 / 读取最近结论与两个汇总面板
    path(
        "change-sets/<int:change_set_id>/ai-review/",
        ChangeSetAIReviewView.as_view(),
        name="change-set-ai-review",
    ),
]
