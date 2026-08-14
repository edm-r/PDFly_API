from django.core.cache import cache
from rest_framework.views import APIView

from .models import AuditLog

# Seuil et fenetre de detection des tentatives repetees d'acces a un
# endpoint d'administration sans role suffisant (spec 7.10 : "journalisee
# comme tentative d'acces dans AuditLog au dela d'un certain seuil de
# repetition, protection contre le sondage systematique des endpoints
# d'administration"). Le cache Redis partage (deja utilise pour le
# throttling DRF, backend/settings.py) sert aussi de compteur ici.
_REPEATED_DENIAL_THRESHOLD = 5
_REPEATED_DENIAL_WINDOW_SECONDS = 300


def get_client_ip(request):
    return request.META.get('REMOTE_ADDR')


class AdminAPIView(APIView):
    """
    Base commune a tous les endpoints /api/admin/* (spec 7.10). Centralise
    - dans cette seule classe, pas dispersee par endpoint - la detection
    des tentatives d'acces repetees sans role suffisant, et fournit
    log_action() pour ecrire dans AuditLog (table en ecriture seule du
    point de vue applicatif, spec 5.15/8 : aucune vue de ce module ne
    doit jamais exposer de mise a jour ou de suppression sur AuditLog).
    """

    def permission_denied(self, request, message=None, code=None):
        self._record_denial(request)
        super().permission_denied(request, message=message, code=code)

    def _record_denial(self, request):
        actor = getattr(request, 'user', None)
        actor_id = getattr(actor, 'id', None) if actor else None
        ip = get_client_ip(request)
        cache_key = f'admin-denial:{actor_id or ip}:{request.path}'
        count = cache.get(cache_key, 0) + 1
        cache.set(cache_key, count, timeout=_REPEATED_DENIAL_WINDOW_SECONDS)
        if count >= _REPEATED_DENIAL_THRESHOLD:
            AuditLog.objects.create(
                actor_id=actor_id,
                action='admin.access_denied_repeated',
                target_type='endpoint',
                target_id=request.path,
                metadata={'attempts': count, 'method': request.method},
                ip_address=ip,
            )
            # Redemarre la fenetre : evite d'ecrire une nouvelle entree
            # a chaque tentative supplementaire une fois le seuil franchi.
            cache.delete(cache_key)

    def log_action(self, request, action, target_type=None, target_id=None,
                    metadata=None):
        actor = getattr(request, 'user', None)
        AuditLog.objects.create(
            actor_id=getattr(actor, 'id', None) if actor else None,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            metadata=metadata or {},
            ip_address=get_client_ip(request),
        )
