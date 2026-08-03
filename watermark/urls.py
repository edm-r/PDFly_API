from django.urls import path
from . import views

urlpatterns = [
    path(
        'operations',
        views.WatermarkOperationCreateView.as_view(),
        name='watermark-create',
    ),
    path(
        'operations/<uuid:pk>',
        views.WatermarkOperationDetailView.as_view(),
        name='watermark-detail',
    ),
    path(
        'operations/<uuid:pk>/config',
        views.WatermarkOperationConfigView.as_view(),
        name='watermark-config',
    ),
    path(
        'operations/<uuid:pk>/preview',
        views.WatermarkOperationPreviewView.as_view(),
        name='watermark-preview',
    ),
    path(
        'operations/<uuid:pk>/start',
        views.WatermarkOperationStartView.as_view(),
        name='watermark-start',
    ),
    path(
        'operations/<uuid:pk>/view',
        views.WatermarkOperationViewFileView.as_view(),
        name='watermark-view-file',
    ),
    path(
        'operations/<uuid:pk>/download',
        views.WatermarkOperationDownloadView.as_view(),
        name='watermark-download',
    ),
    path(
        'operations/<uuid:pk>/thumbnails/<uuid:file_id>',
        views.WatermarkThumbnailView.as_view(),
        name='watermark-thumbnail',
    ),
]
