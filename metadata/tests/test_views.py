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


@pytest.fixture
def client():
    return Client()


def create_operation(client, count=1):
    files = [upload(f'doc{i}.pdf', f'content {i}') for i in range(count)]
    return client.post('/api/metadata/operations', {'files': files})


# --- Create ---

def test_create_success_captures_original_metadata(client):
    response = create_operation(client, count=1)

    assert response.status_code == 201
    data = response.json()
    assert data['type'] == 'metadata'
    assert len(data['input_files']) == 1
    # make_pdf_bytes (reportlab) renseigne un /Producer par defaut.
    assert data['metadata_config']['original_metadata']['producer']


def test_create_survives_metadata_read_failure(client):
    """Un echec de lecture des metadonnees d'origine (PDF atypique passant
    la validation mais faisant echouer pikepdf) ne doit jamais faire
    echouer la creation de l'operation : original_metadata reste vide."""
    with patch(
        'metadata.views.read_original_metadata',
        side_effect=Exception('boom'),
    ):
        response = create_operation(client, count=1)

    assert response.status_code == 201
    assert response.json()['metadata_config']['original_metadata'] == {}


def test_create_multiple_files_success(client):
    response = create_operation(client, count=3)

    assert response.status_code == 201
    assert len(response.json()['input_files']) == 3


def test_create_no_files(client):
    response = client.post('/api/metadata/operations', {})
    assert response.status_code == 400


def test_create_rejects_non_pdf(client):
    fake = SimpleUploadedFile(
        'doc.txt', b'not a pdf', content_type='text/plain'
    )
    response = client.post('/api/metadata/operations', {'files': [fake]})
    assert response.status_code == 400


def test_create_rejects_encrypted_file(client):
    encrypted = SimpleUploadedFile(
        'locked.pdf', make_encrypted_pdf_bytes(),
        content_type='application/pdf',
    )
    response = client.post('/api/metadata/operations', {'files': [encrypted]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_too_many_files(client, settings):
    settings.PDFLY_MAX_FILES = 2
    files = [upload(f'doc{i}.pdf') for i in range(3)]
    response = client.post('/api/metadata/operations', {'files': files})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_total_size_too_large(client, settings):
    settings.PDFLY_MAX_TOTAL_SIZE = 10
    response = client.post('/api/metadata/operations', {'files': [upload()]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


# --- Detail ---

def test_detail_success(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/metadata/operations/{op_id}')

    assert response.status_code == 200
    assert response.json()['id'] == op_id


def test_detail_not_found(client):
    response = client.get(f'/api/metadata/operations/{uuid.uuid4()}')
    assert response.status_code == 404


def test_detail_wrong_type_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)
    response = client.get(f'/api/metadata/operations/{operation.id}')
    assert response.status_code == 404


# --- Config ---

def test_config_default(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/metadata/operations/{op_id}/config', {},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['metadata_config']
    assert config['clear_all'] is False
    assert config['new_title'] is None


def test_config_sets_individual_fields(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/metadata/operations/{op_id}/config',
        {
            'new_title': 'Titre',
            'new_author': 'Auteur',
            'new_subject': 'Sujet',
            'new_keywords': 'mot-cle',
        },
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['metadata_config']
    assert config['new_title'] == 'Titre'
    assert config['new_author'] == 'Auteur'
    assert config['new_subject'] == 'Sujet'
    assert config['new_keywords'] == 'mot-cle'


def test_config_clear_all_ignores_field_values(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/metadata/operations/{op_id}/config',
        {'clear_all': 'true', 'new_title': 'Ignore-moi'},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['metadata_config']
    assert config['clear_all'] is True
    assert config['new_title'] is None


def test_config_empty_string_field_treated_as_unset(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/metadata/operations/{op_id}/config',
        {'new_title': ''},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['metadata_config']['new_title'] is None


def test_config_operation_not_found(client):
    response = client.post(
        f'/api/metadata/operations/{uuid.uuid4()}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


def test_config_missing_config_row_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    response = client.post(
        f'/api/metadata/operations/{operation.id}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


# --- Start ---

@patch('metadata.views.rewrite_metadata.delay')
def test_start_success(mock_delay, client):
    op_id = create_operation(client).json()['id']

    response = client.post(f'/api/metadata/operations/{op_id}/start')

    assert response.status_code == 200
    assert response.json()['status'] == 'processing'
    mock_delay.assert_called_once_with(op_id)


@patch('metadata.views.rewrite_metadata.delay')
def test_start_rejected_while_processing(mock_delay, client):
    op_id = create_operation(client).json()['id']
    Operation.objects.filter(id=op_id).update(
        status=Operation.STATUS_PROCESSING
    )

    response = client.post(f'/api/metadata/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


def test_start_missing_config(client):
    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    response = client.post(f'/api/metadata/operations/{operation.id}/start')
    assert response.status_code == 400


def test_start_operation_not_found(client):
    response = client.post(f'/api/metadata/operations/{uuid.uuid4()}/start')
    assert response.status_code == 404


# --- View file ---

def test_view_file_not_ready(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/metadata/operations/{op_id}/view')
    assert response.status_code == 400


def test_view_file_single_success(client):
    op_id = create_operation(client).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.pdf'), 'wb') as f:
        f.write(make_pdf_bytes())

    response = client.get(f'/api/metadata/operations/{op_id}/view')
    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_view_file_multi_file_no_preview(client):
    op_id = create_operation(client, count=2).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = client.get(f'/api/metadata/operations/{op_id}/view')
    assert response.status_code == 400
    assert 'fichier unique' in response.json()['error']


def test_view_file_operation_not_found(client):
    response = client.get(f'/api/metadata/operations/{uuid.uuid4()}/view')
    assert response.status_code == 404


# --- Download ---

def test_download_requires_authentication(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/metadata/operations/{op_id}/download')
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

    response = auth_client.get(f'/api/metadata/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'
    assert 'cleaned.pdf' in response['Content-Disposition']

    operation.refresh_from_db()
    assert operation.downloaded_at is not None
    assert not os.path.exists(work_dir)


def test_download_multi_file_zip_success(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client, count=2).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    zip_path = os.path.join(work_dir, 'result.zip')
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.writestr('cleaned_doc0.pdf', make_pdf_bytes())
        zf.writestr('cleaned_doc1.pdf', make_pdf_bytes())

    response = auth_client.get(f'/api/metadata/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/zip'
    assert 'cleaned.zip' in response['Content-Disposition']


def test_download_not_ready(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    response = auth_client.get(f'/api/metadata/operations/{op_id}/download')
    assert response.status_code == 400


def test_download_missing_on_disk(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = auth_client.get(f'/api/metadata/operations/{op_id}/download')
    assert response.status_code == 404


def test_download_operation_not_found(client):
    response = client.get(f'/api/metadata/operations/{uuid.uuid4()}/download')
    assert response.status_code == 404
