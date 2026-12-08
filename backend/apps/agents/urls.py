from django.urls import path

from apps.agents.views import (
    AgentCatalogView,
    AgentDetailView,
    AgentInvocationListView,
    AgentListCreateView,
    AgentManifestView,
    AgentMetricsView,
    AgentPreviewView,
    AgentPublishView,
    AgentStarView,
    AgentVersionListView,
    CapabilityModuleDetailView,
    CapabilityModuleListCreateView,
    PromptTemplateDetailView,
    PromptTemplateListCreateView,
)

urlpatterns = [
    path("", AgentListCreateView.as_view(), name="agent-list"),
    # 配置面资产：提示词模板 / 能力模块 / MCP 目录（静态路径须在 <int:> 之前）
    path("catalog/", AgentCatalogView.as_view(), name="agent-catalog"),
    path(
        "prompt-templates/",
        PromptTemplateListCreateView.as_view(),
        name="prompt-template-list",
    ),
    path(
        "prompt-templates/<int:template_id>/",
        PromptTemplateDetailView.as_view(),
        name="prompt-template-detail",
    ),
    path(
        "modules/",
        CapabilityModuleListCreateView.as_view(),
        name="capability-module-list",
    ),
    path(
        "modules/<int:module_id>/",
        CapabilityModuleDetailView.as_view(),
        name="capability-module-detail",
    ),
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
    # 平台化：版本、manifest、度量、调用流水
    path(
        "<int:agent_id>/versions/",
        AgentVersionListView.as_view(),
        name="agent-versions",
    ),
    path(
        "<int:agent_id>/manifest/",
        AgentManifestView.as_view(),
        name="agent-manifest",
    ),
    path(
        "<int:agent_id>/metrics/",
        AgentMetricsView.as_view(),
        name="agent-metrics",
    ),
    path(
        "<int:agent_id>/invocations/",
        AgentInvocationListView.as_view(),
        name="agent-invocations",
    ),
    # 兼容旧调用：test 与 preview 同义
    path(
        "<int:agent_id>/test/",
        AgentPreviewView.as_view(),
        name="agent-test",
    ),
]
