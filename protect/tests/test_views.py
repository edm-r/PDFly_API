import os
import uuid
import zipfile
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from core.models import Operation
from conftest import make_pdf_bytes, make_encrypted_pdf_bytes

pytestmark = pytest.mark.django_db


def upload(name='doc.pdf', text='content'):
    return SimpleUploadedFile(
        name, make_pdf_bytes(text), content_type='application/pdf'
    )


def upload_encrypted(name='locked.pdf', password='secret'):
    return SimpleUploadedFile(
        name, make_encrypted_pdf_bytes(password=password),
        content_type='application/pdf',
    )


@pytest.fixture
def client():
    return Client()


def create_protect_operation(client, count=1):
    files = [upload(f'doc{i}.pdf', f'content {i}') for i in range(count)]
    return client.post(
        '/api/protect/operations', {'files': files, 'action': 'protect'}
    )


def create_unlock_operation(client, password='secret'):
    return client.post(
        '/api/protect/operations',
        {'files': [upload_encrypted(password=password)], 'action': 'unlock'},
    )


# --- Create ---

def test_create_protect_success_single_file(client):
    response = create_protect_operation(client, count=1)

    assert response.status_code == 201
    data = response.json()
    assert data['type'] == 'protect'
    assert data['protect_config']['action'] == 'protect'
    assert len(data['input_files']) == 1


def test_create_protect_success_multiple_files(client):
    response = create_protect_operation(client, count=3)

    assert response.status_code == 201
    assert len(response.json()['input_files']) == 3


def test_create_unlock_success(client):
    response = create_unlock_operation(client)

    assert response.status_code == 201
    data = response.json()
    assert data['protect_config']['action'] == 'unlock'
    assert len(data['input_files']) == 1


def test_create_missing_action(client):
    response = client.post(
        '/api/protect/operations', {'files': [upload()]}
    )
    assert response.status_code == 400


def test_create_invalid_action(client):
    response = client.post(
        '/api/protect/operations',
        {'files': [upload()], 'action': 'bogus'},
    )
    assert response.status_code == 400


def test_create_unlock_zero_files(client):
    response = client.post(
        '/api/protect/operations', {'action': 'unlock'}
    )
    assert response.status_code == 400
    assert 'un seul fichier' in response.json()['error']


def test_create_unlock_multiple_files_rejected(client):
    response = client.post(
        '/api/protect/operations',
        {
            'files': [upload_encrypted('a.pdf'), upload_encrypted('b.pdf')],
            'action': 'unlock',
        },
    )
    assert response.status_code == 400
    assert 'un seul fichier' in response.json()['error']
    assert Operation.objects.count() == 0


def test_create_no_files_for_protect(client):
    response = client.post(
        '/api/protect/operations', {'action': 'protect'}
    )
    assert response.status_code == 400


def test_create_rejects_non_pdf(client):
    fake = SimpleUploadedFile(
        'doc.txt', b'not a pdf', content_type='text/plain'
    )
    response = client.post(
        '/api/protect/operations', {'files': [fake], 'action': 'protect'}
    )
    assert response.status_code == 400


def test_create_protect_rejects_encrypted_file(client):
    response = client.post(
        '/api/protect/operations',
        {'files': [upload_encrypted()], 'action': 'protect'},
    )

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_unlock_rejects_non_encrypted_file(client):
    response = client.post(
        '/api/protect/operations',
        {'files': [upload()], 'action': 'unlock'},
    )

    assert response.status_code == 400
    assert "n'est pas protege" in response.json()['error']
    assert Operation.objects.count() == 0


def test_create_too_many_files(client, settings):
    settings.PDFLY_MAX_FILES = 2
    files = [upload(f'doc{i}.pdf') for i in range(3)]
    response = client.post(
        '/api/protect/operations', {'files': files, 'action': 'protect'}
    )

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_total_size_too_large(client, settings):
    settings.PDFLY_MAX_TOTAL_SIZE = 10
    response = client.post(
        '/api/protect/operations', {'files': [upload()], 'action': 'protect'}
    )

    assert response.status_code == 400
    assert Operation.objects.count() == 0


# --- Detail ---

def test_detail_success(client):
    op_id = create_protect_operation(client).json()['id']
    response = client.get(f'/api/protect/operations/{op_id}')

    assert response.status_code == 200
    assert response.json()['id'] == op_id


def test_detail_not_found(client):
    response = client.get(f'/api/protect/operations/{uuid.uuid4()}')
    assert response.status_code == 404


def test_detail_wrong_type_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)
    response = client.get(f'/api/protect/operations/{operation.id}')
    assert response.status_code == 404


# --- Config ---

def test_config_default(client):
    op_id = create_protect_operation(client).json()['id']
    response = client.post(
        f'/api/protect/operations/{op_id}/config', {},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['protect_config']
    assert config['encryption_algorithm'] == 'aes_256'
    assert config['allow_printing'] is True
    assert config['allow_copying'] is True


def test_config_explicit_algorithm(client):
    op_id = create_protect_operation(client).json()['id']
    response = client.post(
        f'/api/protect/operations/{op_id}/config',
        {'encryption_algorithm': 'aes_128'},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['protect_config']
    assert config['encryption_algorithm'] == 'aes_128'


def test_config_invalid_algorithm(client):
    op_id = create_protect_operation(client).json()['id']
    response = client.post(
        f'/api/protect/operations/{op_id}/config',
        {'encryption_algorithm': 'rot13'},
        content_type='application/json',
    )

    assert response.status_code == 400


def test_config_disables_printing_and_copying(client):
    op_id = create_protect_operation(client).json()['id']
    response = client.post(
        f'/api/protect/operations/{op_id}/config',
        {'allow_printing': 'false', 'allow_copying': 'false'},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['protect_config']
    assert config['allow_printing'] is False
    assert config['allow_copying'] is False


def test_config_boolean_json_literal_also_accepted(client):
    """La configuration peut aussi recevoir un booleen JSON natif (et pas
    seulement une chaine 'true'/'false'), selon le client utilise."""
    op_id = create_protect_operation(client).json()['id']
    response = client.post(
        f'/api/protect/operations/{op_id}/config',
        {'allow_printing': False, 'allow_copying': True},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['protect_config']
    assert config['allow_printing'] is False
    assert config['allow_copying'] is True


def test_config_rejected_for_unlock_action(client):
    op_id = create_unlock_operation(client).json()['id']
    response = client.post(
        f'/api/protect/operations/{op_id}/config',
        {'encryption_algorithm': 'aes_128'},
        content_type='application/json',
    )

    assert response.status_code == 400
    assert 'proteger' in response.json()['error']


def test_config_operation_not_found(client):
    response = client.post(
        f'/api/protect/operations/{uuid.uuid4()}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


def test_config_missing_config_row_not_found(client):
    """Cas defensif : en usage normal, ProtectConfig est toujours cree a
    la creation de l'operation ; ce test verifie le garde-fou si jamais
    ce n'etait pas le cas."""
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)
    response = client.post(
        f'/api/protect/operations/{operation.id}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


# --- Start ---

@patch('protect.views.encrypt_pdf.delay')
def test_start_protect_success(mock_delay, client):
    op_id = create_protect_operation(client).json()['id']

    response = client.post(
        f'/api/protect/operations/{op_id}/start',
        {'password': 'secret123', 'owner_password': 'owner456'},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['status'] == 'processing'
    mock_delay.assert_called_once_with(op_id, 'secret123', 'owner456')


@patch('protect.views.encrypt_pdf.delay')
def test_start_protect_without_owner_password(mock_delay, client):
    op_id = create_protect_operation(client).json()['id']

    client.post(
        f'/api/protect/operations/{op_id}/start',
        {'password': 'secret123'},
        content_type='application/json',
    )

    mock_delay.assert_called_once_with(op_id, 'secret123', None)


@patch('protect.views.decrypt_pdf.delay')
def test_start_unlock_success(mock_delay, client):
    op_id = create_unlock_operation(client).json()['id']

    response = client.post(
        f'/api/protect/operations/{op_id}/start',
        {'password': 'secret'},
        content_type='application/json',
    )

    assert response.status_code == 200
    mock_delay.assert_called_once_with(op_id, 'secret')


@patch('protect.views.encrypt_pdf.delay')
def test_start_missing_password(mock_delay, client):
    op_id = create_protect_operation(client).json()['id']

    response = client.post(
        f'/api/protect/operations/{op_id}/start', {},
        content_type='application/json',
    )

    assert response.status_code == 400
    mock_delay.assert_not_called()


@patch('protect.views.encrypt_pdf.delay')
def test_start_rejected_while_processing(mock_delay, client):
    op_id = create_protect_operation(client).json()['id']
    Operation.objects.filter(id=op_id).update(
        status=Operation.STATUS_PROCESSING
    )

    response = client.post(
        f'/api/protect/operations/{op_id}/start',
        {'password': 'secret123'},
        content_type='application/json',
    )

    assert response.status_code == 400
    mock_delay.assert_not_called()


def test_start_missing_config(client):
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)
    response = client.post(
        f'/api/protect/operations/{operation.id}/start',
        {'password': 'secret123'},
        content_type='application/json',
    )
    assert response.status_code == 400


def test_start_operation_not_found(client):
    response = client.post(
        f'/api/protect/operations/{uuid.uuid4()}/start',
        {'password': 'x'},
        content_type='application/json',
    )
    assert response.status_code == 404


# --- View file ---

def test_view_file_protect_action_never_previewable(client):
    op_id = create_protect_operation(client).json()['id']
    response = client.get(f'/api/protect/operations/{op_id}/view')

    assert response.status_code == 400
    assert 'chiffre' in response.json()['error']


def test_view_file_unlock_not_ready(client):
    op_id = create_unlock_operation(client).json()['id']
    response = client.get(f'/api/protect/operations/{op_id}/view')
    assert response.status_code == 400


def test_view_file_unlock_success(client):
    op_id = create_unlock_operation(client).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.pdf'), 'wb') as f:
        f.write(make_pdf_bytes())

    response = client.get(f'/api/protect/operations/{op_id}/view')
    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_view_file_unlock_missing_on_disk(client):
    op_id = create_unlock_operation(client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = client.get(f'/api/protect/operations/{op_id}/view')
    assert response.status_code == 404


def test_view_file_operation_not_found(client):
    response = client.get(f'/api/protect/operations/{uuid.uuid4()}/view')
    assert response.status_code == 404


# --- Download ---

def test_download_requires_authentication(client):
    op_id = create_protect_operation(client).json()['id']
    response = client.get(f'/api/protect/operations/{op_id}/download')
    assert response.status_code == 401
    assert response.json()['code'] == 'auth_required'


def test_download_protect_single_file_success_and_purges(
    client, better_auth_secret
):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_protect_operation(auth_client, count=1).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.pdf'), 'wb') as f:
        f.write(make_pdf_bytes())

    response = auth_client.get(f'/api/protect/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'
    assert 'protected.pdf' in response['Content-Disposition']

    operation.refresh_from_db()
    assert operation.downloaded_at is not None
    assert not os.path.exists(work_dir)


def test_download_protect_multi_file_zip_success(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_protect_operation(auth_client, count=2).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    zip_path = os.path.join(work_dir, 'result.zip')
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.writestr('protected_doc0.pdf', make_pdf_bytes())
        zf.writestr('protected_doc1.pdf', make_pdf_bytes())

    response = auth_client.get(f'/api/protect/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/zip'
    assert 'protected.zip' in response['Content-Disposition']


def test_download_unlock_success_filename(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_unlock_operation(auth_client).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.pdf'), 'wb') as f:
        f.write(make_pdf_bytes())

    response = auth_client.get(f'/api/protect/operations/{op_id}/download')

    assert response.status_code == 200
    assert 'unlocked.pdf' in response['Content-Disposition']


def test_download_not_ready(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_protect_operation(auth_client).json()['id']
    response = auth_client.get(f'/api/protect/operations/{op_id}/download')
    assert response.status_code == 400


def test_download_missing_on_disk(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_protect_operation(auth_client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = auth_client.get(f'/api/protect/operations/{op_id}/download')
    assert response.status_code == 404


def test_download_operation_not_found(client):
    response = client.get(f'/api/protect/operations/{uuid.uuid4()}/download')
    assert response.status_code == 404
