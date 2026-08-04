from django.urls import path
from . import views

urlpatterns = [
    path(
        'operations',
        views.CompressOperationCreateView.as_view(),
        name='compress-create',
    ),
    path(
        'operations/<uuid:pk>',
        views.CompressOperationDetailView.as_view(),
        name='compress-detail',
    ),
    path(
        'operations/<uuid:pk>/config',
        views.CompressOperationConfigView.as_view(),
        name='compress-config',
    ),
    path(
        'operations/<uuid:pk>/start',
        views.CompressOperationStartView.as_view(),
        name='compress-start',
    ),
    path(
        'operations/<uuid:pk>/view',
        views.CompressOperationViewFileView.as_view(),
        name='compress-view-file',
    ),
    path(
        'operations/<uuid:pk>/download',
        views.CompressOperationDownloadView.as_view(),
        name='compress-download',
    ),
]
