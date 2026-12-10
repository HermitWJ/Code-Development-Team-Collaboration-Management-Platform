from django.urls import path

from apps.mcp.views_team import (
    McpCatalogView,
    McpInvocationListView,
    McpTokenDetailView,
    McpTokenListCreateView,
)

urlpatterns = [
    path("catalog/", McpCatalogView.as_view(), name="mcp-catalog"),
    path("tokens/", McpTokenListCreateView.as_view(), name="mcp-token-list"),
    path(
        "tokens/<int:token_id>/",
        McpTokenDetailView.as_view(),
        name="mcp-token-detail",
    ),
    path(
        "invocations/",
        McpInvocationListView.as_view(),
        name="mcp-invocation-list",
    ),
]
