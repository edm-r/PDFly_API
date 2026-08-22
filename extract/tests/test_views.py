import os
import uuid
import zipfile
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from core.models import Operation, InputFile, OutputFile
from extract.models import ExtractConfig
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
    return client.post('/api/extract/operations', {'files': files})


# --- Create ---

def test_create_success(client):
    response = create_operation(client, count=1)

    assert response.status_code == 201
    data = response.json()
    assert data['type'] == 'extract'
    assert data['extract_config']['extract_mode'] == 'text_classic'
    assert len(data['input_files']) == 1


def test_create_no_files(client):
    response = client.post('/api/extract/operations', {})
    assert response.status_code == 400


def test_create_rejects_non_pdf(client):
    fake = SimpleUploadedFile(
        'doc.txt', b'not a pdf', content_type='text/plain'
    )
    response = client.post('/api/extract/operations', {'files': [fake]})
    assert response.status_code == 400


def test_create_rejects_encrypted_file(client):
    encrypted = SimpleUploadedFile(
        'locked.pdf', make_encrypted_pdf_bytes(), content_type='application/pdf'
    )
    response = client.post('/api/extract/operations', {'files': [encrypted]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_too_many_files(client, settings):
    settings.PDFLY_MAX_FILES = 2
    files = [upload(f'doc{i}.pdf') for i in range(3)]
    response = client.post('/api/extract/operations', {'files': files})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_total_size_too_large(client, settings):
    settings.PDFLY_MAX_TOTAL_SIZE = 10
    response = client.post('/api/extract/operations', {'files': [upload()]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


# --- Detail ---

def test_detail_success(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/extract/operations/{op_id}')

    assert response.status_code == 200
    assert response.json()['id'] == op_id


def test_detail_not_found(client):
    response = client.get(f'/api/extract/operations/{uuid.uuid4()}')
    assert response.status_code == 404


def test_detail_wrong_type_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)
    response = client.get(f'/api/extract/operations/{operation.id}')
    assert response.status_code == 404


# --- Config ---

def test_config_default(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/extract/operations/{op_id}/config', {},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['extract_config']
    assert config['extract_mode'] == 'text_classic'
    assert config['output_format'] == 'txt'
    assert config['ocr_language'] == 'fra'


@pytest.mark.parametrize('mode', [
    'text_classic', 'text_auto_ocr', 'searchable_pdf', 'images'
])
def test_config_accepts_all_modes(client, mode):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/extract/operations/{op_id}/config',
        {'extract_mode': mode},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['extract_config']['extract_mode'] == mode


def test_config_invalid_mode(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/extract/operations/{op_id}/config',
        {'extract_mode': 'bogus'},
        content_type='application/json',
    )
    assert response.status_code == 400


def test_config_invalid_output_format(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/extract/operations/{op_id}/config',
        {'output_format': 'pdf'},
        content_type='application/json',
    )
    assert response.status_code == 400


def test_config_invalid_ocr_language(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/extract/operations/{op_id}/config',
        {'ocr_language': 'deu'},
        content_type='application/json',
    )
    assert response.status_code == 400


def test_config_page_range_passed_through(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/extract/operations/{op_id}/config',
        {'page_range': [{'start': 1, 'end': 2}]},
        content_type='application/json',
    )

    assert response.status_code == 200
    config = response.json()['extract_config']
    assert config['page_range'] == [{'start': 1, 'end': 2}]


def test_config_operation_not_found(client):
    response = client.post(
        f'/api/extract/operations/{uuid.uuid4()}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


def test_config_missing_config_row_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    response = client.post(
        f'/api/extract/operations/{operation.id}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


# --- Start ---

@patch('extract.views.extract_text.delay')
def test_start_text_classic_dispatches_extract_text(mock_delay, client):
    op_id = create_operation(client).json()['id']

    response = client.post(f'/api/extract/operations/{op_id}/start')

    assert response.status_code == 200
    mock_delay.assert_called_once_with(op_id)


@patch('extract.views.extract_text.delay')
def test_start_text_auto_ocr_dispatches_extract_text(mock_delay, client):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/extract/operations/{op_id}/config',
        {'extract_mode': 'text_auto_ocr'},
        content_type='application/json',
    )

    client.post(f'/api/extract/operations/{op_id}/start')

    mock_delay.assert_called_once_with(op_id)


@patch('extract.views.extract_searchable_pdf.delay')
def test_start_searchable_pdf_dispatches_correct_task(mock_delay, client):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/extract/operations/{op_id}/config',
        {'extract_mode': 'searchable_pdf'},
        content_type='application/json',
    )

    client.post(f'/api/extract/operations/{op_id}/start')

    mock_delay.assert_called_once_with(op_id)


@patch('extract.views.extract_images.delay')
def test_start_images_dispatches_correct_task(mock_delay, client):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/extract/operations/{op_id}/config',
        {'extract_mode': 'images'},
        content_type='application/json',
    )

    client.post(f'/api/extract/operations/{op_id}/start')

    mock_delay.assert_called_once_with(op_id)


@patch('extract.views.extract_text.delay')
def test_start_rejected_while_processing(mock_delay, client):
    op_id = create_operation(client).json()['id']
    Operation.objects.filter(id=op_id).update(
        status=Operation.STATUS_PROCESSING
    )

    response = client.post(f'/api/extract/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


def test_start_missing_config(client):
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    response = client.post(f'/api/extract/operations/{operation.id}/start')
    assert response.status_code == 400


def test_start_operation_not_found(client):
    response = client.post(f'/api/extract/operations/{uuid.uuid4()}/start')
    assert response.status_code == 404


# --- View file (/view) ---

def test_view_file_images_mode_never_previewable(client):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/extract/operations/{op_id}/config',
        {'extract_mode': 'images'},
        content_type='application/json',
    )

    response = client.get(f'/api/extract/operations/{op_id}/view')

    assert response.status_code == 400
    assert 'modes texte' in response.json()['error']


def test_view_file_not_ready(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/extract/operations/{op_id}/view')
    assert response.status_code == 400


def test_view_file_searchable_pdf_success(client):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/extract/operations/{op_id}/config',
        {'extract_mode': 'searchable_pdf'},
        content_type='application/json',
    )
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.pdf'), 'wb') as f:
        f.write(make_pdf_bytes())

    response = client.get(f'/api/extract/operations/{op_id}/view')
    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_view_file_searchable_pdf_missing_on_disk(client):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/extract/operations/{op_id}/config',
        {'extract_mode': 'searchable_pdf'},
        content_type='application/json',
    )
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = client.get(f'/api/extract/operations/{op_id}/view')
    assert response.status_code == 404


def test_view_file_text_txt_format_success(client):
    op_id = create_operation(client).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.txt'), 'w') as f:
        f.write('Extracted content')

    response = client.get(f'/api/extract/operations/{op_id}/view')
    assert response.status_code == 200
    assert response.content.decode('utf-8') == 'Extracted content'


def test_view_file_text_docx_format_no_preview(client):
    """L'apercu textuel n'existe que pour le format .txt : le format
    .docx n'a pas d'apercu direct dans l'interface."""
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/extract/operations/{op_id}/config',
        {'output_format': 'docx'},
        content_type='application/json',
    )
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = client.get(f'/api/extract/operations/{op_id}/view')
    assert response.status_code == 400


def test_view_file_operation_not_found(client):
    response = client.get(f'/api/extract/operations/{uuid.uuid4()}/view')
    assert response.status_code == 404


# --- Output view / download (mode images) ---

def _make_success_operation_with_outputs(client, count=2):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/extract/operations/{op_id}/config',
        {'extract_mode': 'images'},
        content_type='application/json',
    )
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    outputs_dir = os.path.join(work_dir, 'outputs')
    os.makedirs(outputs_dir, exist_ok=True)

    outputs = []
    for i in range(count):
        path = os.path.join(outputs_dir, f'image_{i:03d}.jpg')
        with open(path, 'wb') as f:
            f.write(b'\xff\xd8\xff\xe0fake-jpeg-data')
        outputs.append(OutputFile.objects.create(
            operation=operation, filename=f'image_{i:03d}.jpg',
            storage_path=path, order_index=i,
        ))
    return operation, outputs


def test_output_view_success(client):
    operation, outputs = _make_success_operation_with_outputs(client)
    response = client.get(
        f'/api/extract/operations/{operation.id}/outputs/{outputs[0].id}/view'
    )
    assert response.status_code == 200
    assert response['Content-Type'] == 'image/jpeg'


def test_output_view_not_found(client):
    op_id = create_operation(client).json()['id']
    response = client.get(
        f'/api/extract/operations/{op_id}/outputs/{uuid.uuid4()}/view'
    )
    assert response.status_code == 404


def test_output_view_missing_on_disk(client):
    operation, outputs = _make_success_operation_with_outputs(client)
    os.remove(outputs[0].storage_path)

    response = client.get(
        f'/api/extract/operations/{operation.id}/outputs/{outputs[0].id}/view'
    )
    assert response.status_code == 404


def test_output_download_requires_authentication(client):
    operation, outputs = _make_success_operation_with_outputs(client)
    response = client.get(
        f'/api/extract/operations/{operation.id}/outputs/{outputs[0].id}/download'
    )
    assert response.status_code == 401
    assert response.json()['code'] == 'auth_required'


def test_output_download_success_does_not_purge(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    operation, outputs = _make_success_operation_with_outputs(auth_client)

    output_id = outputs[0].id
    response = auth_client.get(
        f'/api/extract/operations/{operation.id}/outputs/{output_id}/download'
    )

    assert response.status_code == 200
    assert 'image_000.jpg' in response['Content-Disposition']
    assert os.path.exists(outputs[1].storage_path)


def test_output_download_not_found(client):
    op_id = create_operation(client).json()['id']
    response = client.get(
        f'/api/extract/operations/{op_id}/outputs/{uuid.uuid4()}/download'
    )
    assert response.status_code == 404


def test_output_download_missing_on_disk(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    operation, outputs = _make_success_operation_with_outputs(auth_client)
    os.remove(outputs[0].storage_path)

    output_id = outputs[0].id
    response = auth_client.get(
        f'/api/extract/operations/{operation.id}/outputs/{output_id}/download'
    )
    assert response.status_code == 404


# --- Grouped download (/download) ---

def test_download_requires_authentication(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/extract/operations/{op_id}/download')
    assert response.status_code == 401
    assert response.json()['code'] == 'auth_required'


def test_download_txt_result(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.txt'), 'w') as f:
        f.write('hello')

    response = auth_client.get(f'/api/extract/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'text/plain'
    assert 'extracted.txt' in response['Content-Disposition']

    operation.refresh_from_db()
    assert operation.downloaded_at is not None
    assert not os.path.exists(work_dir)


def test_download_docx_result(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, 'result.docx'), 'wb') as f:
        f.write(b'fake-docx-bytes')

    response = auth_client.get(f'/api/extract/operations/{op_id}/download')

    assert response.status_code == 200
    assert 'extracted.docx' in response['Content-Disposition']


def test_download_searchable_pdf_result(client, better_auth_secret):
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

    response = auth_client.get(f'/api/extract/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'
    assert 'searchable.pdf' in response['Content-Disposition']


def test_download_images_zip_result(client, better_auth_secret):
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
        zf.writestr('image_000.jpg', b'fake')

    response = auth_client.get(f'/api/extract/operations/{op_id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/zip'
    assert 'images.zip' in response['Content-Disposition']


def test_download_not_ready(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    response = auth_client.get(f'/api/extract/operations/{op_id}/download')
    assert response.status_code == 400


def test_download_no_result_file_found(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = auth_client.get(f'/api/extract/operations/{op_id}/download')
    assert response.status_code == 404


def test_download_operation_not_found(client):
    response = client.get(f'/api/extract/operations/{uuid.uuid4()}/download')
    assert response.status_code == 404
