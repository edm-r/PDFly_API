import os
import shutil

import pytest
from pypdf import PdfReader

from core.models import Operation, InputFile
from core.utils import ensure_operation_dir
from merge.models import MergeConfig
from merge.tasks import merge_pdfs, _resolve_target_dimensions
from conftest import (
    make_pdf_bytes, make_encrypted_pdf_bytes, make_permissions_only_pdf_bytes,
)

pytestmark = pytest.mark.django_db


def add_input_file(operation, filename, pdf_bytes, order_index):
    work_dir = ensure_operation_dir(operation.id)
    path = os.path.join(work_dir, 'inputs', filename)
    with open(path, 'wb') as f:
        f.write(pdf_bytes)
    return InputFile.objects.create(
        operation=operation,
        original_filename=filename,
        storage_path=path,
        order_index=order_index,
    )


def make_operation():
    return Operation.objects.create(type=Operation.TYPE_MERGE)


# --- Nominal cases ---

@pytest.mark.parametrize('algorithm', ['AES-128', 'AES-256'])
def test_merge_pdfs_accepts_permissions_only_pdf(algorithm):
    operation = make_operation()
    original = make_permissions_only_pdf_bytes(algorithm)
    source = add_input_file(operation, 'permissions.pdf', original, 0)
    add_input_file(operation, 'other.pdf', make_pdf_bytes('Other content'), 1)

    merge_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
    reader = PdfReader(os.path.join(operation.get_work_dir(), 'result.pdf'))
    assert len(reader.pages) == 2
    assert 'Test content' in reader.pages[0].extract_text()
    assert 'Other content' in reader.pages[1].extract_text()
    with open(source.storage_path, 'rb') as file:
        assert file.read() == original


def test_merge_pdfs_success_preserves_original_sizes():
    operation = make_operation()
    add_input_file(operation, 'a.pdf', make_pdf_bytes('A', pagesize=(595, 842)), 0)
    add_input_file(operation, 'b.pdf', make_pdf_bytes('B', pagesize=(300, 300)), 1)

    merge_pdfs(str(operation.id))
    operation.refresh_from_db()

    assert operation.status == Operation.STATUS_SUCCESS
    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert len(reader.pages) == 2
    sizes = {
        (float(p.mediabox.width), float(p.mediabox.height))
        for p in reader.pages
    }
    assert sizes == {(595.0, 842.0), (300.0, 300.0)}


def test_merge_pdfs_respects_order_index():
    operation = make_operation()
    add_input_file(operation, 'second.pdf', make_pdf_bytes('SECOND'), 1)
    add_input_file(operation, 'first.pdf', make_pdf_bytes('FIRST'), 0)

    merge_pdfs(str(operation.id))

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert 'FIRST' in reader.pages[0].extract_text()
    assert 'SECOND' in reader.pages[1].extract_text()


# --- Error cases ---

def test_merge_pdfs_fails_without_input_files():
    operation = make_operation()

    with pytest.raises(ValueError):
        merge_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert operation.error_message


def test_merge_pdfs_fails_on_missing_file_on_disk():
    operation = make_operation()
    input_file = add_input_file(operation, 'a.pdf', make_pdf_bytes(), 0)
    add_input_file(operation, 'b.pdf', make_pdf_bytes(), 1)
    os.remove(input_file.storage_path)

    with pytest.raises(ValueError):
        merge_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'introuvable' in operation.error_message


def test_merge_pdfs_fails_on_encrypted_file():
    operation = make_operation()
    add_input_file(operation, 'a.pdf', make_pdf_bytes(), 0)
    add_input_file(operation, 'locked.pdf', make_encrypted_pdf_bytes(), 1)

    with pytest.raises(ValueError):
        merge_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'protege' in operation.error_message


def test_merge_pdfs_fails_when_page_limit_exceeded(settings):
    settings.PDFLY_MAX_PAGES = 1
    operation = make_operation()
    add_input_file(operation, 'a.pdf', make_pdf_bytes(), 0)
    add_input_file(operation, 'b.pdf', make_pdf_bytes(), 1)

    with pytest.raises(ValueError):
        merge_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'depasse' in operation.error_message


# --- Page size normalization ---

def test_merge_pdfs_normalizes_to_a4():
    operation = make_operation()
    add_input_file(operation, 'a.pdf', make_pdf_bytes('A', pagesize=(300, 300)), 0)
    add_input_file(operation, 'b.pdf', make_pdf_bytes('B', pagesize=(792, 612)), 1)
    MergeConfig.objects.create(
        operation=operation,
        normalize_page_size=True,
        target_format=MergeConfig.FORMAT_A4,
    )

    merge_pdfs(str(operation.id))
    operation.refresh_from_db()

    assert operation.status == Operation.STATUS_SUCCESS
    reader = PdfReader(os.path.join(operation.get_work_dir(), 'result.pdf'))
    for page in reader.pages:
        assert (float(page.mediabox.width), float(page.mediabox.height)) == (595.0, 842.0)
    # Le contenu doit rester lisible malgre la mise a l'echelle.
    assert 'A' in reader.pages[0].extract_text()
    assert 'B' in reader.pages[1].extract_text()


def test_merge_pdfs_normalizes_to_letter():
    operation = make_operation()
    add_input_file(operation, 'a.pdf', make_pdf_bytes('A', pagesize=(300, 300)), 0)
    add_input_file(operation, 'b.pdf', make_pdf_bytes('B', pagesize=(300, 300)), 1)
    MergeConfig.objects.create(
        operation=operation,
        normalize_page_size=True,
        target_format=MergeConfig.FORMAT_LETTER,
    )

    merge_pdfs(str(operation.id))

    reader = PdfReader(os.path.join(operation.get_work_dir(), 'result.pdf'))
    for page in reader.pages:
        assert (float(page.mediabox.width), float(page.mediabox.height)) == (612.0, 792.0)


def test_merge_pdfs_normalizes_to_first_page_dimensions():
    operation = make_operation()
    add_input_file(operation, 'a.pdf', make_pdf_bytes('A', pagesize=(400, 500)), 0)
    add_input_file(operation, 'b.pdf', make_pdf_bytes('B', pagesize=(300, 300)), 1)
    MergeConfig.objects.create(
        operation=operation,
        normalize_page_size=True,
        target_format=MergeConfig.FORMAT_FIRST_PAGE,
    )

    merge_pdfs(str(operation.id))

    reader = PdfReader(os.path.join(operation.get_work_dir(), 'result.pdf'))
    for page in reader.pages:
        assert (float(page.mediabox.width), float(page.mediabox.height)) == (400.0, 500.0)


def test_merge_pdfs_without_config_row_keeps_original_sizes():
    """L'absence totale de MergeConfig equivaut a 'conserver les
    dimensions d'origine' (comportement par defaut)."""
    operation = make_operation()
    add_input_file(operation, 'a.pdf', make_pdf_bytes('A', pagesize=(400, 500)), 0)
    add_input_file(operation, 'b.pdf', make_pdf_bytes('B', pagesize=(300, 300)), 1)

    merge_pdfs(str(operation.id))

    reader = PdfReader(os.path.join(operation.get_work_dir(), 'result.pdf'))
    sizes = {
        (float(p.mediabox.width), float(p.mediabox.height))
        for p in reader.pages
    }
    assert sizes == {(400.0, 500.0), (300.0, 300.0)}


def test_merge_pdfs_config_disabled_keeps_original_sizes():
    operation = make_operation()
    add_input_file(operation, 'a.pdf', make_pdf_bytes('A', pagesize=(400, 500)), 0)
    add_input_file(operation, 'b.pdf', make_pdf_bytes('B', pagesize=(300, 300)), 1)
    MergeConfig.objects.create(operation=operation, normalize_page_size=False)

    merge_pdfs(str(operation.id))

    reader = PdfReader(os.path.join(operation.get_work_dir(), 'result.pdf'))
    sizes = {
        (float(p.mediabox.width), float(p.mediabox.height))
        for p in reader.pages
    }
    assert sizes == {(400.0, 500.0), (300.0, 300.0)}


# --- _resolve_target_dimensions unit-level ---

def test_resolve_target_dimensions_none_when_no_config():
    assert _resolve_target_dimensions(None, '/nonexistent.pdf') is None


def test_resolve_target_dimensions_none_when_disabled():
    operation = make_operation()
    config = MergeConfig.objects.create(operation=operation, normalize_page_size=False)

    assert _resolve_target_dimensions(config, '/nonexistent.pdf') is None


def test_resolve_target_dimensions_defaults_to_a4_for_unknown_format():
    operation = make_operation()
    config = MergeConfig(
        operation=operation, normalize_page_size=True, target_format=None
    )

    assert _resolve_target_dimensions(config, '/nonexistent.pdf') == (595.0, 842.0)
