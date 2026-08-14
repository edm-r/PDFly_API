import uuid
from unittest.mock import patch

import pytest

# Reutilise les fixtures de role deja definies dans test_admin_rbac.py
# (pytest les decouvre normalement via un import direct dans l'espace
# de nom du module, pas besoin de les redefinir).
from accounts.tests.test_admin_rbac import (  # noqa: F401
    better_auth_secret,
    super_admin_client,
)

pytestmark = pytest.mark.django_db


class TestNotFoundBranches:
    """
    Complete la couverture de test_admin_rbac.py (qui teste la matrice
    de roles) avec les branches 404 des endpoints operant sur un
    utilisateur cible, non couvertes par ces tests-la (qui utilisent
    toujours un utilisateur existant).
    """

    def test_user_detail_not_found(self, super_admin_client):
        response = super_admin_client.get(
            f'/api/admin/users/{uuid.uuid4()}'
        )
        assert response.status_code == 404

    def test_role_change_not_found(self, super_admin_client):
        response = super_admin_client.patch(
            f'/api/admin/users/{uuid.uuid4()}/role',
            {'role': 'support'},
            format='json',
        )
        assert response.status_code == 404

    def test_revoke_sessions_not_found(self, super_admin_client):
        response = super_admin_client.post(
            f'/api/admin/users/{uuid.uuid4()}/revoke-sessions'
        )
        assert response.status_code == 404

    def test_impersonate_not_found(self, super_admin_client):
        response = super_admin_client.post(
            f'/api/admin/users/{uuid.uuid4()}/impersonate'
        )
        assert response.status_code == 404


class TestAnalyticsWithoutPostHogConfigured:
    """
    spec : les endpoints analytics doivent degrader proprement (jamais
    d'exception) en l'absence de POSTHOG_PERSONAL_API_KEY - meme
    principe que core/posthog_client.py (Phase 11bis), qui avait
    justement echoue sur ce point precis en conditions reelles.
    """

    def test_overview_reports_not_configured(self, super_admin_client):
        with patch(
            'accounts.posthog_query.is_configured', return_value=False
        ):
            response = super_admin_client.get(
                '/api/admin/analytics/overview'
            )
        assert response.status_code == 200
        assert response.json()['configured'] is False

    def test_map_reports_not_configured(self, super_admin_client):
        with patch(
            'accounts.posthog_query.is_configured', return_value=False
        ):
            response = super_admin_client.get('/api/admin/analytics/map')
        assert response.status_code == 200
        assert response.json()['configured'] is False
