from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from .models import Subscription

# Large marge au-dela d'un mois calendaire (jusqu'a 31 jours) : la cle
# expire naturellement via le cache plutot que par une tache de purge
# dediee, la periode etant deja encodee dans la cle elle-meme
# (quota:operations:<identite>:<AAAA-MM>).
QUOTA_CACHE_TIMEOUT = 40 * 24 * 60 * 60


def get_plan(user):
    """
    Palier effectif pour le controle de quota (spec 15.1). Un
    utilisateur anonyme (`AnonymousUser`, cf. BetterAuthSessionAuthentication)
    n'a pas d'attribut `subscription_plan` : Free par defaut, coherent
    avec le fait qu'un compte anonyme ne peut de toute facon jamais
    depasser les droits d'un compte Free (le telechargement lui-meme
    requiert deja un compte, Phase 12). Pour un utilisateur connecte,
    `subscription_plan` (accounts/models.py, BetterAuthUser) reste
    l'unique source de verite - jamais reevaluee ici, pour ne jamais
    diverger de la logique deja utilisee ailleurs (ex. tableau de bord).
    """
    return getattr(user, 'subscription_plan', Subscription.PLAN_FREE)


def get_max_file_size(request):
    """Taille de fichier max applicable a la requete courante, selon le
    palier de son auteur (spec 15.1 : "taille maximale de fichier" parmi
    les quotas differencies)."""
    if get_plan(getattr(request, 'user', None)) == Subscription.PLAN_PRO:
        return getattr(settings, 'PDFLY_PRO_MAX_FILE_SIZE', 50 * 1024 * 1024)
    return getattr(settings, 'PDFLY_FREE_MAX_FILE_SIZE', 20 * 1024 * 1024)


def _quota_identity(request):
    """
    Identite utilisee pour compter les operations du mois : le compte
    pour un utilisateur connecte, sinon son adresse IP (meme source que
    AnonRateThrottle de DRF - une adresse partagee, ex. reseau
    d'entreprise, peut sous-compter des utilisateurs distincts, mais un
    controle anti-abus n'a pas besoin d'une identification fiable, a la
    difference de l'authentification elle-meme).
    """
    user = getattr(request, 'user', None)
    if user is not None and user.is_authenticated:
        return f'user:{user.pk}'
    return f"ip:{request.META.get('REMOTE_ADDR', 'unknown')}"


def _quota_cache_key(request):
    period = timezone.now().strftime('%Y-%m')
    return f'quota:operations:{_quota_identity(request)}:{period}'


def check_operation_quota(request):
    """
    Verifie le quota mensuel d'operations reellement *demarrees* (spec
    15.1 : "nombre d'operations par mois") avant de declencher la tache
    Celery correspondante - a appeler en tete de chaque vue /start des 8
    modules, jamais a la creation (une operation creee puis abandonnee
    avant lancement ne doit jamais consommer de quota). Retourne une
    Response d'erreur (429) si le quota Free est atteint, sinon None.
    Le palier Pro n'a aucune limite.
    """
    if get_plan(getattr(request, 'user', None)) == Subscription.PLAN_PRO:
        return None

    limit = getattr(settings, 'PDFLY_FREE_MONTHLY_OPERATIONS', 10)
    count = cache.get(_quota_cache_key(request), 0)
    if count >= limit:
        return Response(
            {
                'error': (
                    f'Quota mensuel atteint ({limit} operations/mois pour '
                    f'le palier Free). Passez au palier Pro pour un usage '
                    f'illimite, ou reessayez le mois prochain.'
                ),
                'code': 'quota_exceeded',
            },
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    return None


def increment_operation_quota(request):
    """
    A appeler juste apres le declenchement reussi de la tache Celery
    dans chaque vue /start (jamais avant, pour ne jamais compter une
    operation dont le lancement a finalement echoue). No-op pour le
    palier Pro, qui n'est jamais compte.

    `cache.incr` leve ValueError si la cle n'existe pas encore (premiere
    operation du mois pour cette identite) - comportement documente de
    l'API cache de Django, gere ici plutot que contourne par un
    get-puis-set qui introduirait la meme fenetre de competition sans
    la rendre plus explicite. Legere condition de concurrence possible
    entre deux tout premiers appels simultanes (get puis incr non
    atomiques) : acceptable pour un controle anti-abus, pas une
    limite de facturation strictement exacte.
    """
    if get_plan(getattr(request, 'user', None)) == Subscription.PLAN_PRO:
        return
    key = _quota_cache_key(request)
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=QUOTA_CACHE_TIMEOUT)


def get_quota_status(request):
    """Etat du quota pour la requete courante, utilise par
    GET /api/accounts/usage (accounts/views.py) pour l'affichage cote
    frontend (page /account)."""
    plan = get_plan(getattr(request, 'user', None))
    max_file_size = get_max_file_size(request)
    if plan == Subscription.PLAN_PRO:
        return {
            'plan': plan,
            'monthly_limit': None,
            'monthly_used': None,
            'max_file_size': max_file_size,
        }
    limit = getattr(settings, 'PDFLY_FREE_MONTHLY_OPERATIONS', 10)
    used = cache.get(_quota_cache_key(request), 0)
    return {
        'plan': plan,
        'monthly_limit': limit,
        'monthly_used': min(used, limit),
        'max_file_size': max_file_size,
    }
