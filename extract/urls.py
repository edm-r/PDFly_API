from django.urls import path
from . import views

urlpatterns = [
    path(
        'operations',
        views.ExtractOperationCreateView.as_view(),
        name='extract-create',
    ),
    path(
        'operations/<uuid:pk>',
        views.ExtractOperationDetailView.as_view(),
        name='extract-detail',
    ),
    path(
        'operations/<uuid:pk>/config',
        views.ExtractOperationConfigView.as_view(),
        name='extract-config',
    ),
    path(
        'operations/<uuid:pk>/start',
        views.ExtractOperationStartView.as_view(),
        name='extract-start',
    ),
    path(
        'operations/<uuid:pk>/view',
        views.ExtractOperationViewFileView.as_view(),
        name='extract-view-file',
    ),
    path(
        'operations/<uuid:pk>/outputs/<uuid:output_id>/view',
        views.ExtractOutputViewFileView.as_view(),
        name='extract-output-view',
    ),
    path(
        'operations/<uuid:pk>/outputs/<uuid:output_id>/download',
        views.ExtractOutputDownloadView.as_view(),
        name='extract-output-download',
    ),
    path(
        'operations/<uuid:pk>/download',
        views.ExtractOperationDownloadView.as_view(),
        name='extract-download',
    ),
]
