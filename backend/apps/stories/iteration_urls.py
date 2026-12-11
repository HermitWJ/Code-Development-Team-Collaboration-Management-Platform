from django.urls import path

from apps.stories.views import IterationDetailView, IterationListCreateView

urlpatterns = [
    path("", IterationListCreateView.as_view(), name="iteration-list"),
    path(
        "<int:iteration_id>/",
        IterationDetailView.as_view(),
        name="iteration-detail",
    ),
]
