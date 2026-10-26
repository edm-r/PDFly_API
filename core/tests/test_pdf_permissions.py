from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from conftest import (
    make_encrypted_pdf_bytes, make_pdf_bytes, make_permissions_only_pdf_bytes,
)
from core.models import InputFile
from core.utils import get_pdf_page_count, check_pdf_encrypted


@pytest.mark.django_db
@pytest.mark.parametrize('algorithm', ['AES-128', 'AES-256'])
@pytest.mark.parametrize('module', [
    'merge', 'watermark', 'compress', 'split', 'rotate', 'protect',
    'extract', 'metadata',
])
def test_upload_accepts_permissions_only_pdf_and_preserves_original(
    client, module, algorithm,
):
    original = make_permissions_only_pdf_bytes(algorithm)
    response = client.post(f'/api/{module}/operations', {
        'files': [SimpleUploadedFile(
            'permissions.pdf', original, content_type='application/pdf',
        )],
        **({'action': 'protect'} if module == 'protect' else {}),
    })

    assert response.status_code == 201, response.content
    input_file = InputFile.objects.get(operation_id=response.json()['id'])
    assert input_file.page_count == 1
    assert Path(input_file.storage_path).read_bytes() == original
    assert check_pdf_encrypted(input_file.storage_path) is True


@pytest.mark.parametrize('kind, expected_pages, encrypted', [
    ('plain', 1, False),
    ('permissions', 1, True),
    ('password', None, True),
])
def test_page_count_distinguishes_password_from_permissions(
    tmp_path, kind, expected_pages, encrypted,
):
    content = {
        'plain': make_pdf_bytes,
        'permissions': make_permissions_only_pdf_bytes,
        'password': make_encrypted_pdf_bytes,
    }[kind]()
    path = tmp_path / 'input.pdf'
    path.write_bytes(content)

    assert get_pdf_page_count(path) == expected_pages
    assert check_pdf_encrypted(path) is encrypted
    assert path.read_bytes() == content
