from django.urls import path

from . import views

# Prefixe /api/accounts/ : endpoints self-service du compte connecte
# (distinct de /api/admin/, reserve aux roles admin - voir admin_urls.py).
urlpatterns = [
    path('usage', views.UsageView.as_view()),
]
