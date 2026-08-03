from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/merge/', include('merge.urls')),
    path('api/watermark/', include('watermark.urls')),
]
