from django.urls import path
from . import views

urlpatterns = [
    path(
        'operations',
        views.RotateOperationCreateView.as_view(),
        name='rotate-create',
    ),
    path(
        'operations/<uuid:pk>',
        views.RotateOperationDetailView.as_view(),
        name='rotate-detail',
    ),
    path(
        'operations/<uuid:pk>/config',
        views.RotateOperationConfigView.as_view(),
        name='rotate-config',
    ),
    path(
        'operations/<uuid:pk>/start',
        views.RotateOperationStartView.as_view(),
        name='rotate-start',
    ),
    path(
        'operations/<uuid:pk>/files/<uuid:file_id>/original',
        views.RotateOriginalFileView.as_view(),
        name='rotate-original-file',
    ),
    path(
        'operations/<uuid:pk>/view',
        views.RotateOperationViewFileView.as_view(),
        name='rotate-view-file',
    ),
    path(
        'operations/<uuid:pk>/download',
        views.RotateOperationDownloadView.as_view(),
        name='rotate-download',
    ),
]
