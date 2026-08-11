from django.urls import path
from . import views

urlpatterns = [
    path(
        'operations',
        views.MetadataOperationCreateView.as_view(),
        name='metadata-create',
    ),
    path(
        'operations/<uuid:pk>',
        views.MetadataOperationDetailView.as_view(),
        name='metadata-detail',
    ),
    path(
        'operations/<uuid:pk>/config',
        views.MetadataOperationConfigView.as_view(),
        name='metadata-config',
    ),
    path(
        'operations/<uuid:pk>/start',
        views.MetadataOperationStartView.as_view(),
        name='metadata-start',
    ),
    path(
        'operations/<uuid:pk>/view',
        views.MetadataOperationViewFileView.as_view(),
        name='metadata-view-file',
    ),
    path(
        'operations/<uuid:pk>/download',
        views.MetadataOperationDownloadView.as_view(),
        name='metadata-download',
    ),
]
