from unittest.mock import patch

import pytest
from django.db import OperationalError


@pytest.mark.django_db
def test_health_checks_dependencies(client):
    response = client.get('/api/health/')
    assert response.status_code == 200
    assert response.json() == {'status': 'ok'}


@pytest.mark.django_db
@pytest.mark.parametrize('dependency', ['core.views.cache.get', 'core.views.connection.cursor'])
def test_health_reports_unavailable_without_leaking_details(client, dependency):
    with patch(dependency, side_effect=OperationalError('private connection details')):
        response = client.get('/api/health/')
    assert response.status_code == 503
    assert response.json() == {'status': 'unavailable'}
