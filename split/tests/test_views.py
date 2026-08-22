import os
import uuid
import zipfile
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from core.models import Operation, InputFile, OutputFile
from conftest import (
    make_pdf_bytes,
    make_multi_page_pdf_bytes,
    make_encrypted_pdf_bytes,
)

pytestmark = pytest.mark.django_db


def upload(name='doc.pdf', text='content'):
    return SimpleUploadedFile(
        name, make_pdf_bytes(text), content_type='application/pdf'
    )


@pytest.fixture
def client():
    return Client()


def create_operation(client, pages=5):
    f = SimpleUploadedFile(
        'doc.pdf', make_multi_page_pdf_bytes([f'p{i}' for i in range(pages)]),
        content_type='application/pdf',
    )
    return client.post('/api/split/operations', {'files': [f]})


# --- Create ---

def test_create_success(client):
    response = create_operation(client, pages=5)

    assert response.status_code == 201
    data = response.json()
    assert data['type'] == 'split'
    assert data['status'] == 'pending'
    assert len(data['input_files']) == 1
    assert data['input_files'][0]['page_count'] == 5


def test_create_rejects_multiple_files(client):
    response = client.post(
        '/api/split/operations', {'files': [upload('a.pdf'), upload('b.pdf')]}
    )

    assert response.status_code == 400
    assert 'un seul fichier' in response.json()['error']
    assert Operation.objects.count() == 0


def test_create_no_files(client):
    response = client.post('/api/split/operations', {})
    assert response.status_code == 400


def test_create_rejects_non_pdf(client):
    fake = SimpleUploadedFile(
        'doc.txt', b'not a pdf', content_type='text/plain'
    )
    response = client.post('/api/split/operations', {'files': [fake]})
    assert response.status_code == 400


def test_create_rejects_encrypted_file(client):
    encrypted = SimpleUploadedFile(
        'locked.pdf', make_encrypted_pdf_bytes(),
        content_type='application/pdf',
    )
    response = client.post('/api/split/operations', {'files': [encrypted]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


def test_create_total_size_too_large(client, settings):
    settings.PDFLY_MAX_TOTAL_SIZE = 10
    response = client.post('/api/split/operations', {'files': [upload()]})

    assert response.status_code == 400
    assert Operation.objects.count() == 0


# --- Detail ---

def test_detail_success(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/split/operations/{op_id}')

    assert response.status_code == 200
    assert response.json()['id'] == op_id


def test_detail_not_found(client):
    response = client.get(f'/api/split/operations/{uuid.uuid4()}')
    assert response.status_code == 404


def test_detail_wrong_type_not_found(client):
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)
    response = client.get(f'/api/split/operations/{operation.id}')
    assert response.status_code == 404


# --- Config ---

def test_config_default_mode(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/split/operations/{op_id}/config', {},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['split_config']['split_mode'] == 'ranges'


def test_config_ranges(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/split/operations/{op_id}/config',
        {'split_mode': 'ranges', 'page_ranges': [{'start': 1, 'end': 2}]},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['split_config']['page_ranges'] == [
        {'start': 1, 'end': 2}
    ]


def test_config_every_n_pages(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/split/operations/{op_id}/config',
        {'split_mode': 'every_n_pages', 'pages_per_split': 3},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['split_config']['pages_per_split'] == 3


def test_config_page_selection(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/split/operations/{op_id}/config',
        {'split_mode': 'page_selection', 'selected_pages': [1, 3, 4]},
        content_type='application/json',
    )

    assert response.status_code == 200
    assert response.json()['split_config']['selected_pages'] == [1, 3, 4]


def test_config_invalid_mode_rejected(client):
    op_id = create_operation(client).json()['id']
    response = client.post(
        f'/api/split/operations/{op_id}/config',
        {'split_mode': 'bogus'},
        content_type='application/json',
    )

    assert response.status_code == 400


def test_config_operation_not_found(client):
    response = client.post(
        f'/api/split/operations/{uuid.uuid4()}/config', {},
        content_type='application/json',
    )
    assert response.status_code == 404


# --- Start ---

@patch('split.views.split_pdf.delay')
def test_start_success(mock_delay, client):
    op_id = create_operation(client).json()['id']
    client.post(
        f'/api/split/operations/{op_id}/config',
        {'split_mode': 'ranges', 'page_ranges': [{'start': 1, 'end': 2}]},
        content_type='application/json',
    )

    response = client.post(f'/api/split/operations/{op_id}/start')

    assert response.status_code == 200
    assert response.json()['status'] == 'processing'
    mock_delay.assert_called_once_with(op_id)


@patch('split.views.split_pdf.delay')
def test_start_requires_config(mock_delay, client):
    op_id = create_operation(client).json()['id']

    response = client.post(f'/api/split/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


@patch('split.views.split_pdf.delay')
def test_start_rejected_while_processing(mock_delay, client):
    op_id = create_operation(client).json()['id']
    Operation.objects.filter(id=op_id).update(
        status=Operation.STATUS_PROCESSING
    )

    response = client.post(f'/api/split/operations/{op_id}/start')

    assert response.status_code == 400
    mock_delay.assert_not_called()


def test_start_operation_not_found(client):
    response = client.post(f'/api/split/operations/{uuid.uuid4()}/start')
    assert response.status_code == 404


# --- Original file view ---

def test_original_file_success(client):
    op_id = create_operation(client).json()['id']
    file_id = InputFile.objects.get(operation_id=op_id).id

    response = client.get(
        f'/api/split/operations/{op_id}/files/{file_id}/original'
    )

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_original_file_not_found(client):
    op_id = create_operation(client).json()['id']
    response = client.get(
        f'/api/split/operations/{op_id}/files/{uuid.uuid4()}/original'
    )
    assert response.status_code == 404


def test_original_file_operation_not_found(client):
    response = client.get(
        f'/api/split/operations/{uuid.uuid4()}/files/{uuid.uuid4()}/original'
    )
    assert response.status_code == 404


def test_original_file_missing_on_disk(client):
    op_id = create_operation(client).json()['id']
    input_file = InputFile.objects.get(operation_id=op_id)
    os.remove(input_file.storage_path)

    response = client.get(
        f'/api/split/operations/{op_id}/files/{input_file.id}/original'
    )
    assert response.status_code == 404


# --- Output view / download ---

def _make_success_operation_with_outputs(client, count=2):
    op_id = create_operation(client, pages=5).json()['id']
    operation = Operation.objects.get(id=op_id)
    operation.status = Operation.STATUS_SUCCESS
    operation.save()

    work_dir = operation.get_work_dir()
    outputs_dir = os.path.join(work_dir, 'outputs')
    os.makedirs(outputs_dir, exist_ok=True)

    outputs = []
    for i in range(count):
        path = os.path.join(outputs_dir, f'out{i}.pdf')
        with open(path, 'wb') as f:
            f.write(make_pdf_bytes(f'output {i}'))
        outputs.append(OutputFile.objects.create(
            operation=operation, filename=f'out{i}.pdf',
            storage_path=path, order_index=i, page_count=1,
        ))
    return operation, outputs


def test_output_view_success(client):
    operation, outputs = _make_success_operation_with_outputs(client)
    response = client.get(
        f'/api/split/operations/{operation.id}/outputs/{outputs[0].id}/view'
    )
    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'


def test_output_view_not_found(client):
    op_id = create_operation(client).json()['id']
    response = client.get(
        f'/api/split/operations/{op_id}/outputs/{uuid.uuid4()}/view'
    )
    assert response.status_code == 404


def test_output_view_missing_on_disk(client):
    operation, outputs = _make_success_operation_with_outputs(client)
    os.remove(outputs[0].storage_path)

    response = client.get(
        f'/api/split/operations/{operation.id}/outputs/{outputs[0].id}/view'
    )
    assert response.status_code == 404


def test_output_download_requires_authentication(client):
    operation, outputs = _make_success_operation_with_outputs(client)
    response = client.get(
        f'/api/split/operations/{operation.id}/outputs/{outputs[0].id}/download'
    )
    assert response.status_code == 401
    assert response.json()['code'] == 'auth_required'


def test_output_download_success_does_not_purge(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    operation, outputs = _make_success_operation_with_outputs(auth_client)

    output_id = outputs[0].id
    response = auth_client.get(
        f'/api/split/operations/{operation.id}/outputs/{output_id}/download'
    )

    assert response.status_code == 200
    assert 'out0.pdf' in response['Content-Disposition']
    # Le telechargement individuel ne doit pas purger : le second fichier
    # doit rester recuperable ensuite.
    assert os.path.exists(outputs[1].storage_path)


def test_output_download_not_found(client):
    op_id = create_operation(client).json()['id']
    response = client.get(
        f'/api/split/operations/{op_id}/outputs/{uuid.uuid4()}/download'
    )
    assert response.status_code == 404


def test_output_download_missing_on_disk(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    operation, outputs = _make_success_operation_with_outputs(auth_client)
    os.remove(outputs[0].storage_path)

    output_id = outputs[0].id
    response = auth_client.get(
        f'/api/split/operations/{operation.id}/outputs/{output_id}/download'
    )
    assert response.status_code == 404


# --- Grouped ZIP download ---

def test_download_requires_authentication(client):
    op_id = create_operation(client).json()['id']
    response = client.get(f'/api/split/operations/{op_id}/download')
    assert response.status_code == 401
    assert response.json()['code'] == 'auth_required'


def test_download_zip_success_and_purges(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    operation, outputs = _make_success_operation_with_outputs(auth_client)
    work_dir = operation.get_work_dir()
    zip_path = os.path.join(work_dir, 'result.zip')
    with zipfile.ZipFile(zip_path, 'w') as zf:
        for out in outputs:
            zf.write(out.storage_path, arcname=out.filename)

    response = auth_client.get(f'/api/split/operations/{operation.id}/download')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/zip'

    operation.refresh_from_db()
    assert operation.downloaded_at is not None
    assert not os.path.exists(work_dir)


def test_download_zip_operation_not_found(client):
    response = client.get(f'/api/split/operations/{uuid.uuid4()}/download')
    assert response.status_code == 404


def test_download_zip_not_ready(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    response = auth_client.get(f'/api/split/operations/{op_id}/download')
    assert response.status_code == 400


def test_download_zip_missing_returns_404(client, better_auth_secret):
    from conftest import make_authenticated_client

    auth_client, user = make_authenticated_client()
    op_id = create_operation(auth_client).json()['id']
    Operation.objects.filter(id=op_id).update(status=Operation.STATUS_SUCCESS)

    response = auth_client.get(f'/api/split/operations/{op_id}/download')
    assert response.status_code == 404
