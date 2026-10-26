from django.conf import settings
from django.urls import path, include
from core.views import health

urlpatterns = [
    path('api/health/', health, name='health'),
    path('api/merge/', include('merge.urls')),
    path('api/watermark/', include('watermark.urls')),
    path('api/compress/', include('compress.urls')),
    path('api/split/', include('split.urls')),
    path('api/rotate/', include('rotate.urls')),
    path('api/protect/', include('protect.urls')),
    path('api/extract/', include('extract.urls')),
    path('api/metadata/', include('metadata.urls')),
]

# L'interface d'administration Django n'a aucun usage fonctionnel dans
# cette application (aucun compte utilisateur, aucune action metier n'y
# est exposee) : elle n'est montee qu'en developpement (DEBUG=true), pour
# une inspection manuelle occasionnelle de la base, et jamais exposee en
# production, ou elle ne serait qu'une surface d'attaque gratuite (page
# de connexion joignable publiquement sans aucun benefice).
if settings.DEBUG:
    from django.contrib import admin
    urlpatterns.append(path('admin/', admin.site.urls))
