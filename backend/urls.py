from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/merge/', include('merge.urls')),
    path('api/watermark/', include('watermark.urls')),
    path('api/compress/', include('compress.urls')),
    path('api/split/', include('split.urls')),
    path('api/rotate/', include('rotate.urls')),
    path('api/protect/', include('protect.urls')),
    path('api/extract/', include('extract.urls')),
]
