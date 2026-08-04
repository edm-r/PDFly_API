from django.urls import path
from . import views

urlpatterns = [
    path(
        'operations',
        views.SplitOperationCreateView.as_view(),
        name='split-create',
    ),
    path(
        'operations/<uuid:pk>',
        views.SplitOperationDetailView.as_view(),
        name='split-detail',
    ),
    path(
        'operations/<uuid:pk>/config',
        views.SplitOperationConfigView.as_view(),
        name='split-config',
    ),
    path(
        'operations/<uuid:pk>/start',
        views.SplitOperationStartView.as_view(),
        name='split-start',
    ),
    path(
        'operations/<uuid:pk>/files/<uuid:file_id>/original',
        views.SplitOriginalFileView.as_view(),
        name='split-original-file',
    ),
    path(
        'operations/<uuid:pk>/outputs/<uuid:output_id>/view',
        views.SplitOutputViewFileView.as_view(),
        name='split-output-view',
    ),
    path(
        'operations/<uuid:pk>/outputs/<uuid:output_id>/download',
        views.SplitOutputDownloadView.as_view(),
        name='split-output-download',
    ),
    path(
        'operations/<uuid:pk>/download',
        views.SplitOperationDownloadView.as_view(),
        name='split-download',
    ),
]
