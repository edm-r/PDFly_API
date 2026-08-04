from django.urls import path
from . import views

urlpatterns = [
    path(
        'operations',
        views.ProtectOperationCreateView.as_view(),
        name='protect-create',
    ),
    path(
        'operations/<uuid:pk>',
        views.ProtectOperationDetailView.as_view(),
        name='protect-detail',
    ),
    path(
        'operations/<uuid:pk>/config',
        views.ProtectOperationConfigView.as_view(),
        name='protect-config',
    ),
    path(
        'operations/<uuid:pk>/start',
        views.ProtectOperationStartView.as_view(),
        name='protect-start',
    ),
    path(
        'operations/<uuid:pk>/view',
        views.ProtectOperationViewFileView.as_view(),
        name='protect-view-file',
    ),
    path(
        'operations/<uuid:pk>/download',
        views.ProtectOperationDownloadView.as_view(),
        name='protect-download',
    ),
]
