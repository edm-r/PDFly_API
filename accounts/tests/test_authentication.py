import base64
import hashlib
import hmac
import urllib.parse
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.authentication import (
    BetterAuthSessionAuthentication,
    _cookie_name,
)
from accounts.models import BetterAuthSession, BetterAuthUser

pytestmark = pytest.mark.django_db

SECRET = 'test-secret-shared-with-frontend'


def _make_signed_cookie(token, secret=SECRET):
    """
    Reproduit exactement l'algorithme cote Better Auth (voir le
    commentaire de accounts/authentication.py pour la reference
    source), pour signer un cookie de test sans dependre de Node/Better
    Auth lui meme.
    """
    signature = base64.b64encode(
        hmac.new(
            secret.encode('utf-8'), token.encode('utf-8'), hashlib.sha256
        ).digest()
    ).decode('ascii')
    return urllib.parse.quote(f'{token}.{signature}')


def _make_user(role='user', banned=False, last_seen_at=None):
    now = timezone.now()
    return BetterAuthUser.objects.create(
        id=str(uuid.uuid4()),
        name='Test User',
        email=f'{uuid.uuid4()}@example.com',
        email_verified=True,
        created_at=now,
        updated_at=now,
        role=role,
        banned=banned,
        last_seen_at=last_seen_at,
    )


def _make_session(user, token=None, expires_in=timedelta(days=1)):
    now = timezone.now()
    return BetterAuthSession.objects.create(
        id=str(uuid.uuid4()),
        token=token or str(uuid.uuid4()),
        expires_at=now + expires_in,
        created_at=now,
        updated_at=now,
        user=user,
    )


class FakeRequest:
    def __init__(self, cookies):
        self.COOKIES = cookies


@pytest.fixture(autouse=True)
def better_auth_secret(settings):
    settings.BETTER_AUTH_SECRET = SECRET
    # Cookie sans prefixe __Secure- (voir _cookie_name).
    settings.DEBUG = True


class TestBetterAuthSessionAuthentication:
    def test_no_cookie_returns_none(self):
        auth = BetterAuthSessionAuthentication()
        request = FakeRequest(cookies={})
        assert auth.authenticate(request) is None

    def test_missing_secret_setting_returns_none(self, settings):
        # BETTER_AUTH_SECRET absent (deploiement mal configure) : ne
        # doit jamais planter, seulement se rabattre sur le mode
        # anonyme (voir le commentaire de settings.py : aucun garde-fou
        # de demarrage ne bloque son absence, contrairement a
        # DJANGO_SECRET_KEY).
        settings.BETTER_AUTH_SECRET = None
        user = _make_user()
        session = _make_session(user)
        cookie = _make_signed_cookie(session.token)
        request = FakeRequest(cookies={_cookie_name(): cookie})

        auth = BetterAuthSessionAuthentication()
        assert auth.authenticate(request) is None

    def test_valid_session_resolves_user(self):
        user = _make_user(role='super_admin')
        session = _make_session(user)
        cookie = _make_signed_cookie(session.token)
        request = FakeRequest(cookies={_cookie_name(): cookie})

        result = BetterAuthSessionAuthentication().authenticate(request)

        assert result is not None
        resolved_user, resolved_session = result
        assert resolved_user.id == user.id
        assert resolved_user.role == 'super_admin'
        assert resolved_session.id == session.id

    def test_tampered_signature_returns_none(self):
        user = _make_user()
        session = _make_session(user)
        # Cookie signe avec un secret different de celui que Django
        # utilise : simule une valeur falsifiee ou signee par un autre
        # environnement.
        cookie = _make_signed_cookie(session.token, secret='wrong-secret')
        request = FakeRequest(cookies={_cookie_name(): cookie})

        auth = BetterAuthSessionAuthentication()
        assert auth.authenticate(request) is None

    def test_malformed_cookie_value_returns_none(self):
        request = FakeRequest(
            cookies={_cookie_name(): 'not-a-valid-signed-value'}
        )
        auth = BetterAuthSessionAuthentication()
        assert auth.authenticate(request) is None

    def test_unknown_token_returns_none(self):
        # Signature valide, mais aucune session en base ne correspond a
        # ce token (revoquee entretemps, ou jamais existante).
        cookie = _make_signed_cookie('token-that-does-not-exist-in-db')
        request = FakeRequest(cookies={_cookie_name(): cookie})
        auth = BetterAuthSessionAuthentication()
        assert auth.authenticate(request) is None

    def test_expired_session_returns_none(self):
        user = _make_user()
        session = _make_session(user, expires_in=timedelta(minutes=-5))
        cookie = _make_signed_cookie(session.token)
        request = FakeRequest(cookies={_cookie_name(): cookie})

        auth = BetterAuthSessionAuthentication()
        assert auth.authenticate(request) is None

    def test_banned_user_returns_none(self):
        user = _make_user(banned=True)
        session = _make_session(user)
        cookie = _make_signed_cookie(session.token)
        request = FakeRequest(cookies={_cookie_name(): cookie})

        auth = BetterAuthSessionAuthentication()
        assert auth.authenticate(request) is None

    def test_never_raises_on_any_invalid_input(self):
        # spec section 7 : les 8 modules de traitement PDF ne requierent
        # jamais de session valide - une session invalide ne doit donc
        # jamais provoquer d'echec d'authentification (401), seulement
        # un retour a l'anonymat. Verifie explicitement l'absence
        # d'exception, pas seulement la valeur de retour.
        bad_cookie_values = [
            '',
            '.',
            'no-dot-at-all',
            urllib.parse.quote('token.'),
            urllib.parse.quote('.signature-only'),
            '%%%invalid-encoding%%%',
        ]
        auth = BetterAuthSessionAuthentication()
        for value in bad_cookie_values:
            request = FakeRequest(cookies={_cookie_name(): value})
            assert auth.authenticate(request) is None

    def test_last_seen_at_updated_when_stale(self):
        stale = timezone.now() - timedelta(hours=1)
        user = _make_user(last_seen_at=stale)
        session = _make_session(user)
        cookie = _make_signed_cookie(session.token)
        request = FakeRequest(cookies={_cookie_name(): cookie})

        BetterAuthSessionAuthentication().authenticate(request)

        user.refresh_from_db()
        assert timezone.now() - user.last_seen_at < timedelta(seconds=10)

    def test_last_seen_at_not_rewritten_when_fresh(self):
        recent = timezone.now() - timedelta(seconds=30)
        user = _make_user(last_seen_at=recent)
        session = _make_session(user)
        cookie = _make_signed_cookie(session.token)
        request = FakeRequest(cookies={_cookie_name(): cookie})

        BetterAuthSessionAuthentication().authenticate(request)

        user.refresh_from_db()
        # Toujours (a peu de chose pres) la valeur d'origine : pas
        # d'ecriture declenchee sous le seuil (voir
        # _LAST_SEEN_UPDATE_THRESHOLD dans accounts/authentication.py).
        assert abs((user.last_seen_at - recent).total_seconds()) < 1

    def test_cookie_name_reflects_debug_setting(self, settings):
        settings.DEBUG = True
        assert _cookie_name() == 'better-auth.session_token'
        settings.DEBUG = False
        assert _cookie_name() == '__Secure-better-auth.session_token'
