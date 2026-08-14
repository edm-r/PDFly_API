from django.urls import path

from . import admin_views

# Prefixe /api/admin/ (spec section 7.10). Chaque vue applique elle-meme
# sa permission requise (accounts/permissions.py) : aucune route ici ne
# se contente d'exiger une session valide, conformement a l'exigence de
# la spec section 8 sur la matrice role/permission.
urlpatterns = [
    path('dashboard', admin_views.AdminDashboardView.as_view()),
    path('users', admin_views.AdminUserListView.as_view()),
    path(
        'users/<str:user_id>',
        admin_views.AdminUserDetailView.as_view(),
    ),
    path(
        'users/<str:user_id>/role',
        admin_views.AdminUserRoleView.as_view(),
    ),
    path(
        'users/<str:user_id>/revoke-sessions',
        admin_views.AdminUserRevokeSessionsView.as_view(),
    ),
    path(
        'users/<str:user_id>/impersonate',
        admin_views.AdminUserImpersonateView.as_view(),
    ),
    path(
        'analytics/overview',
        admin_views.AdminAnalyticsOverviewView.as_view(),
    ),
    path('analytics/map', admin_views.AdminAnalyticsMapView.as_view()),
    path(
        'analytics/features',
        admin_views.AdminAnalyticsFeaturesView.as_view(),
    ),
    path('security-logs', admin_views.AdminSecurityLogsView.as_view()),
]
