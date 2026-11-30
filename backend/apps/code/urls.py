from django.urls import path

from apps.code.views import (
    CodeBranchListView,
    CodeGraphView,
    CodeSyncNowView,
    CommitDiffView,
    RepoInspectView,
    RepoPreviewView,
)

urlpatterns = [
    path("branches/", CodeBranchListView.as_view(), name="code-branch-list"),
    path("graph/", CodeGraphView.as_view(), name="code-graph"),
    path("commits/<str:sha>/diff/", CommitDiffView.as_view(), name="code-commit-diff"),
    path("sync/", CodeSyncNowView.as_view(), name="code-sync-now"),
    path("projects/inspect/", RepoInspectView.as_view(), name="code-repo-inspect"),
    path("projects/preview/", RepoPreviewView.as_view(), name="code-repo-preview"),
]
