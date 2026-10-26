import os
import shutil
import zipfile

import pytest
from pypdf import PdfReader

from core.models import Operation, InputFile, OutputFile
from extract.models import ExtractConfig
from extract.tasks import (
    _pages_in_range,
    extract_text,
    extract_searchable_pdf,
    extract_images,
)
from conftest import (
    make_pdf_bytes, make_multi_page_pdf_bytes, make_permissions_only_pdf_bytes,
)

pytestmark = pytest.mark.django_db

DOCS_TEST = '/Users/apple/Projects/PDFLy/docs_test'
# Documents reels avec une couche texte numerique (extraction directe).
DIGITAL_DOC = os.path.join(
    DOCS_TEST, 'Application summary | TLScontact Yaoundé.pdf'
)
# Documents reels scannes, sans couche texte (necessitent l'OCR).
SCANNED_DOC = os.path.join(DOCS_TEST, 'Résultat langue.pdf')
SCANNED_DOC_2 = os.path.join(DOCS_TEST, 'Passport.pdf')


def _make_operation(input_paths, config_kwargs=None):
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    for idx, src_path in enumerate(input_paths):
        dst_path = os.path.join(inputs_dir, f'doc{idx}.pdf')
        shutil.copy(src_path, dst_path)
        InputFile.objects.create(
            operation=operation,
            original_filename=os.path.basename(src_path),
            storage_path=dst_path,
            order_index=idx,
            page_count=len(PdfReader(dst_path).pages),
        )

    ExtractConfig.objects.create(operation=operation, **(config_kwargs or {}))
    return operation


def _make_operation_from_bytes(pdf_bytes_list, config_kwargs=None):
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    for idx, content in enumerate(pdf_bytes_list):
        dst_path = os.path.join(inputs_dir, f'doc{idx}.pdf')
        with open(dst_path, 'wb') as f:
            f.write(content)
        InputFile.objects.create(
            operation=operation,
            original_filename=f'doc{idx}.pdf',
            storage_path=dst_path,
            order_index=idx,
            page_count=len(PdfReader(dst_path).pages),
        )

    ExtractConfig.objects.create(operation=operation, **(config_kwargs or {}))
    return operation


# --- _pages_in_range ---

def test_pages_in_range_empty_means_all():
    assert _pages_in_range(5, []) == [1, 2, 3, 4, 5]


def test_pages_in_range_single_range():
    assert _pages_in_range(10, [{'start': 2, 'end': 4}]) == [2, 3, 4]


def test_pages_in_range_multiple_ranges_union_sorted():
    result = _pages_in_range(
        10, [{'start': 5, 'end': 6}, {'start': 1, 'end': 2}]
    )
    assert result == [1, 2, 5, 6]


def test_pages_in_range_clamped_to_bounds():
    assert _pages_in_range(3, [{'start': 0, 'end': 100}]) == [1, 2, 3]


def test_pages_in_range_overlapping_deduplicated():
    result = _pages_in_range(
        10, [{'start': 1, 'end': 3}, {'start': 2, 'end': 4}]
    )
    assert result == [1, 2, 3, 4]


# --- extract_text : mode classique ---

def test_extract_text_classic_digital_document():
    operation = _make_operation(
        [DIGITAL_DOC],
        {'extract_mode': ExtractConfig.MODE_TEXT_CLASSIC},
    )

    extract_text(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    config = ExtractConfig.objects.get(operation=operation)
    assert config.text_found is True
    assert config.ocr_pages_count is None

    result_path = os.path.join(operation.get_work_dir(), 'result.txt')
    with open(result_path, encoding='utf-8') as f:
        content = f.read()
    assert len(content.strip()) > 0


def test_extract_text_classic_scanned_document_finds_no_text():
    """Le mode classique ne doit jamais declencher l'OCR, meme sur un
    document scanne sans couche texte."""
    operation = _make_operation(
        [SCANNED_DOC],
        {'extract_mode': ExtractConfig.MODE_TEXT_CLASSIC},
    )

    extract_text(str(operation.id))

    config = ExtractConfig.objects.get(operation=operation)
    assert config.text_found is False
    assert config.ocr_pages_count is None

    result_path = os.path.join(operation.get_work_dir(), 'result.txt')
    with open(result_path, encoding='utf-8') as f:
        content = f.read()
    assert content.strip() == ''


# --- extract_text : mode OCR automatique ---

def test_extract_text_auto_ocr_scanned_document_uses_real_ocr():
    operation = _make_operation(
        [SCANNED_DOC],
        {
            'extract_mode': ExtractConfig.MODE_TEXT_AUTO_OCR,
            'ocr_language': 'fra',
        },
    )

    extract_text(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    config = ExtractConfig.objects.get(operation=operation)
    assert config.text_found is True
    assert config.ocr_pages_count == 1

    result_path = os.path.join(operation.get_work_dir(), 'result.txt')
    with open(result_path, encoding='utf-8') as f:
        content = f.read()
    assert 'CANDIDAT' in content.upper()


def test_extract_text_auto_ocr_digital_document_skips_ocr():
    """Un document disposant deja d'une couche texte ne doit jamais
    declencher l'OCR, meme en mode automatique."""
    operation = _make_operation(
        [DIGITAL_DOC],
        {'extract_mode': ExtractConfig.MODE_TEXT_AUTO_OCR},
    )

    extract_text(str(operation.id))

    config = ExtractConfig.objects.get(operation=operation)
    assert config.text_found is True
    assert config.ocr_pages_count == 0


def test_extract_text_auto_ocr_mixed_documents_only_ocrs_scanned_pages():
    """Cas central du mode 2 : sur un lot mixte, seules les pages
    reellement scannees doivent declencher l'OCR ; les pages numeriques
    doivent etre extraites directement (rapide)."""
    operation = _make_operation(
        [DIGITAL_DOC, SCANNED_DOC],
        {'extract_mode': ExtractConfig.MODE_TEXT_AUTO_OCR},
    )

    extract_text(str(operation.id))

    config = ExtractConfig.objects.get(operation=operation)
    assert config.text_found is True
    # DIGITAL_DOC a 2 pages numeriques (aucune OCR), SCANNED_DOC a 1 page
    # scannee (necessite l'OCR) : exactement 1 page OCRisee au total.
    assert config.ocr_pages_count == 1

    result_path = os.path.join(operation.get_work_dir(), 'result.txt')
    with open(result_path, encoding='utf-8') as f:
        content = f.read()
    assert 'CANDIDAT' in content.upper()


# --- extract_text : format de sortie ---

def test_extract_text_docx_format_produces_valid_document():
    from docx import Document

    operation = _make_operation(
        [DIGITAL_DOC],
        {
            'extract_mode': ExtractConfig.MODE_TEXT_CLASSIC,
            'output_format': ExtractConfig.FORMAT_DOCX,
        },
    )

    extract_text(str(operation.id))

    result_path = os.path.join(operation.get_work_dir(), 'result.docx')
    assert os.path.exists(result_path)
    doc = Document(result_path)
    full_text = '\n'.join(p.text for p in doc.paragraphs)
    assert len(full_text.strip()) > 0


def test_extract_text_docx_no_text_found_has_placeholder():
    from docx import Document

    operation = _make_operation(
        [SCANNED_DOC],
        {
            'extract_mode': ExtractConfig.MODE_TEXT_CLASSIC,
            'output_format': ExtractConfig.FORMAT_DOCX,
        },
    )

    extract_text(str(operation.id))

    result_path = os.path.join(operation.get_work_dir(), 'result.docx')
    doc = Document(result_path)
    full_text = '\n'.join(p.text for p in doc.paragraphs)
    assert 'Aucun texte' in full_text


# --- extract_text : page_range ---

def test_extract_text_respects_page_range():
    content = make_multi_page_pdf_bytes(['Alpha', 'Beta', 'Gamma'])
    operation = _make_operation_from_bytes(
        [content],
        {
            'extract_mode': ExtractConfig.MODE_TEXT_CLASSIC,
            'page_range': [{'start': 2, 'end': 2}],
        },
    )

    extract_text(str(operation.id))

    result_path = os.path.join(operation.get_work_dir(), 'result.txt')
    with open(result_path, encoding='utf-8') as f:
        content_out = f.read()
    assert 'Beta' in content_out
    assert 'Alpha' not in content_out
    assert 'Gamma' not in content_out


# --- extract_text : erreurs ---

def test_extract_text_rejects_beyond_page_limit(settings):
    settings.PDFLY_MAX_PAGES = 1
    operation = _make_operation(
        [DIGITAL_DOC], {'extract_mode': ExtractConfig.MODE_TEXT_CLASSIC}
    )

    with pytest.raises(ValueError):
        extract_text(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'nombre total de pages' in operation.error_message


def test_extract_text_no_input_files_fails():
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    ExtractConfig.objects.create(operation=operation)

    with pytest.raises(ValueError):
        extract_text(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'Aucun fichier' in operation.error_message


def test_extract_text_missing_config_fails():
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)
    file_path = os.path.join(inputs_dir, 'doc.pdf')
    with open(file_path, 'wb') as f:
        f.write(make_pdf_bytes())
    InputFile.objects.create(
        operation=operation, original_filename='doc.pdf',
        storage_path=file_path, order_index=0,
    )

    with pytest.raises(ExtractConfig.DoesNotExist):
        extract_text(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


# --- extract_searchable_pdf (mode 3) ---

@pytest.mark.parametrize('algorithm', ['AES-128', 'AES-256'])
def test_searchable_pdf_accepts_permissions_only_without_changing_source(algorithm):
    original = make_permissions_only_pdf_bytes(algorithm)
    operation = _make_operation_from_bytes(
        [original], {'extract_mode': ExtractConfig.MODE_SEARCHABLE_PDF},
    )

    extract_searchable_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
    reader = PdfReader(os.path.join(operation.get_work_dir(), 'result.pdf'))
    assert 'Test content' in reader.pages[0].extract_text()
    source = InputFile.objects.get(operation=operation)
    with open(source.storage_path, 'rb') as file:
        assert file.read() == original
    assert not any(
        name.startswith('ocr_input_') for name in os.listdir(operation.get_work_dir())
    )


def test_searchable_pdf_cleans_decrypted_copy_on_failure(monkeypatch):
    original = make_permissions_only_pdf_bytes()
    operation = _make_operation_from_bytes(
        [original], {'extract_mode': ExtractConfig.MODE_SEARCHABLE_PDF},
    )

    def fail_ocr(input_path, *args, **kwargs):
        assert not PdfReader(input_path).is_encrypted
        raise RuntimeError('OCR test failure')

    monkeypatch.setattr('ocrmypdf.ocr', fail_ocr)
    with pytest.raises(RuntimeError, match='OCR test failure'):
        extract_searchable_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert not any(
        name.startswith('ocr_input_') for name in os.listdir(operation.get_work_dir())
    )
    source = InputFile.objects.get(operation=operation)
    with open(source.storage_path, 'rb') as file:
        assert file.read() == original

def test_extract_searchable_pdf_scanned_document_becomes_searchable():
    operation = _make_operation(
        [SCANNED_DOC], {'extract_mode': ExtractConfig.MODE_SEARCHABLE_PDF}
    )

    extract_searchable_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    config = ExtractConfig.objects.get(operation=operation)
    assert config.text_found is True
    assert config.ocr_pages_count == 1

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert len(reader.pages) == 1
    text = reader.pages[0].extract_text()
    assert 'CANDIDAT' in text.upper()


def test_extract_searchable_pdf_preserves_existing_text_layer():
    """skip_text=True : un document deja numerique ne doit pas etre
    re-OCRise, sa couche texte d'origine doit etre preservee telle
    quelle."""
    operation = _make_operation(
        [DIGITAL_DOC], {'extract_mode': ExtractConfig.MODE_SEARCHABLE_PDF}
    )

    extract_searchable_pdf(str(operation.id))

    config = ExtractConfig.objects.get(operation=operation)
    assert config.ocr_pages_count == 0

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert len(reader.pages) == 2


def test_extract_searchable_pdf_combines_multiple_files():
    operation = _make_operation(
        [SCANNED_DOC, SCANNED_DOC_2],
        {'extract_mode': ExtractConfig.MODE_SEARCHABLE_PDF},
    )

    extract_searchable_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    # SCANNED_DOC (1 page) + SCANNED_DOC_2/Passport (1 page) = 2 pages.
    assert len(reader.pages) == 2

    config = ExtractConfig.objects.get(operation=operation)
    assert config.ocr_pages_count == 2


def test_extract_searchable_pdf_rejects_beyond_page_limit(settings):
    settings.PDFLY_MAX_PAGES = 0
    operation = _make_operation(
        [SCANNED_DOC], {'extract_mode': ExtractConfig.MODE_SEARCHABLE_PDF}
    )

    with pytest.raises(ValueError):
        extract_searchable_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'nombre total de pages' in operation.error_message


def test_extract_searchable_pdf_no_input_files_fails():
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    ExtractConfig.objects.create(
        operation=operation, extract_mode=ExtractConfig.MODE_SEARCHABLE_PDF
    )

    with pytest.raises(ValueError):
        extract_searchable_pdf(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


# --- extract_images (mode Images) ---

def test_extract_images_from_scanned_documents():
    operation = _make_operation(
        [SCANNED_DOC, SCANNED_DOC_2],
        {'extract_mode': ExtractConfig.MODE_IMAGES},
    )

    extract_images(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    config = ExtractConfig.objects.get(operation=operation)
    assert config.image_count == 2

    outputs = list(
        OutputFile.objects.filter(operation=operation).order_by('order_index')
    )
    assert len(outputs) == 2
    for out in outputs:
        assert os.path.exists(out.storage_path)
        assert out.filename.endswith('.jpg')

    zip_path = os.path.join(operation.get_work_dir(), 'result.zip')
    assert os.path.exists(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        assert sorted(zf.namelist()) == sorted(o.filename for o in outputs)


def test_extract_images_no_images_found_no_zip_no_error():
    content = make_pdf_bytes('Texte sans aucune image')
    operation = _make_operation_from_bytes(
        [content], {'extract_mode': ExtractConfig.MODE_IMAGES}
    )

    extract_images(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    config = ExtractConfig.objects.get(operation=operation)
    assert config.image_count == 0

    zip_path = os.path.join(operation.get_work_dir(), 'result.zip')
    assert not os.path.exists(zip_path)


def test_extract_images_respects_page_range():
    """page_range s'applique independamment a chaque fichier (voir
    _pages_in_range) : une plage ne couvrant la page 2 exclut totalement
    les deux documents de test, qui n'ont qu'une seule page chacun."""
    operation = _make_operation(
        [SCANNED_DOC, SCANNED_DOC_2],
        {
            'extract_mode': ExtractConfig.MODE_IMAGES,
            'page_range': [{'start': 2, 'end': 2}],
        },
    )
    extract_images(str(operation.id))

    config = ExtractConfig.objects.get(operation=operation)
    assert config.image_count == 0


def test_extract_images_rejects_beyond_page_limit(settings):
    settings.PDFLY_MAX_PAGES = 0
    operation = _make_operation(
        [SCANNED_DOC], {'extract_mode': ExtractConfig.MODE_IMAGES}
    )

    with pytest.raises(ValueError):
        extract_images(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'nombre total de pages' in operation.error_message


def test_extract_images_no_input_files_fails():
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    ExtractConfig.objects.create(
        operation=operation, extract_mode=ExtractConfig.MODE_IMAGES
    )

    with pytest.raises(ValueError):
        extract_images(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
