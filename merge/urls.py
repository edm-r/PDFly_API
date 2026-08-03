from django.urls import path
from . import views

urlpatterns = [
    path(
        'operations',
        views.MergeOperationCreateView.as_view(),
        name='merge-create',
    ),
    path(
        'operations/<uuid:pk>',
        views.MergeOperationDetailView.as_view(),
        name='merge-detail',
    ),
    path(
        'operations/<uuid:pk>/files',
        views.MergeOperationAddFilesView.as_view(),
        name='merge-add-files',
    ),
    path(
        'operations/<uuid:pk>/order',
        views.MergeOperationOrderView.as_view(),
        name='merge-order',
    ),
    path(
        'operations/<uuid:pk>/start',
        views.MergeOperationStartView.as_view(),
        name='merge-start',
    ),
    path(
        'operations/<uuid:pk>/view',
        views.MergeOperationViewFileView.as_view(),
        name='merge-view-file',
    ),
    path(
        'operations/<uuid:pk>/download',
        views.MergeOperationDownloadView.as_view(),
        name='merge-download',
    ),
    path(
        'operations/<uuid:pk>/thumbnails/<uuid:file_id>',
        views.MergeThumbnailView.as_view(),
        name='merge-thumbnail',
    ),
]
