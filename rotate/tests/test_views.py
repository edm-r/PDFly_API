import os
import uuid
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from core.models import Operation, InputFile
from conftest import make_pdf_bytes, make_encrypted_pdf_bytes

pytestmark = pytest.mark.django_db


def upload(name='doc.pdf', text='content'):
    return SimpleUploadedFile(
        name, make_pdf_bytes(text), content_type='application/pdf'
    )


@pytest.fixture
def client():
    return Client()


def create_operation(client, count=1):
    files = [upload(f'doc{i}.pdf', f'content {i}') for i in range(count)]
    return client.post('/api/rotate/operations', {'files': files})


# --- Create ---

def test_create_success(client):
    response = create_operation(client, count=2)

    assert response.status_code == 201
    data = response.json()
    assert data['type'] == 'rotate'
    assert data['status'] == 'pending'
    assert len(data['input_files']) == 2


def test_create_no_files(client):
    response = client.post('/api/rotate/operations', {})
    assert response.status_code == 400


def test_create_rejects_non_pdf(client):
    fake = SimpleUploadedFile(
        'doc.txt', b'not a pdf', content_type='text/plain'
    )
    response = client.post('/api/rotate/operations', {'files': [fake]})
    assert response.status_code == 400


def test_create_rejects_encrypted_file(client):
    encrypted = SimpleUploadedFile(
        'locked.pdf', make_encrypted_pdf_bytes(),
        content_type='application/pdf',
    )
    response = client.post('/api/rotate/operations', {'files': [encrypted]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_too_many_files(client, settings):
    settings.PDFLY_MAX_FILES = 2
    files = [upload(f'doc{i}.pdf') for i in range(3)]
    response = client.post('/api/rotate/operations', {'files': files})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_total_size_too_large(client, settings):
    settings.PDFLY_MAX_TOTAL_SIZE = 10
    response = client.post('/api/rotate/operations', {'files': [upload()]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


# --- Detail ---

def test_detail_success(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/rotate/operations/{op_id}')

    assert response.status_code == 200
    assert response.json()['id'] == op_id


def test_detail_not_found(client):
    response = client.get(f'/api/rotate/operations/{uuid.uuid4()}')
    assert response.status_code == 404


def test_detail_wrong_type_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)
    response = client.get(f'/api/rotate/operations/{operation.id}')
    assert response.status_code == 404


# --- Config ---

def test_config_default_mode(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/rotate/operations/{op_id}/config', {},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['rotate_config']
    assert config['rotation_mode'] == 'whole_document'


def test_config_whole_document(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/rotate/operations/{op_id}/config',
        {'rotation_mode': 'whole_document', 'global_rotation': 90},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['rotate_config']['global_rotation'] == 90


def test_config_per_page(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/rotate/operations/{op_id}/config',
        {
            'rotation_mode': 'per_page',
            'page_rotations': {'1': 90, '2': 180},
        },
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['rotate_config']['page_rotations'] == {
        '1': 90, '2': 180,
    }


def test_config_invalid_mode_rejected(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/rotate/operations/{op_id}/config',
        {'rotation_mode': 'bogus'},
        content_type='application/json',
    )

    assert response.status_code == 400


def test_config_operation_not_found(client):
    response = client.post(
        f'/api/rotate/operations/{uuid.uuid4()}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


# --- Start ---

@patch('rotate.views.rotate_pdfs.delay')
def test_start_success(mock_delay, client):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/rotate/operations/{op_id}/config',
        {'rotation_mode': 'whole_document', 'global_rotation': 90},
        content_type='application/json',
    )

    response = client.post(f'/api/rotate/operations/{op_id}/start')

    assert response.status_code == 200
    assert response.json()['status'] == 'processing'
    mock_delay.assert_called_once_with(op_id)


@patch('rotate.views.rotate_pdfs.delay')
def test_start_requires_config(mock_delay, client):
    op_id = create_operation(client).json()['id']

    response = client.post(f'/api/rotate/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


@patch('rotate.views.rotate_pdfs.delay')
def test_start_rejected_while_processing(mock_delay, client):
    op_id = create_operation(client).json()['id']
    Operation.objects.filter(id=op_id).update(
        status=Operation.STATUS_PROCESSING
    )

    response = client.post(f'/api/rotate/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


def test_start_operation_not_found(client):
    response = client.post(f'/api/rotate/operations/{uuid.uuid4()}/start')
    assert response.status_code == 404


# --- Original file view ---

def test_original_file_success(client):
    op_id = create_operation(client).json()['id']
    file_id = InputFile.objects.get(operation_id=op_id).id

    response = client.get(
        f'/api/rotate/operations/{op_id}/files/{file_id}/original'
    )

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_original_file_not_found(client):
    op_id = create_operation(client).json()['id']
    response = client.get(
        f'/api/rotate/operations/{op_id}/files/{uuid.uuid4()}/original'
    )
    assert response.status_code == 404


def test_original_file_operation_not_found(client):
    response = client.get(
        f'/api/rotate/operations/{uuid.uuid4()}/files/{uuid.uuid4()}/original'
    )
    assert response.status_code == 404


def test_original_file_missing_on_disk(client):
    op_id = create_operation(client).json()['id']
    input_file = InputFile.objects.get(operation_id=op_id)
    os.remove(input_file.storage_path)

    response = client.get(
        f'/api/rotate/operations/{op_id}/files/{input_file.id}/original'
    )
    assert response.status_code == 404


# --- View file ---

def test_view_file_operation_not_found(client):
    response = client.get(f'/api/rotate/operations/{uuid.uuid4()}/view')
    assert response.status_code == 404


def test_view_file_not_ready(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/rotate/operations/{op_id}/view')
    assert response.status_code == 400


def test_view_file_success(client):
    op_id = create_operation(client).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.pdf'), 'wb') as f:
        f.write(make_pdf_bytes())

    response = client.get(f'/api/rotate/operations/{op_id}/view')
    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_view_file_missing_on_disk(client):
    op_id = create_operation(client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = client.get(f'/api/rotate/operations/{op_id}/view')
    assert response.status_code == 404


# --- Download ---

def test_download_operation_not_found(client):
    response = client.get(f'/api/rotate/operations/{uuid.uuid4()}/download')
    assert response.status_code == 404


def test_download_requires_authentication(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/rotate/operations/{op_id}/download')
    assert response.status_code == 401
    assert response.json()['code'] == 'auth_required'


def test_download_success_and_purges(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.pdf'), 'wb') as f:
        f.write(make_pdf_bytes())

    response = auth_client.get(f'/api/rotate/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'

    operation.refresh_from_db()
    assert operation.downloaded_at is not None
    assert not os.path.exists(work_dir)


def test_download_not_ready(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    response = auth_client.get(f'/api/rotate/operations/{op_id}/download')
    assert response.status_code == 400


def test_download_result_missing_returns_404(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = auth_client.get(f'/api/rotate/operations/{op_id}/download')
    assert response.status_code == 404
