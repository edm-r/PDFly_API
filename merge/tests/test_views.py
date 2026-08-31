import os
import uuid
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from core.models import Operation, InputFile
from merge.models import MergeConfig
from conftest import make_pdf_bytes, make_encrypted_pdf_bytes

pytestmark = pytest.mark.django_db


def upload(name='doc.pdf', text='content'):
    return SimpleUploadedFile(
        name, make_pdf_bytes(text), content_type='application/pdf'
    )


@pytest.fixture
def client():
    return Client()


def create_operation(client, count=2):
    files = [upload(f'doc{i}.pdf', f'content {i}') for i in range(count)]
    return client.post('/api/merge/operations', {'files': files})


# --- Create ---

def test_create_success(client):
    response = create_operation(client, count=2)

    assert response.status_code == 201
    data = response.json()
    assert data['type'] == 'merge'
    assert data['status'] == 'pending'
    assert len(data['input_files']) == 2


def test_create_no_files(client):
    response = client.post('/api/merge/operations', {})

    assert response.status_code == 400
    assert 'error' in response.json()


def test_create_rejects_non_pdf(client):
    fake = SimpleUploadedFile(
        'doc.txt', b'not a pdf', content_type='text/plain'
    )
    response = client.post('/api/merge/operations', {'files': [fake]})

    assert response.status_code == 400


def test_create_rejects_encrypted_file(client):
    encrypted = SimpleUploadedFile(
        'locked.pdf', make_encrypted_pdf_bytes(), content_type='application/pdf'
    )
    response = client.post('/api/merge/operations', {'files': [encrypted]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_too_many_files(client, settings):
    settings.PDFLY_MAX_FILES = 2
    files = [upload(f'doc{i}.pdf') for i in range(3)]
    response = client.post('/api/merge/operations', {'files': files})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


# --- Add files ---

def test_add_files_success(client):
    op_id = create_operation(client, count=1).json()['id']
    response = client.post(
        f'/api/merge/operations/{op_id}/files', {'files': [upload('extra.pdf')]}
    )

    assert response.status_code == 200
    assert len(response.json()['input_files']) == 2


def test_add_files_operation_not_found(client):
    response = client.post(
        f'/api/merge/operations/{uuid.uuid4()}/files', {'files': [upload()]}
    )
    assert response.status_code == 404


def test_add_files_rejected_while_processing(client):
    op_id = create_operation(client, count=2).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_PROCESSING)

    response = client.post(
        f'/api/merge/operations/{op_id}/files', {'files': [upload()]}
    )

    assert response.status_code == 400


# --- Delete file ---
# Trouve via test e2e : retirer un fichier localement (frontend) sans le
# supprimer cote serveur faisait reapparaitre ce fichier des qu'un ajout
# ulterieur resynchronisait l'etat depuis la reponse serveur.

def test_delete_file_success(client):
    op_data = create_operation(client, count=2).json()
    file_id = op_data['input_files'][0]['id']
    storage_path = InputFile.objects.get(id=file_id).storage_path

    response = client.delete(
        f'/api/merge/operations/{op_data["id"]}/files/{file_id}'
    )

    assert response.status_code == 200
    assert len(response.json()['input_files']) == 1
    assert not InputFile.objects.filter(id=file_id).exists()
    assert not os.path.exists(storage_path)


def test_delete_file_then_add_does_not_resurrect_it(client):
    """Regression : un fichier supprime ne doit plus jamais reapparaitre,
    meme apres un ajout ulterieur qui resynchronise l'etat local depuis
    la reponse serveur."""
    op_data = create_operation(client, count=2).json()
    op_id = op_data['id']
    removed_id = op_data['input_files'][0]['id']

    client.delete(f'/api/merge/operations/{op_id}/files/{removed_id}')
    response = client.post(
        f'/api/merge/operations/{op_id}/files', {'files': [upload('new.pdf')]}
    )

    remaining_ids = [f['id'] for f in response.json()['input_files']]
    assert removed_id not in remaining_ids
    assert len(remaining_ids) == 2


def test_delete_file_not_found(client):
    op_id = create_operation(client, count=2).json()['id']
    response = client.delete(
        f'/api/merge/operations/{op_id}/files/{uuid.uuid4()}'
    )
    assert response.status_code == 404


def test_delete_file_operation_not_found(client):
    response = client.delete(
        f'/api/merge/operations/{uuid.uuid4()}/files/{uuid.uuid4()}'
    )
    assert response.status_code == 404


def test_delete_file_rejected_while_processing(client):
    op_data = create_operation(client, count=2).json()
    Operation.objects.filter(id=op_data['id']).update(
        status=Operation.STATUS_PROCESSING
    )

    response = client.delete(
        f'/api/merge/operations/{op_data["id"]}/files/{op_data["input_files"][0]["id"]}'
    )

    assert response.status_code == 400
    assert InputFile.objects.filter(id=op_data['input_files'][0]['id']).exists()


# --- Detail ---

def test_detail_success(client):
    op_id = create_operation(client, count=2).json()['id']
    response = client.get(f'/api/merge/operations/{op_id}')

    assert response.status_code == 200
    assert response.json()['id'] == op_id


def test_detail_not_found(client):
    response = client.get(f'/api/merge/operations/{uuid.uuid4()}')
    assert response.status_code == 404


def test_detail_wrong_type_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_WATERMARK)
    response = client.get(f'/api/merge/operations/{operation.id}')
    assert response.status_code == 404


# --- Order ---

def test_order_update_success(client):
    op_id = create_operation(client, count=2).json()['id']
    files = list(InputFile.objects.filter(operation_id=op_id).order_by('order_index'))

    response = client.patch(
        f'/api/merge/operations/{op_id}/order',
        {'order': [
            {'id': str(files[0].id), 'order_index': 1},
            {'id': str(files[1].id), 'order_index': 0},
        ]},
        content_type='application/json',
    )

    assert response.status_code == 200
    files[0].refresh_from_db()
    files[1].refresh_from_db()
    assert files[0].order_index == 1
    assert files[1].order_index == 0


def test_order_rejected_while_processing(client):
    op_id = create_operation(client, count=2).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_PROCESSING)

    response = client.patch(
        f'/api/merge/operations/{op_id}/order',
        {'order': []},
        content_type='application/json',
    )

    assert response.status_code == 400


# --- Config ---

def test_config_default(client):
    op_id = create_operation(client, count=2).json()['id']
    response = client.post(
        f'/api/merge/operations/{op_id}/config', {},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['merge_config']
    assert config['normalize_page_size'] is False
    assert config['target_format'] == 'a4'


def test_config_enable_normalization(client):
    op_id = create_operation(client, count=2).json()['id']
    response = client.post(
        f'/api/merge/operations/{op_id}/config',
        {'normalize_page_size': 'true', 'target_format': 'letter'},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['merge_config']
    assert config['normalize_page_size'] is True
    assert config['target_format'] == 'letter'


def test_config_invalid_target_format(client):
    op_id = create_operation(client, count=2).json()['id']
    response = client.post(
        f'/api/merge/operations/{op_id}/config',
        {'target_format': 'bogus'},
        content_type='application/json',
    )

    assert response.status_code == 400


def test_config_rejected_while_processing(client):
    op_id = create_operation(client, count=2).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_PROCESSING)

    response = client.post(
        f'/api/merge/operations/{op_id}/config', {},
        content_type='application/json',
    )

    assert response.status_code == 400


def test_config_operation_not_found(client):
    response = client.post(
        f'/api/merge/operations/{uuid.uuid4()}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


# --- Start ---

@patch('merge.views.merge_pdfs.delay')
def test_start_success(mock_delay, client):
    op_id = create_operation(client, count=2).json()['id']
    response = client.post(f'/api/merge/operations/{op_id}/start')

    assert response.status_code == 200
    assert response.json()['status'] == 'processing'
    mock_delay.assert_called_once_with(op_id)

    operation = Operation.objects.get(id=op_id)
    assert operation.status == Operation.STATUS_PENDING


@patch('merge.views.merge_pdfs.delay')
def test_start_requires_two_files(mock_delay, client):
    op_id = create_operation(client, count=1).json()['id']
    response = client.post(f'/api/merge/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


@patch('merge.views.merge_pdfs.delay')
def test_start_rejected_while_processing(mock_delay, client):
    op_id = create_operation(client, count=2).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_PROCESSING)

    response = client.post(f'/api/merge/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


def test_start_operation_not_found(client):
    response = client.post(f'/api/merge/operations/{uuid.uuid4()}/start')
    assert response.status_code == 404


# --- View file ---

def test_view_file_not_ready(client):
    op_id = create_operation(client, count=2).json()['id']
    response = client.get(f'/api/merge/operations/{op_id}/view')
    assert response.status_code == 400


def test_view_file_success(client):
    op_id = create_operation(client, count=2).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    import os
    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.pdf'), 'wb') as f:
        f.write(make_pdf_bytes())

    response = client.get(f'/api/merge/operations/{op_id}/view')
    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_view_file_missing_on_disk(client):
    op_id = create_operation(client, count=2).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = client.get(f'/api/merge/operations/{op_id}/view')
    assert response.status_code == 404


# --- Download ---

def test_download_requires_authentication(client):
    """Le traitement reste accessible anonymement, mais pas le
    telechargement du resultat (spec : lien envoye par email a la
    connexion). Verifie ici pour le module merge ; le comportement du
    controle lui-meme (proprietaire, expiration, etc.) est teste de
    facon exhaustive dans core/tests/test_operation_claim.py."""
    op_id = create_operation(client, count=2).json()['id']
    response = client.get(f'/api/merge/operations/{op_id}/download')
    assert response.status_code == 401
    assert response.json()['code'] == 'auth_required'


def test_download_success_and_purges(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client, count=2).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    import os
    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    result_path = os.path.join(work_dir, 'result.pdf')
    with open(result_path, 'wb') as f:
        f.write(make_pdf_bytes())

    response = auth_client.get(f'/api/merge/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'
    assert len(response.content) > 0

    operation.refresh_from_db()
    assert operation.downloaded_at is not None
    assert not os.path.exists(work_dir)


def test_download_not_ready(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client, count=2).json()['id']
    response = auth_client.get(f'/api/merge/operations/{op_id}/download')
    assert response.status_code == 400


# --- Thumbnail ---

def test_thumbnail_not_found(client):
    op_id = create_operation(client, count=2).json()['id']
    response = client.get(
        f'/api/merge/operations/{op_id}/thumbnails/{uuid.uuid4()}'
    )
    assert response.status_code == 404


def test_thumbnail_resource_missing_returns_404(client):
    op_data = create_operation(client, count=2).json()
    file_id = op_data['input_files'][0]['id']

    response = client.get(
        f'/api/merge/operations/{op_data["id"]}/thumbnails/{file_id}'
    )
    # La vignette n'est generee que si poppler est disponible ; son
    # absence eventuelle ne doit jamais faire planter la requete.
    assert response.status_code in (200, 404)


# --- Quotas Free/Pro (spec 15.1) ---
# Module de reference pour l'application croisee (taille de fichier a la
# creation, quota mensuel au demarrage) : la meme logique (accounts.quota)
# est cablee identiquement sur les 8 modules, verifiee ici une fois en
# profondeur plutot que dupliquee partout.

def test_create_rejects_file_over_free_limit(client, settings):
    settings.PDFLY_FREE_MAX_FILE_SIZE = 10
    response = create_operation(client, count=1)

    assert response.status_code == 400
    assert 'Mo' in response.json()['error']
    assert Operation.objects.count() == 0


def test_create_accepts_file_within_free_limit(client, settings):
    settings.PDFLY_FREE_MAX_FILE_SIZE = 50 * 1024 * 1024
    response = create_operation(client, count=2)

    assert response.status_code == 201


def test_create_pro_account_uses_pro_file_size_limit(
    client, settings, better_auth_secret
):
    from conftest import make_authenticated_client
    from accounts.models import Subscription

    settings.PDFLY_FREE_MAX_FILE_SIZE = 10
    settings.PDFLY_PRO_MAX_FILE_SIZE = 50 * 1024 * 1024
    auth_client, user = make_authenticated_client()
    Subscription.objects.create(user=user, plan=Subscription.PLAN_PRO)

    response = create_operation(auth_client, count=2)

    assert response.status_code == 201


@patch('merge.views.merge_pdfs.delay')
def test_start_blocked_when_monthly_quota_exceeded(mock_delay, client, settings):
    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 1

    op_id = create_operation(client, count=2).json()['id']
    first = client.post(f'/api/merge/operations/{op_id}/start')
    assert first.status_code == 200

    op_id_2 = create_operation(client, count=2).json()['id']
    second = client.post(f'/api/merge/operations/{op_id_2}/start')

    assert second.status_code == 429
    assert second.json()['code'] == 'quota_exceeded'
    # La tache Celery n'a ete declenchee qu'une seule fois (premiere
    # operation) : le quota est verifie avant tout declenchement.
    mock_delay.assert_called_once()


@patch('merge.views.merge_pdfs.delay')
def test_start_unlimited_for_pro_account(
    mock_delay, client, settings, better_auth_secret
):
    from conftest import make_authenticated_client
    from accounts.models import Subscription

    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 1
    auth_client, user = make_authenticated_client()
    Subscription.objects.create(user=user, plan=Subscription.PLAN_PRO)

    for _ in range(3):
        op_id = create_operation(auth_client, count=2).json()['id']
        response = auth_client.post(f'/api/merge/operations/{op_id}/start')
        assert response.status_code == 200

    assert mock_delay.call_count == 3


@patch('merge.views.merge_pdfs.delay')
def test_start_does_not_consume_quota_on_validation_failure(
    mock_delay, client, settings
):
    """Une operation qui echoue avant le declenchement Celery (ex. moins
    de 2 fichiers) ne doit jamais consommer de quota - sinon un
    utilisateur Free serait penalise par ses propres erreurs de saisie."""
    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 1

    op_id = create_operation(client, count=1).json()['id']
    failed = client.post(f'/api/merge/operations/{op_id}/start')
    assert failed.status_code == 400
    mock_delay.assert_not_called()

    op_id_2 = create_operation(client, count=2).json()['id']
    success = client.post(f'/api/merge/operations/{op_id_2}/start')
    assert success.status_code == 200
    mock_delay.assert_called_once()
