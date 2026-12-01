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
]
