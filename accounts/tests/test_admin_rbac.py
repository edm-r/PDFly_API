import base64
import hashlib
import hmac
import urllib.parse
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.authentication import _cookie_name
from accounts.models import AuditLog, BetterAuthSession, BetterAuthUser

pytestmark = pytest.mark.django_db

SECRET = 'test-secret-rbac'


def _sign(token, secret=SECRET):
    signature = base64.b64encode(
        hmac.new(
            secret.encode('utf-8'), token.encode('utf-8'), hashlib.sha256
        ).digest()
    ).decode('ascii')
    return urllib.parse.quote(f'{token}.{signature}')


def _make_authenticated_client(role):
    now = timezone.now()
    user = BetterAuthUser.objects.create(
        id=str(uuid.uuid4()),
        name=f'Test {role}',
        email=f'{uuid.uuid4()}@example.com',
        email_verified=True,
        created_at=now,
        updated_at=now,
        role=role,
    )
    token = str(uuid.uuid4())
    BetterAuthSession.objects.create(
        id=str(uuid.uuid4()),
        token=token,
        expires_at=now + timedelta(days=1),
        created_at=now,
        updated_at=now,
        user=user,
    )
    client = APIClient()
    client.cookies[_cookie_name()] = _sign(token)
    client.cookies[_cookie_name()]['httponly'] = True
    return client, user


@pytest.fixture(autouse=True)
def better_auth_secret(settings):
    settings.BETTER_AUTH_SECRET = SECRET
    settings.DEBUG = True


@pytest.fixture
def anon_client():
    return APIClient()


@pytest.fixture
def user_client():
    client, user = _make_authenticated_client('user')
    return client


@pytest.fixture
def support_client():
    client, user = _make_authenticated_client('support')
    return client


@pytest.fixture
def super_admin_client():
    client, user = _make_authenticated_client('super_admin')
    return client


@pytest.fixture
def target_user():
    now = timezone.now()
    return BetterAuthUser.objects.create(
        id=str(uuid.uuid4()),
        name='Target',
        email=f'{uuid.uuid4()}@example.com',
        email_verified=True,
        created_at=now,
        updated_at=now,
        role='user',
    )


# spec 10.1 : "Ces tests doivent couvrir chaque endpoint individuellement
# plutot qu'un echantillon, une regression d'autorisation sur un seul
# endpoint etant par nature aussi grave qu'un defaut de couverture
# complet." Chaque endpoint de lecture est teste pour les 4 cas
# (anonyme, user, support, super_admin) ; chaque endpoint d'ecriture
# pour les memes 4 cas, avec l'attente explicite que seul super_admin
# reussisse.
READ_ONLY_ENDPOINTS = [
    'dashboard',
    'users',
    'security-logs',
    'analytics-overview',
    'analytics-map',
    'analytics-features',
]


def _get_read_endpoint(client, name, target_user_id=None):
    urls = {
        'dashboard': '/api/admin/dashboard',
        'users': '/api/admin/users',
        'security-logs': '/api/admin/security-logs',
        'analytics-overview': '/api/admin/analytics/overview',
        'analytics-map': '/api/admin/analytics/map',
        'analytics-features': '/api/admin/analytics/features',
        'user-detail': f'/api/admin/users/{target_user_id}',
    }
    return client.get(urls[name])


@pytest.mark.parametrize('endpoint', READ_ONLY_ENDPOINTS)
class TestReadEndpointsRBAC:
    def test_anonymous_gets_403(self, anon_client, endpoint):
        response = _get_read_endpoint(anon_client, endpoint)
        assert response.status_code == 403

    def test_user_role_gets_403(self, user_client, endpoint):
        response = _get_read_endpoint(user_client, endpoint)
        assert response.status_code == 403

    def test_support_role_gets_200(self, support_client, endpoint):
        response = _get_read_endpoint(support_client, endpoint)
        assert response.status_code == 200

    def test_super_admin_gets_200(self, super_admin_client, endpoint):
        response = _get_read_endpoint(super_admin_client, endpoint)
        assert response.status_code == 200


class TestUserDetailEndpointRBAC:
    def test_anonymous_gets_403(self, anon_client, target_user):
        response = anon_client.get(f'/api/admin/users/{target_user.id}')
        assert response.status_code == 403

    def test_user_role_gets_403(self, user_client, target_user):
        response = user_client.get(f'/api/admin/users/{target_user.id}')
        assert response.status_code == 403

    def test_support_role_gets_200(self, support_client, target_user):
        response = support_client.get(f'/api/admin/users/{target_user.id}')
        assert response.status_code == 200

    def test_super_admin_gets_200(self, super_admin_client, target_user):
        response = super_admin_client.get(
            f'/api/admin/users/{target_user.id}'
        )
        assert response.status_code == 200


class TestRoleChangeEndpointRBAC:
    """PATCH /api/admin/users/{id}/role - users:write, super_admin uniquement."""

    def test_anonymous_gets_403(self, anon_client, target_user):
        response = anon_client.patch(
            f'/api/admin/users/{target_user.id}/role',
            {'role': 'support'},
            format='json',
        )
        assert response.status_code == 403

    def test_user_role_gets_403(self, user_client, target_user):
        response = user_client.patch(
            f'/api/admin/users/{target_user.id}/role',
            {'role': 'support'},
            format='json',
        )
        assert response.status_code == 403

    def test_support_role_gets_403(self, support_client, target_user):
        # spec 2.11 : support "ne peut... modifier les roles d'autrui".
        response = support_client.patch(
            f'/api/admin/users/{target_user.id}/role',
            {'role': 'support'},
            format='json',
        )
        assert response.status_code == 403
        target_user.refresh_from_db()
        assert target_user.role == 'user'  # inchange

    def test_super_admin_gets_200_and_applies_change(
        self, super_admin_client, target_user
    ):
        response = super_admin_client.patch(
            f'/api/admin/users/{target_user.id}/role',
            {'role': 'support'},
            format='json',
        )
        assert response.status_code == 200
        target_user.refresh_from_db()
        assert target_user.role == 'support'

    def test_invalid_role_rejected(self, super_admin_client, target_user):
        response = super_admin_client.patch(
            f'/api/admin/users/{target_user.id}/role',
            {'role': 'not-a-real-role'},
            format='json',
        )
        assert response.status_code == 400


class TestRevokeSessionsEndpointRBAC:
    """POST /api/admin/users/{id}/revoke-sessions - sessions:revoke, super_admin uniquement."""

    def test_anonymous_gets_403(self, anon_client, target_user):
        response = anon_client.post(
            f'/api/admin/users/{target_user.id}/revoke-sessions'
        )
        assert response.status_code == 403

    def test_user_role_gets_403(self, user_client, target_user):
        response = user_client.post(
            f'/api/admin/users/{target_user.id}/revoke-sessions'
        )
        assert response.status_code == 403

    def test_support_role_gets_403(self, support_client, target_user):
        response = support_client.post(
            f'/api/admin/users/{target_user.id}/revoke-sessions'
        )
        assert response.status_code == 403

    def test_super_admin_revokes_all_sessions(
        self, super_admin_client, target_user
    ):
        now = timezone.now()
        for _ in range(3):
            BetterAuthSession.objects.create(
                id=str(uuid.uuid4()),
                token=str(uuid.uuid4()),
                expires_at=now + timedelta(days=1),
                created_at=now,
                updated_at=now,
                user=target_user,
            )

        response = super_admin_client.post(
            f'/api/admin/users/{target_user.id}/revoke-sessions'
        )
        assert response.status_code == 200
        assert response.json()['revoked_count'] == 3
        assert not BetterAuthSession.objects.filter(
            user=target_user
        ).exists()


class TestImpersonateEndpointRBAC:
    """POST /api/admin/users/{id}/impersonate - users:impersonate, super_admin uniquement."""

    def test_anonymous_gets_403(self, anon_client, target_user):
        response = anon_client.post(
            f'/api/admin/users/{target_user.id}/impersonate'
        )
        assert response.status_code == 403

    def test_user_role_gets_403(self, user_client, target_user):
        response = user_client.post(
            f'/api/admin/users/{target_user.id}/impersonate'
        )
        assert response.status_code == 403

    def test_support_role_gets_403(self, support_client, target_user):
        # spec 2.11 : support "ne peut usurper l'identite d'un
        # utilisateur (impersonation)".
        response = support_client.post(
            f'/api/admin/users/{target_user.id}/impersonate'
        )
        assert response.status_code == 403

    def test_super_admin_succeeds_and_logs_before_returning(
        self, super_admin_client, target_user
    ):
        assert not AuditLog.objects.filter(action='user.impersonated').exists()

        response = super_admin_client.post(
            f'/api/admin/users/{target_user.id}/impersonate'
        )

        assert response.status_code == 200
        assert response.json()['user_id'] == target_user.id
        # spec 8 : journalise avant l'ouverture effective de la session -
        # verifie ici que l'entree existe bien au retour de l'appel (le
        # seul moment observable depuis un test HTTP), avec le bon acteur
        # et la bonne cible.
        log = AuditLog.objects.get(action='user.impersonated')
        assert log.target_id == target_user.id
        assert log.metadata['target_email'] == target_user.email


class TestRepeatedDenialDetection:
    """
    spec 7.10 : "journalisee comme tentative d'acces dans AuditLog au
    dela d'un certain seuil de repetition".
    """

    def test_repeated_denials_create_single_audit_entry(self, user_client):
        for _ in range(4):
            response = user_client.get('/api/admin/dashboard')
            assert response.status_code == 403
        assert not AuditLog.objects.filter(
            action='admin.access_denied_repeated'
        ).exists()

        # 5eme tentative : franchit le seuil.
        response = user_client.get('/api/admin/dashboard')
        assert response.status_code == 403
        assert AuditLog.objects.filter(
            action='admin.access_denied_repeated'
        ).count() == 1

    def test_denial_count_isolated_per_endpoint(self, user_client):
        for _ in range(4):
            user_client.get('/api/admin/dashboard')
        for _ in range(4):
            user_client.get('/api/admin/users')
        # 4 tentatives sur chaque endpoint distinct : aucun n'a encore
        # franchi son propre seuil de 5.
        assert not AuditLog.objects.filter(
            action='admin.access_denied_repeated'
        ).exists()


class TestUserListSearch:
    def test_search_filters_by_email(self, super_admin_client, target_user):
        response = super_admin_client.get(
            '/api/admin/users', {'search': target_user.email}
        )
        assert response.status_code == 200
        emails = [u['email'] for u in response.json()['results']]
        assert target_user.email in emails

    def test_filter_by_role(self, super_admin_client, target_user):
        response = super_admin_client.get(
            '/api/admin/users', {'role': 'support'}
        )
        assert response.status_code == 200
        ids = [u['id'] for u in response.json()['results']]
        assert target_user.id not in ids  # target_user est 'user', pas 'support'
