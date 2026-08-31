import os
import uuid
import zipfile
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from core.models import Operation
from compress.models import CompressionConfig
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
    return client.post('/api/compress/operations', {'files': files})


# --- Create ---

def test_create_success(client):
    response = create_operation(client, count=1)

    assert response.status_code == 201
    data = response.json()
    assert data['type'] == 'compress'
    assert data['status'] == 'pending'
    assert len(data['input_files']) == 1
    assert data['compression_config']['compression_level'] == 'balanced'
    assert data['compression_config']['original_size_bytes'] > 0


def test_create_no_files(client):
    response = client.post('/api/compress/operations', {})

    assert response.status_code == 400
    assert 'error' in response.json()


def test_create_rejects_non_pdf(client):
    fake = SimpleUploadedFile('doc.txt', b'not a pdf', content_type='text/plain')
    response = client.post('/api/compress/operations', {'files': [fake]})

    assert response.status_code == 400


def test_create_rejects_encrypted_file(client):
    encrypted = SimpleUploadedFile(
        'locked.pdf', make_encrypted_pdf_bytes(), content_type='application/pdf'
    )
    response = client.post('/api/compress/operations', {'files': [encrypted]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_too_many_files(client, settings):
    settings.PDFLY_MAX_FILES = 2
    files = [upload(f'doc{i}.pdf') for i in range(3)]
    response = client.post('/api/compress/operations', {'files': files})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_total_size_too_large(client, settings):
    settings.PDFLY_MAX_TOTAL_SIZE = 10
    response = client.post('/api/compress/operations', {'files': [upload()]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_multiple_files_success(client):
    response = create_operation(client, count=3)

    assert response.status_code == 201
    assert len(response.json()['input_files']) == 3


# --- Detail ---

def test_detail_success(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/compress/operations/{op_id}')

    assert response.status_code == 200
    assert response.json()['id'] == op_id


def test_detail_not_found(client):
    response = client.get(f'/api/compress/operations/{uuid.uuid4()}')
    assert response.status_code == 404


def test_detail_wrong_type_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)
    response = client.get(f'/api/compress/operations/{operation.id}')
    assert response.status_code == 404


# --- Config ---

def test_config_default_is_balanced(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/compress/operations/{op_id}/config', {},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['compression_config']['compression_level'] == 'balanced'


@pytest.mark.parametrize('level', ['low', 'balanced'])
def test_config_accepts_valid_levels(client, level):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/compress/operations/{op_id}/config',
        {'compression_level': level},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['compression_config']['compression_level'] == level


def test_config_invalid_level_rejected(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/compress/operations/{op_id}/config',
        {'compression_level': 'ultra'},
        content_type='application/json',
    )

    assert response.status_code == 400


# --- Config : niveaux reserves au palier Pro (spec 15.1) ---

@pytest.mark.parametrize('level', ['maximum', 'lossless'])
def test_config_pro_only_level_rejected_for_anonymous(client, level):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/compress/operations/{op_id}/config',
        {'compression_level': level},
        content_type='application/json',
    )

    assert response.status_code == 403
    assert response.json()['code'] == 'pro_required'
    assert (
        CompressionConfig.objects.get(operation_id=op_id).compression_level
        == 'balanced'
    )


@pytest.mark.parametrize('level', ['maximum', 'lossless'])
def test_config_pro_only_level_rejected_for_free_account(
    client, level, better_auth_secret
):
    from conftest import make_authenticated_client

    auth_client, _ = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    response = auth_client.post(
        f'/api/compress/operations/{op_id}/config',
        {'compression_level': level},
        content_type='application/json',
    )

    assert response.status_code == 403
    assert response.json()['code'] == 'pro_required'


@pytest.mark.parametrize('level', ['low', 'balanced', 'maximum', 'lossless'])
def test_config_all_levels_accepted_for_pro_account(
    client, level, better_auth_secret
):
    from conftest import make_authenticated_client
    from accounts.models import Subscription

    auth_client, user = make_authenticated_client()
    Subscription.objects.create(user=user, plan=Subscription.PLAN_PRO)

    op_id = create_operation(auth_client).json()['id']
    response = auth_client.post(
        f'/api/compress/operations/{op_id}/config',
        {'compression_level': level},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['compression_config']['compression_level'] == level


def test_config_operation_not_found(client):
    response = client.post(
        f'/api/compress/operations/{uuid.uuid4()}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


# --- Start ---

@patch('compress.views.compress_pdfs.delay')
def test_start_success(mock_delay, client):
    op_id = create_operation(client).json()['id']

    response = client.post(f'/api/compress/operations/{op_id}/start')

    assert response.status_code == 200
    assert response.json()['status'] == 'processing'
    mock_delay.assert_called_once_with(op_id)


@patch('compress.views.compress_pdfs.delay')
def test_start_rejected_while_processing(mock_delay, client):
    op_id = create_operation(client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_PROCESSING)

    response = client.post(f'/api/compress/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


@patch('compress.views.compress_pdfs.delay')
def test_start_requires_config(mock_delay, client):
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)

    response = client.post(f'/api/compress/operations/{operation.id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


def test_start_operation_not_found(client):
    response = client.post(f'/api/compress/operations/{uuid.uuid4()}/start')
    assert response.status_code == 404


# --- View file ---

def test_view_file_not_ready(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/compress/operations/{op_id}/view')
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

    response = client.get(f'/api/compress/operations/{op_id}/view')
    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_view_file_missing_falls_back_to_multi_file_message(client):
    op_id = create_operation(client, count=2).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = client.get(f'/api/compress/operations/{op_id}/view')
    assert response.status_code == 400
    assert 'fichier unique' in response.json()['error']


# --- Download ---

def test_download_requires_authentication(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/compress/operations/{op_id}/download')
    assert response.status_code == 401
    assert response.json()['code'] == 'auth_required'


def test_download_single_file_success_and_purges(client, better_auth_secret):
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

    response = auth_client.get(f'/api/compress/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'
    assert 'compressed.pdf' in response['Content-Disposition']

    operation.refresh_from_db()
    assert operation.downloaded_at is not None
    assert not os.path.exists(work_dir)


def test_download_multi_file_zip_success(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    zip_path = os.path.join(work_dir, 'result.zip')
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.writestr('compressed_doc0.pdf', make_pdf_bytes())

    response = auth_client.get(f'/api/compress/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/zip'
    assert 'compressed.zip' in response['Content-Disposition']


def test_download_not_ready(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    response = auth_client.get(f'/api/compress/operations/{op_id}/download')
    assert response.status_code == 400


def test_download_result_missing_returns_404(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = auth_client.get(f'/api/compress/operations/{op_id}/download')
    assert response.status_code == 404
