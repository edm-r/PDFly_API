import os
import uuid
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.test import Client
from django.utils import timezone

from core.models import Operation
from conftest import make_authenticated_client, make_pdf_bytes

pytestmark = pytest.mark.django_db


def make_operation(
    status=Operation.STATUS_SUCCESS, user=None, expired=False,
    with_result_file=False,
):
    operation = Operation.objects.create(
        type=Operation.TYPE_MERGE, status=status, user=user
    )
    if expired:
        Operation.objects.filter(pk=operation.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        operation.refresh_from_db()
    if with_result_file:
        work_dir = operation.get_work_dir()
        os.makedirs(work_dir, exist_ok=True)
        with open(os.path.join(work_dir, 'result.pdf'), 'wb') as f:
            f.write(make_pdf_bytes())
    return operation


# --- check_download_authorized (via une vue de telechargement reelle) ---


def test_download_anonymous_returns_401():
    operation = make_operation()
    client = Client()
    response = client.get(f'/api/merge/operations/{operation.id}/download')
    assert response.status_code == 401
    assert response.json()['code'] == 'auth_required'


def test_download_authenticated_unclaimed_operation_succeeds_and_claims(
    better_auth_secret,
):
    operation = make_operation(user=None, with_result_file=True)
    client, user = make_authenticated_client()
    response = client.get(f'/api/merge/operations/{operation.id}/download')
    assert response.status_code == 200
    operation.refresh_from_db()
    assert operation.user_id == user.pk


def test_download_by_owner_succeeds(better_auth_secret):
    client, user = make_authenticated_client()
    operation = make_operation(user=user, with_result_file=True)
    response = client.get(f'/api/merge/operations/{operation.id}/download')
    assert response.status_code == 200


def test_download_by_another_authenticated_user_returns_403(
    better_auth_secret,
):
    _, owner = make_authenticated_client(email='owner@example.com')
    operation = make_operation(user=owner)
    other_client, _ = make_authenticated_client(email='other@example.com')
    response = other_client.get(
        f'/api/merge/operations/{operation.id}/download'
    )
    assert response.status_code == 403


# --- OperationClaimView ---


def test_claim_anonymous_returns_401():
    operation = make_operation()
    client = Client()
    response = client.post(f'/api/core/operations/{operation.id}/claim')
    assert response.status_code == 401


def test_claim_operation_not_found_returns_404(better_auth_secret):
    client, _ = make_authenticated_client()
    response = client.post(f'/api/core/operations/{uuid.uuid4()}/claim')
    assert response.status_code == 404


def test_claim_operation_not_ready_returns_400(better_auth_secret):
    operation = make_operation(status=Operation.STATUS_PROCESSING)
    client, _ = make_authenticated_client()
    response = client.post(f'/api/core/operations/{operation.id}/claim')
    assert response.status_code == 400


def test_claim_expired_operation_returns_410(better_auth_secret):
    operation = make_operation(expired=True)
    client, _ = make_authenticated_client()
    response = client.post(f'/api/core/operations/{operation.id}/claim')
    assert response.status_code == 410


def test_claim_operation_owned_by_another_user_returns_403(
    better_auth_secret,
):
    _, owner = make_authenticated_client(email='owner2@example.com')
    operation = make_operation(user=owner)
    other_client, _ = make_authenticated_client(email='other2@example.com')
    response = other_client.post(f'/api/core/operations/{operation.id}/claim')
    assert response.status_code == 403


@patch('core.tasks.send_operation_ready_email.delay')
def test_claim_success_links_user_and_dispatches_email(
    mock_delay, better_auth_secret
):
    operation = make_operation(user=None)
    client, user = make_authenticated_client(email='claim@example.com')

    response = client.post(f'/api/core/operations/{operation.id}/claim')

    assert response.status_code == 200
    operation.refresh_from_db()
    assert operation.user_id == user.pk
    mock_delay.assert_called_once()
    call_args = mock_delay.call_args[0]
    assert call_args[0] == 'claim@example.com'
    assert call_args[1] == str(operation.id)
    assert '/merge?operation=' in call_args[2]


@patch('core.tasks.send_operation_ready_email.delay')
def test_claim_already_owned_by_same_user_still_notifies(
    mock_delay, better_auth_secret
):
    """Un second appel (ex. re-ouverture de la pop-up) par le meme
    utilisateur reste accepte plutot que rejete comme "deja reclamee" -
    la reference stricte n'est que le compte, jamais le nombre d'appels."""
    client, user = make_authenticated_client(email='repeat@example.com')
    operation = make_operation(user=user)

    response = client.post(f'/api/core/operations/{operation.id}/claim')

    assert response.status_code == 200
    mock_delay.assert_called_once()
