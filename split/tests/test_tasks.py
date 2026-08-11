import os
import zipfile

import pytest
from pypdf import PdfReader

from core.models import Operation, InputFile, OutputFile
from split.models import SplitConfig
from split.tasks import split_pdf, _extract_range
from conftest import make_multi_page_pdf_bytes

pytestmark = pytest.mark.django_db


def _make_operation_with_file(pages=10):
    operation = Operation.objects.create(type=Operation.TYPE_SPLIT)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    file_path = os.path.join(inputs_dir, 'doc.pdf')
    with open(file_path, 'wb') as f:
        f.write(make_multi_page_pdf_bytes([f'page {p}' for p in range(pages)]))

    InputFile.objects.create(
        operation=operation,
        original_filename='doc.pdf',
        storage_path=file_path,
        order_index=0,
        page_count=pages,
    )
    return operation


def _outputs(operation):
    return list(
        OutputFile.objects.filter(operation=operation).order_by('order_index')
    )


# --- _extract_range (unite pure) ---

def test_extract_range_direct():
    from pypdf import PdfWriter
    input_path_bytes = make_multi_page_pdf_bytes([f'p{p}' for p in range(5)])
    import io
    reader = PdfReader(io.BytesIO(input_path_bytes))

    writer = _extract_range(reader, PdfWriter, 2, 4)
    assert writer is not None
    assert len(writer.pages) == 3


def test_extract_range_clamps_to_bounds():
    from pypdf import PdfWriter
    import io
    reader = PdfReader(io.BytesIO(
        make_multi_page_pdf_bytes([f'p{p}' for p in range(5)])
    ))

    writer = _extract_range(reader, PdfWriter, 0, 100)
    assert len(writer.pages) == 5


def test_extract_range_start_after_end_returns_none():
    from pypdf import PdfWriter
    import io
    reader = PdfReader(io.BytesIO(
        make_multi_page_pdf_bytes([f'p{p}' for p in range(5)])
    ))

    writer = _extract_range(reader, PdfWriter, 100, 200)
    assert writer is None


# --- Mode ranges ---

def test_ranges_single():
    operation = _make_operation_with_file(pages=10)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_RANGES,
        page_ranges=[{'start': 2, 'end': 5}],
    )

    split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
    outputs = _outputs(operation)
    assert len(outputs) == 1
    assert outputs[0].filename == 'pages_2-5.pdf'
    assert outputs[0].page_count == 4
    reader = PdfReader(outputs[0].storage_path)
    assert len(reader.pages) == 4


def test_ranges_multiple_produces_multiple_files():
    operation = _make_operation_with_file(pages=10)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_RANGES,
        page_ranges=[
            {'start': 1, 'end': 3},
            {'start': 4, 'end': 10},
        ],
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert len(outputs) == 2
    assert outputs[0].filename == 'pages_1-3.pdf'
    assert outputs[0].page_count == 3
    assert outputs[1].filename == 'pages_4-10.pdf'
    assert outputs[1].page_count == 7


def test_ranges_overlapping_produces_both_files():
    operation = _make_operation_with_file(pages=10)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_RANGES,
        page_ranges=[
            {'start': 1, 'end': 5},
            {'start': 3, 'end': 8},
        ],
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert len(outputs) == 2
    assert outputs[0].page_count == 5
    assert outputs[1].page_count == 6


def test_ranges_clamped_to_document_bounds():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_RANGES,
        page_ranges=[{'start': 0, 'end': 100}],
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert len(outputs) == 1
    assert outputs[0].page_count == 5


def test_ranges_invalid_range_skipped_others_kept():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_RANGES,
        page_ranges=[
            {'start': 1, 'end': 2},
            {'start': 100, 'end': 200},
        ],
    )

    split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
    outputs = _outputs(operation)
    assert len(outputs) == 1
    assert outputs[0].page_count == 2


def test_ranges_empty_fails():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_RANGES,
        page_ranges=[],
    )

    with pytest.raises(ValueError):
        split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


def test_ranges_all_invalid_fails():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_RANGES,
        page_ranges=[{'start': 100, 'end': 200}],
    )

    with pytest.raises(ValueError):
        split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert "n'a produit aucun fichier" in operation.error_message


# --- Mode every_n_pages ---

def test_every_n_exact_division():
    operation = _make_operation_with_file(pages=10)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_EVERY_N,
        pages_per_split=5,
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert len(outputs) == 2
    assert outputs[0].filename == 'pages_1-5.pdf'
    assert outputs[0].page_count == 5
    assert outputs[1].filename == 'pages_6-10.pdf'
    assert outputs[1].page_count == 5


def test_every_n_uneven_division_last_file_smaller():
    operation = _make_operation_with_file(pages=10)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_EVERY_N,
        pages_per_split=3,
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert len(outputs) == 4
    assert [o.page_count for o in outputs] == [3, 3, 3, 1]


def test_every_n_equals_one_produces_one_file_per_page():
    operation = _make_operation_with_file(pages=4)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_EVERY_N,
        pages_per_split=1,
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert len(outputs) == 4
    assert all(o.page_count == 1 for o in outputs)


def test_every_n_greater_than_total_produces_single_file():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_EVERY_N,
        pages_per_split=100,
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert len(outputs) == 1
    assert outputs[0].page_count == 5


def test_every_n_zero_fails():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_EVERY_N,
        pages_per_split=0,
    )

    with pytest.raises(ValueError):
        split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


def test_every_n_none_fails():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_EVERY_N,
        pages_per_split=None,
    )

    with pytest.raises(ValueError):
        split_pdf(str(operation.id))


# --- Mode page_selection ---

def test_selection_basic():
    operation = _make_operation_with_file(pages=10)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_SELECTION,
        selected_pages=[2, 5, 7],
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert len(outputs) == 1
    assert outputs[0].filename == 'selection.pdf'
    assert outputs[0].page_count == 3


def test_selection_deduplicates_and_sorts():
    operation = _make_operation_with_file(pages=10)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_SELECTION,
        selected_pages=[7, 2, 2, 5, 7],
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert outputs[0].page_count == 3

    reader = PdfReader(outputs[0].storage_path)
    texts = [p.extract_text() for p in reader.pages]
    assert 'page 1' in texts[0]
    assert 'page 4' in texts[1]
    assert 'page 6' in texts[2]


def test_selection_filters_out_of_range_pages():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_SELECTION,
        selected_pages=[1, 0, -1, 999, 3],
    )

    split_pdf(str(operation.id))

    outputs = _outputs(operation)
    assert outputs[0].page_count == 2


def test_selection_no_valid_pages_fails():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_SELECTION,
        selected_pages=[0, 999],
    )

    with pytest.raises(ValueError):
        split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


def test_selection_empty_fails():
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_SELECTION,
        selected_pages=[],
    )

    with pytest.raises(ValueError):
        split_pdf(str(operation.id))


# --- ZIP + errors ---

def test_zip_archive_contains_all_outputs():
    operation = _make_operation_with_file(pages=10)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_EVERY_N,
        pages_per_split=4,
    )

    split_pdf(str(operation.id))

    zip_path = os.path.join(operation.get_work_dir(), 'result.zip')
    assert os.path.exists(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        names = sorted(zf.namelist())
    outputs = _outputs(operation)
    assert names == sorted(o.filename for o in outputs)


def test_no_input_file_fails():
    operation = Operation.objects.create(type=Operation.TYPE_SPLIT)
    SplitConfig.objects.create(operation=operation)

    with pytest.raises(ValueError):
        split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'Aucun fichier' in operation.error_message


def test_rejects_beyond_page_limit(settings):
    settings.PDFLY_MAX_PAGES = 3
    operation = _make_operation_with_file(pages=5)
    SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_RANGES,
        page_ranges=[{'start': 1, 'end': 5}],
    )

    with pytest.raises(ValueError):
        split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'nombre total de pages' in operation.error_message


def test_missing_config_fails():
    operation = _make_operation_with_file(pages=5)

    with pytest.raises(SplitConfig.DoesNotExist):
        split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


def test_invalid_split_mode_fails():
    operation = _make_operation_with_file(pages=5)
    config = SplitConfig.objects.create(operation=operation)
    SplitConfig.objects.filter(id=config.id).update(split_mode='bogus')

    with pytest.raises(ValueError):
        split_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
