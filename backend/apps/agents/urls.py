from django.urls import path

from apps.agents.views import (
    AgentDetailView,
    AgentListCreateView,
    AgentPreviewView,
    AgentPublishView,
    AgentStarView,
)

urlpatterns = [
    path("", AgentListCreateView.as_view(), name="agent-list"),
    path("<int:agent_id>/", AgentDetailView.as_view(), name="agent-detail"),
    path(
        "<int:agent_id>/publish/<str:action>/",
        AgentPublishView.as_view(),
        name="agent-publish",
    ),
    path("<int:agent_id>/star/", AgentStarView.as_view(), name="agent-star"),
    path(
        "<int:agent_id>/preview/",
        AgentPreviewView.as_view(),
        name="agent-preview",
    ),
    # 兼容旧调用：test 与 preview 同义
    path(
        "<int:agent_id>/test/",
        AgentPreviewView.as_view(),
        name="agent-test",
    ),
]
