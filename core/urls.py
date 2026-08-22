from django.urls import path

from . import views

urlpatterns = [
    path(
        'operations/<uuid:pk>/claim',
        views.OperationClaimView.as_view(),
        name='operation-claim',
    ),
]
