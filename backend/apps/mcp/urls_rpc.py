from django.urls import path

from apps.mcp.views_rpc import McpRpcView

urlpatterns = [
    path(
        "story/",
        McpRpcView.as_view(server_key="story"),
        name="mcp-story",
    ),
    path(
        "review/",
        McpRpcView.as_view(server_key="review"),
        name="mcp-review",
    ),
    path(
        "delivery/",
        McpRpcView.as_view(server_key="delivery"),
        name="mcp-delivery",
    ),
]
