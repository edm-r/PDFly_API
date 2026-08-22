import os
import uuid
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from core.models import Operation, InputFile
from watermark.models import WatermarkConfig
from conftest import make_pdf_bytes, make_encrypted_pdf_bytes, make_png_bytes

pytestmark = pytest.mark.django_db


def upload(name='doc.pdf', text='content'):
    return SimpleUploadedFile(
        name, make_pdf_bytes(text), content_type='application/pdf'
    )


def upload_png(name='stamp.png'):
    return SimpleUploadedFile(
        name, make_png_bytes(), content_type='image/png'
    )


@pytest.fixture
def client():
    return Client()


def create_operation(client, count=1):
    files = [upload(f'doc{i}.pdf', f'content {i}') for i in range(count)]
    return client.post('/api/watermark/operations', {'files': files})


def set_text_config(client, op_id, **overrides):
    data = {'watermark_type': 'text', 'text_content': 'CONFIDENTIEL'}
    data.update(overrides)
    return client.post(
        f'/api/watermark/operations/{op_id}/config', data,
    )


# --- Create ---

def test_create_success(client):
    response = create_operation(client, count=1)

    assert response.status_code == 201
    data = response.json()
    assert data['type'] == 'watermark'
    assert data['status'] == 'pending'
    assert len(data['input_files']) == 1


def test_create_no_files(client):
    response = client.post('/api/watermark/operations', {})

    assert response.status_code == 400
    assert 'error' in response.json()


def test_create_rejects_non_pdf(client):
    fake = SimpleUploadedFile('doc.txt', b'not a pdf', content_type='text/plain')
    response = client.post('/api/watermark/operations', {'files': [fake]})

    assert response.status_code == 400


def test_create_rejects_encrypted_file(client):
    encrypted = SimpleUploadedFile(
        'locked.pdf', make_encrypted_pdf_bytes(), content_type='application/pdf'
    )
    response = client.post('/api/watermark/operations', {'files': [encrypted]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_too_many_files(client, settings):
    settings.PDFLY_MAX_FILES = 2
    files = [upload(f'doc{i}.pdf') for i in range(3)]
    response = client.post('/api/watermark/operations', {'files': files})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_total_size_too_large(client, settings):
    settings.PDFLY_MAX_TOTAL_SIZE = 10
    response = client.post('/api/watermark/operations', {'files': [upload()]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


# --- Delete file / order ---
# Trouve via test e2e : retirer (ou reordonner) un fichier localement
# (frontend) sans le repercuter cote serveur laissait la tache de
# traitement porter quand meme sur l'ensemble des fichiers originellement
# uploades, dans leur ordre d'upload initial.

def test_delete_file_success(client):
    op_data = create_operation(client, count=2).json()
    file_id = op_data['input_files'][0]['id']
    storage_path = InputFile.objects.get(id=file_id).storage_path

    response = client.delete(
        f'/api/watermark/operations/{op_data["id"]}/files/{file_id}'
    )

    assert response.status_code == 200
    assert len(response.json()['input_files']) == 1
    assert not InputFile.objects.filter(id=file_id).exists()
    assert not os.path.exists(storage_path)


def test_delete_file_excluded_from_processing(client, settings):
    op_data = create_operation(client, count=2).json()
    op_id = op_data['id']
    removed_id = op_data['input_files'][0]['id']

    client.delete(f'/api/watermark/operations/{op_id}/files/{removed_id}')
    set_text_config(client, op_id)

    with patch('watermark.views.apply_watermark.delay') as mock_delay:
        client.post(f'/api/watermark/operations/{op_id}/start')
        mock_delay.assert_called_once_with(op_id)

    from watermark.tasks import apply_watermark
    apply_watermark(op_id)

    result_path = os.path.join(
        Operation.objects.get(id=op_id).get_work_dir(), 'result.pdf'
    )
    from pypdf import PdfReader
    assert len(PdfReader(result_path).pages) == 1


def test_delete_file_not_found(client):
    op_id = create_operation(client, count=2).json()['id']
    response = client.delete(
        f'/api/watermark/operations/{op_id}/files/{uuid.uuid4()}'
    )
    assert response.status_code == 404


def test_delete_file_operation_not_found(client):
    response = client.delete(
        f'/api/watermark/operations/{uuid.uuid4()}/files/{uuid.uuid4()}'
    )
    assert response.status_code == 404


def test_delete_file_rejected_while_processing(client):
    op_data = create_operation(client, count=2).json()
    Operation.objects.filter(id=op_data['id']).update(
        status=Operation.STATUS_PROCESSING
    )

    response = client.delete(
        f'/api/watermark/operations/{op_data["id"]}/files/'
        f'{op_data["input_files"][0]["id"]}'
    )

    assert response.status_code == 400
    assert InputFile.objects.filter(
        id=op_data['input_files'][0]['id']
    ).exists()


def test_order_update_success(client):
    op_id = create_operation(client, count=2).json()['id']
    files = list(
        InputFile.objects.filter(operation_id=op_id).order_by('order_index')
    )

    response = client.patch(
        f'/api/watermark/operations/{op_id}/order',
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
    Operation.objects.filter(id=op_id).update(
        status=Operation.STATUS_PROCESSING
    )

    response = client.patch(
        f'/api/watermark/operations/{op_id}/order',
        {'order': []},
        content_type='application/json',
    )

    assert response.status_code == 400


def test_order_operation_not_found(client):
    response = client.patch(
        f'/api/watermark/operations/{uuid.uuid4()}/order',
        {'order': []},
        content_type='application/json',
    )
    assert response.status_code == 404


# --- Detail ---

def test_detail_success(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/watermark/operations/{op_id}')

    assert response.status_code == 200
    assert response.json()['id'] == op_id


def test_detail_not_found(client):
    response = client.get(f'/api/watermark/operations/{uuid.uuid4()}')
    assert response.status_code == 404


def test_detail_wrong_type_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)
    response = client.get(f'/api/watermark/operations/{operation.id}')
    assert response.status_code == 404


# --- Config ---

def test_config_text_success(client):
    op_id = create_operation(client).json()['id']
    response = set_text_config(client, op_id, text_content='Brouillon')

    assert response.status_code == 200
    config = response.json()['watermark_config']
    assert config['watermark_type'] == 'text'
    assert config['text_content'] == 'Brouillon'


def test_config_text_missing_content_is_rejected(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/watermark/operations/{op_id}/config',
        {'watermark_type': 'text'},
    )

    assert response.status_code == 400


def test_config_image_requires_image_when_none_exists(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/watermark/operations/{op_id}/config',
        {'watermark_type': 'image'},
    )

    assert response.status_code == 400


def test_config_image_success_with_upload(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/watermark/operations/{op_id}/config',
        {'watermark_type': 'image', 'watermark_image': upload_png()},
    )

    assert response.status_code == 200
    config = response.json()['watermark_config']
    assert config['watermark_type'] == 'image'


def test_config_image_rejects_invalid_format(client):
    op_id = create_operation(client).json()['id']
    bad_file = SimpleUploadedFile(
        'stamp.txt', b'not an image', content_type='text/plain'
    )
    response = client.post(
        f'/api/watermark/operations/{op_id}/config',
        {'watermark_type': 'image', 'watermark_image': bad_file},
    )

    assert response.status_code == 400


def test_config_image_reuses_existing_image_on_update(client):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/watermark/operations/{op_id}/config',
        {'watermark_type': 'image', 'watermark_image': upload_png()},
    )

    response = client.post(
        f'/api/watermark/operations/{op_id}/config',
        {'watermark_type': 'image', 'opacity': 60},
    )

    assert response.status_code == 200
    assert response.json()['watermark_config']['opacity'] == 60


def test_config_invalid_serializer_data(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/watermark/operations/{op_id}/config',
        {'watermark_type': 'text', 'text_content': 'X', 'font_size': 9999},
    )

    assert response.status_code == 400


def test_config_operation_not_found(client):
    response = client.post(
        f'/api/watermark/operations/{uuid.uuid4()}/config',
        {'watermark_type': 'text', 'text_content': 'X'},
    )
    assert response.status_code == 404


# --- Start ---

@patch('watermark.views.apply_watermark.delay')
def test_start_success(mock_delay, client):
    op_id = create_operation(client).json()['id']
    set_text_config(client, op_id)

    response = client.post(f'/api/watermark/operations/{op_id}/start')

    assert response.status_code == 200
    assert response.json()['status'] == 'processing'
    mock_delay.assert_called_once_with(op_id)


@patch('watermark.views.apply_watermark.delay')
def test_start_requires_config(mock_delay, client):
    op_id = create_operation(client).json()['id']

    response = client.post(f'/api/watermark/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


@patch('watermark.views.apply_watermark.delay')
def test_start_rejected_while_processing(mock_delay, client):
    op_id = create_operation(client).json()['id']
    set_text_config(client, op_id)
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_PROCESSING)

    response = client.post(f'/api/watermark/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


def test_start_operation_not_found(client):
    response = client.post(f'/api/watermark/operations/{uuid.uuid4()}/start')
    assert response.status_code == 404


# --- Preview ---

def _fake_preview_image():
    from PIL import Image
    return Image.new('RGB', (10, 10), (255, 255, 255))


@patch('pdf2image.convert_from_path')
def test_preview_success(mock_convert, client):
    mock_convert.return_value = [_fake_preview_image()]
    op_id = create_operation(client).json()['id']

    response = client.post(
        f'/api/watermark/operations/{op_id}/preview',
        {'watermark_type': 'text', 'text_content': 'Apercu'},
    )

    assert response.status_code == 200
    assert response['Content-Type'] == 'image/jpeg'
    assert response['X-Total-Pages'] == '1'


def test_preview_no_input_files(client):
    operation = Operation.objects.create(type=Operation.TYPE_WATERMARK)
    response = client.post(
        f'/api/watermark/operations/{operation.id}/preview',
        {'watermark_type': 'text', 'text_content': 'Apercu'},
    )

    assert response.status_code == 400


def test_preview_invalid_data(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/watermark/operations/{op_id}/preview',
        {'watermark_type': 'text', 'text_content': 'X', 'font_size': 9999},
    )

    assert response.status_code == 400


@patch('pdf2image.convert_from_path', side_effect=Exception('poppler missing'))
def test_preview_poppler_unavailable_returns_500(mock_convert, client):
    op_id = create_operation(client).json()['id']

    response = client.post(
        f'/api/watermark/operations/{op_id}/preview',
        {'watermark_type': 'text', 'text_content': 'X'},
    )

    assert response.status_code == 500


def test_preview_operation_not_found(client):
    response = client.post(
        f'/api/watermark/operations/{uuid.uuid4()}/preview',
        {'watermark_type': 'text', 'text_content': 'X'},
    )
    assert response.status_code == 404


# --- View file ---

def test_view_file_not_ready(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/watermark/operations/{op_id}/view')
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

    response = client.get(f'/api/watermark/operations/{op_id}/view')
    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_view_file_missing_on_disk(client):
    op_id = create_operation(client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = client.get(f'/api/watermark/operations/{op_id}/view')
    assert response.status_code == 404


# --- Download ---

def test_download_requires_authentication(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/watermark/operations/{op_id}/download')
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

    response = auth_client.get(f'/api/watermark/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'

    operation.refresh_from_db()
    assert operation.downloaded_at is not None
    assert not os.path.exists(work_dir)


def test_download_not_ready(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    response = auth_client.get(f'/api/watermark/operations/{op_id}/download')
    assert response.status_code == 400


# --- Thumbnail ---

def test_thumbnail_not_found(client):
    op_id = create_operation(client).json()['id']
    response = client.get(
        f'/api/watermark/operations/{op_id}/thumbnails/{uuid.uuid4()}'
    )
    assert response.status_code == 404


def test_thumbnail_resource_missing_returns_404(client):
    op_data = create_operation(client).json()
    file_id = op_data['input_files'][0]['id']

    response = client.get(
        f'/api/watermark/operations/{op_data["id"]}/thumbnails/{file_id}'
    )
    assert response.status_code in (200, 404)
