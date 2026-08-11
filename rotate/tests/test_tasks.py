import os
import pytest
from pypdf import PdfReader

from core.models import Operation, InputFile
from rotate.models import RotateConfig
from rotate.tasks import rotate_pdfs
from conftest import make_multi_page_pdf_bytes

pytestmark = pytest.mark.django_db


def _make_operation_with_files(pages_per_file):
    """Cree une operation avec un fichier par entree de pages_per_file
    (nombre de pages), dans l'ordre donne (order_index croissant)."""
    operation = Operation.objects.create(type=Operation.TYPE_ROTATE)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    for i, pages in enumerate(pages_per_file):
        file_path = os.path.join(inputs_dir, f'doc{i}.pdf')
        with open(file_path, 'wb') as f:
            texts = [f'doc{i} p{p}' for p in range(pages)]
            f.write(make_multi_page_pdf_bytes(texts))
        InputFile.objects.create(
            operation=operation,
            original_filename=f'doc{i}.pdf',
            storage_path=file_path,
            order_index=i,
            page_count=pages,
        )
    return operation


def _result_pages(operation):
    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    return PdfReader(result_path).pages


# --- Mode document entier ---

@pytest.mark.parametrize('angle', [90, 180, 270])
def test_whole_document_applies_angle_to_all_pages(angle):
    operation = _make_operation_with_files([3])
    RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_WHOLE,
        global_rotation=angle,
    )

    rotate_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
    pages = _result_pages(operation)
    assert len(pages) == 3
    assert all(p.rotation == angle for p in pages)


def test_whole_document_multi_file_applies_to_every_file():
    operation = _make_operation_with_files([2, 3])
    RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_WHOLE,
        global_rotation=180,
    )

    rotate_pdfs(str(operation.id))

    pages = _result_pages(operation)
    assert len(pages) == 5
    assert all(p.rotation == 180 for p in pages)


def test_whole_document_zero_rotation_is_noop():
    operation = _make_operation_with_files([2])
    RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_WHOLE,
        global_rotation=0,
    )

    rotate_pdfs(str(operation.id))

    pages = _result_pages(operation)
    assert all(p.rotation == 0 for p in pages)


def test_whole_document_missing_global_rotation_defaults_to_zero():
    operation = _make_operation_with_files([2])
    RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_WHOLE,
        global_rotation=None,
    )

    rotate_pdfs(str(operation.id))

    pages = _result_pages(operation)
    assert all(p.rotation == 0 for p in pages)


# --- Mode page par page ---

def test_per_page_rotates_only_targeted_pages():
    operation = _make_operation_with_files([3])
    RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_PER_PAGE,
        page_rotations={'1': 90, '3': 270},
    )

    rotate_pdfs(str(operation.id))

    pages = _result_pages(operation)
    assert pages[0].rotation == 90
    assert pages[1].rotation == 0
    assert pages[2].rotation == 270


def test_per_page_global_numbering_spans_multiple_files():
    """Le numero de page est global sur la sequence concatenee de tous les
    fichiers d'entree (dans l'ordre order_index), pas relatif a chaque
    fichier individuellement."""
    operation = _make_operation_with_files([2, 2])
    # Page globale 3 = 1ere page du 2eme fichier.
    RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_PER_PAGE,
        page_rotations={'3': 180},
    )

    rotate_pdfs(str(operation.id))

    pages = _result_pages(operation)
    assert len(pages) == 4
    assert pages[0].rotation == 0
    assert pages[1].rotation == 0
    assert pages[2].rotation == 180
    assert pages[3].rotation == 0


def test_per_page_untargeted_pages_unrotated():
    operation = _make_operation_with_files([4])
    RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_PER_PAGE,
        page_rotations={},
    )

    rotate_pdfs(str(operation.id))

    pages = _result_pages(operation)
    assert all(p.rotation == 0 for p in pages)


def test_per_page_explicit_zero_is_noop():
    operation = _make_operation_with_files([2])
    RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_PER_PAGE,
        page_rotations={'1': 0},
    )

    rotate_pdfs(str(operation.id))

    pages = _result_pages(operation)
    assert pages[0].rotation == 0


# --- Erreurs ---

def test_no_input_files_fails():
    operation = Operation.objects.create(type=Operation.TYPE_ROTATE)
    RotateConfig.objects.create(operation=operation)

    with pytest.raises(ValueError):
        rotate_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'Aucun fichier' in operation.error_message


def test_rejects_beyond_page_limit(settings):
    settings.PDFLY_MAX_PAGES = 3
    operation = _make_operation_with_files([2, 2])
    RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_WHOLE,
        global_rotation=90,
    )

    with pytest.raises(ValueError):
        rotate_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'nombre total de pages' in operation.error_message


def test_missing_config_fails():
    operation = _make_operation_with_files([2])

    with pytest.raises(RotateConfig.DoesNotExist):
        rotate_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


def test_missing_file_on_disk_fails():
    operation = Operation.objects.create(type=Operation.TYPE_ROTATE)
    RotateConfig.objects.create(operation=operation)
    InputFile.objects.create(
        operation=operation,
        original_filename='ghost.pdf',
        storage_path='/nonexistent/ghost.pdf',
        order_index=0,
    )

    with pytest.raises(Exception):
        rotate_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
