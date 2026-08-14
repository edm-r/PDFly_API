import base64
import datetime
import hashlib
import hmac
import urllib.parse

from django.conf import settings
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication

from .models import BetterAuthSession

# Seuil sous lequel on evite de reecrire last_seen_at : ce champ ne sert
# qu'a distinguer un compte actif d'un compte dormant (spec 5.12), une
# fraicheur de quelques minutes suffit largement. Sans ce seuil, chaque
# requete authentifiee - y compris le polling de statut d'operation
# toutes les 2 secondes (spec 3.4) - declencherait une ecriture, pour un
# gain de precision qui n'apporte rien a l'usage reel du champ.
_LAST_SEEN_UPDATE_THRESHOLD = datetime.timedelta(minutes=5)

# Nom du cookie de session Better Auth : "<prefixe>.session_token", avec
# un prefixe "__Secure-" ajoute automatiquement par Better Auth lorsque
# useSecureCookies est actif (HTTPS, donc en production). Reproduit ici
# a l'identique (frontend/node_modules/better-auth/dist/cookies/index.mjs)
# plutot que suppose, pour rester exact si Better Auth change son
# comportement par defaut dans une version future.
_COOKIE_BASE_NAME = 'better-auth.session_token'


def _cookie_name():
    # Mirroir exact de la decision cote Better Auth (createCookieGetter,
    # frontend/node_modules/better-auth/dist/cookies/index.mjs) : basee sur
    # le protocole de BETTER_AUTH_URL, pas sur DJANGO_DEBUG - les deux ne
    # coincident que par convention, jamais garanti (voir le commentaire de
    # BETTER_AUTH_URL dans settings.py).
    better_auth_url = getattr(settings, 'BETTER_AUTH_URL', '') or ''
    if better_auth_url:
        secure = better_auth_url.startswith('https://')
    else:
        # BETTER_AUTH_URL absent : repli sur DEBUG, jamais pire que le
        # comportement precedent, mais ne devrait pas arriver en
        # production (BETTER_AUTH_URL y est toujours defini cote Next.js).
        secure = not settings.DEBUG
    return f'__Secure-{_COOKIE_BASE_NAME}' if secure else _COOKIE_BASE_NAME


def _verify_and_extract_token(raw_cookie_value, secret):
    """
    Reproduit exactement l'algorithme de signature de Better Auth
    (frontend/node_modules/better-auth/node_modules/better-call/dist/crypto.mjs,
    fonction signCookieValue) : valeur = urlencode(f"{token}.{signature}"),
    signature = base64standard(HMAC-SHA256(secret_utf8, token_utf8)).
    Retourne le token si la signature est valide, sinon None - jamais
    d'exception, un cookie invalide ou absent doit se comporter comme
    une absence de session (mode anonyme), jamais comme une erreur.
    """
    if not raw_cookie_value or not secret:
        return None
    try:
        decoded = urllib.parse.unquote(raw_cookie_value)
        token, _, signature_b64 = decoded.rpartition('.')
        if not token:
            return None
        expected = base64.b64encode(
            hmac.new(
                secret.encode('utf-8'), token.encode('utf-8'), hashlib.sha256
            ).digest()
        ).decode('ascii')
        if not hmac.compare_digest(expected, signature_b64):
            return None
        return token
    except (  # pragma: no cover
        ValueError, UnicodeDecodeError, base64.binascii.Error
    ):
        # Defense en profondeur : aucune operation ci-dessus (unquote,
        # rpartition, encode utf-8, hmac sur des donnees deja
        # str/bytes) ne peut actuellement lever ces exceptions - conserve
        # volontairement pour echouer fermé (retour a l'anonymat) si une
        # evolution future de cette fonction introduit un chemin qui le
        # pourrait, plutot que de laisser une exception non capturee
        # remonter jusqu'a DRF.
        return None  # pragma: no cover


class BetterAuthSessionAuthentication(BaseAuthentication):
    """
    Resout la session Better Auth du cookie signe transmis par le
    navigateur, par lecture directe de la table "session" partagee sur
    la meme base Postgres (spec section 3.2 : lecture partagee plutot
    qu'introspection HTTP, choix retenu pour eviter un aller-retour
    reseau alors que les deux services partagent deja la connexion).

    Renvoie systematiquement None (jamais AuthenticationFailed) quel que
    soit le probleme rencontre - cookie absent, mal forme, signature
    invalide, session expiree ou introuvable : les huit modules de
    traitement PDF ne requierent jamais de session valide (spec section
    7), donc une session invalide ne doit jamais transformer une requete
    anonyme legitime en erreur d'authentification. Seules les
    permissions (accounts/permissions.py), appliquees explicitement par
    les vues qui le souhaitent (/api/admin/*), rejettent une requete
    faute de role suffisant.
    """

    def authenticate(self, request):
        raw_value = request.COOKIES.get(_cookie_name())
        if not raw_value:
            return None

        secret = getattr(settings, 'BETTER_AUTH_SECRET', None)
        token = _verify_and_extract_token(raw_value, secret)
        if not token:
            return None

        try:
            session = BetterAuthSession.objects.select_related('user').get(
                token=token, expires_at__gt=timezone.now()
            )
        except BetterAuthSession.DoesNotExist:
            return None

        user = session.user
        if user.banned:
            return None

        # spec 5.12 : last_seen_at "mis a jour a chaque requete
        # authentifiee, utilise par le tableau de bord Super Admin pour
        # distinguer un compte actif d'un compte dormant" - au sens de
        # "a chaque requete" fonctionnellement (l'utilisateur reste vu
        # comme actif), pas litteralement a chaque ecriture (voir le
        # seuil _LAST_SEEN_UPDATE_THRESHOLD ci-dessus).
        now = timezone.now()
        if (
            user.last_seen_at is None
            or now - user.last_seen_at > _LAST_SEEN_UPDATE_THRESHOLD
        ):
            user.last_seen_at = now
            user.save(update_fields=['last_seen_at'])

        return (user, session)
