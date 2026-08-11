import io
import os
import zipfile
from unittest.mock import patch

import pytest
from pypdf import PdfReader, PdfWriter

from core.models import Operation, InputFile, OutputFile
from compress.models import CompressionConfig
from compress.tasks import compress_pdfs
from compress import jbig2 as jbig2_module
from conftest import (
    make_multi_page_pdf_bytes,
    make_jbig2_pdf_bytes,
    make_jbig2_pdf_bytes_independent,
)

pytestmark = pytest.mark.django_db

requires_jbig2enc = pytest.mark.skipif(
    not jbig2_module.is_jbig2enc_available(),
    reason='jbig2enc (binaire jbig2) non installe sur cette machine',
)


def _make_operation_with_files(pages_per_file=(2,), level=CompressionConfig.LEVEL_BALANCED):
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    total_size = 0
    for i, pages in enumerate(pages_per_file):
        file_path = os.path.join(inputs_dir, f'doc{i}.pdf')
        content = make_multi_page_pdf_bytes([f'doc{i} page {p}' for p in range(pages)])
        with open(file_path, 'wb') as f:
            f.write(content)
        total_size += len(content)
        InputFile.objects.create(
            operation=operation,
            original_filename=f'doc{i}.pdf',
            storage_path=file_path,
            order_index=i,
            page_count=pages,
        )

    CompressionConfig.objects.create(
        operation=operation,
        compression_level=level,
        original_size_bytes=total_size,
    )
    return operation


@pytest.mark.parametrize('level', [
    CompressionConfig.LEVEL_LOW,
    CompressionConfig.LEVEL_BALANCED,
    CompressionConfig.LEVEL_MAXIMUM,
    CompressionConfig.LEVEL_LOSSLESS,
])
def test_compress_single_file_all_levels(level):
    operation = _make_operation_with_files(pages_per_file=(3,), level=level)

    compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    assert os.path.exists(result_path)
    reader = PdfReader(result_path)
    assert len(reader.pages) == 3

    config = CompressionConfig.objects.get(operation=operation)
    assert config.compressed_size_bytes == os.path.getsize(result_path)
    assert config.compressed_size_bytes > 0


def test_compress_falls_back_to_original_if_result_is_larger():
    """Regression : trouve via test e2e sur un vrai scan encode en JBIG2
    (tres compact), que Ghostscript ne sait pas reecrire tel quel et
    ressort systematiquement plus gros. Le resultat livre ne doit jamais
    depasser la taille d'origine."""
    operation = _make_operation_with_files(pages_per_file=(1,))
    input_file = InputFile.objects.get(operation=operation)
    original_size = os.path.getsize(input_file.storage_path)

    def _inflate(src, dst, level, timeout):
        with open(dst, 'wb') as f:
            f.write(b'0' * (original_size * 2))

    with patch('core.utils.compress_with_ghostscript', side_effect=_inflate):
        compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    assert os.path.getsize(result_path) == original_size

    config = CompressionConfig.objects.get(operation=operation)
    assert config.compressed_size_bytes == original_size


def test_compress_multiple_files_produces_zip():
    operation = _make_operation_with_files(pages_per_file=(1, 2))

    compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    work_dir = operation.get_work_dir()
    zip_path = os.path.join(work_dir, 'result.zip')
    assert os.path.exists(zip_path)
    assert not os.path.exists(os.path.join(work_dir, 'result.pdf'))

    with zipfile.ZipFile(zip_path) as zf:
        names = sorted(zf.namelist())
    assert names == ['compressed_doc0.pdf', 'compressed_doc1.pdf']

    outputs = list(OutputFile.objects.filter(operation=operation).order_by('order_index'))
    assert len(outputs) == 2
    assert outputs[0].filename == 'compressed_doc0.pdf'
    assert outputs[1].filename == 'compressed_doc1.pdf'

    config = CompressionConfig.objects.get(operation=operation)
    expected_total = sum(os.path.getsize(o.storage_path) for o in outputs)
    assert config.compressed_size_bytes == expected_total


def test_compress_no_input_files_fails():
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    CompressionConfig.objects.create(operation=operation)

    with pytest.raises(ValueError):
        compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'Aucun fichier' in operation.error_message


def test_compress_missing_config_fails():
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)
    file_path = os.path.join(inputs_dir, 'doc.pdf')
    with open(file_path, 'wb') as f:
        f.write(make_multi_page_pdf_bytes(['content']))
    InputFile.objects.create(
        operation=operation,
        original_filename='doc.pdf',
        storage_path=file_path,
        order_index=0,
    )

    with pytest.raises(CompressionConfig.DoesNotExist):
        compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


def test_compress_missing_file_on_disk_fails():
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    CompressionConfig.objects.create(operation=operation)
    InputFile.objects.create(
        operation=operation,
        original_filename='ghost.pdf',
        storage_path='/nonexistent/ghost.pdf',
        order_index=0,
    )

    with pytest.raises(RuntimeError):
        compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


def test_compress_ghostscript_unavailable_fails():
    operation = _make_operation_with_files(
        pages_per_file=(1,), level=CompressionConfig.LEVEL_BALANCED
    )

    with patch('core.utils.shutil.which', return_value=None):
        with pytest.raises(RuntimeError):
            compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'Ghostscript' in operation.error_message


def test_compress_lossless_does_not_require_ghostscript():
    operation = _make_operation_with_files(
        pages_per_file=(2,), level=CompressionConfig.LEVEL_LOSSLESS
    )

    with patch('core.utils.shutil.which', return_value=None):
        compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS


# --- Sous-module de recompression JBIG2 (compress/jbig2.py) ---

def _make_operation_with_jbig2_file(page_texts, independent=False):
    """independent=True genere des pages encodees en JBIG2 chacune de
    facon independante (sans dictionnaire de symboles partage) : le cas
    "naif" que le sous-module peut reellement ameliorer. independent=False
    (par defaut) genere des pages deja encodees ensemble avec un
    dictionnaire partage : le cas d'un document deja optimise (a l'image
    du livre reel ayant motive ce sous-module), pour lequel le
    reencodage n'apporte rien et le garde-fou de non-regression doit
    s'appliquer."""
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    generator = (
        make_jbig2_pdf_bytes_independent if independent
        else make_jbig2_pdf_bytes
    )
    content = generator(page_texts)
    file_path = os.path.join(inputs_dir, 'scan.pdf')
    with open(file_path, 'wb') as f:
        f.write(content)

    InputFile.objects.create(
        operation=operation,
        original_filename='scan.pdf',
        storage_path=file_path,
        order_index=0,
        page_count=len(page_texts),
    )
    CompressionConfig.objects.create(
        operation=operation,
        compression_level=CompressionConfig.LEVEL_BALANCED,
        original_size_bytes=len(content),
    )
    return operation


@requires_jbig2enc
def test_compress_triggers_jbig2_submodule_for_scanned_document():
    """Cas 'naif' (pages JBIG2 encodees independamment, contenu repete) :
    le reencodage groupe avec dictionnaire de symboles partage produit un
    gain reel, used_jbig2_reencoding doit passer a True."""
    operation = _make_operation_with_jbig2_file(
        ['REPEATED TEXT'] * 8, independent=True
    )

    compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    config = CompressionConfig.objects.get(operation=operation)
    assert config.used_jbig2_reencoding is True
    assert config.compressed_size_bytes < config.original_size_bytes

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert len(reader.pages) == 8


@requires_jbig2enc
def test_compress_jbig2_submodule_safe_noop_for_already_optimal_document():
    """Cas d'un document deja optimise (dictionnaire de symboles deja
    partage entre les pages, a l'image du livre reel ayant motive ce
    sous-module) : le reencodage n'apporte rien de plus, le garde-fou de
    non-regression restaure l'original, used_jbig2_reencoding reste
    False. Documente le comportement reel observe lors de la
    verification e2e sur un vrai scan de 677 pages."""
    operation = _make_operation_with_jbig2_file(
        ['Alpha', 'Beta', 'Gamma'], independent=False
    )
    input_file = InputFile.objects.get(operation=operation)
    original_size = os.path.getsize(input_file.storage_path)

    compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    config = CompressionConfig.objects.get(operation=operation)
    assert config.compressed_size_bytes == original_size


def test_compress_jbig2_submodule_not_triggered_for_text_document():
    operation = _make_operation_with_files(
        pages_per_file=(3,), level=CompressionConfig.LEVEL_BALANCED
    )

    compress_pdfs(str(operation.id))

    config = CompressionConfig.objects.get(operation=operation)
    assert config.used_jbig2_reencoding is False


@requires_jbig2enc
def test_compress_jbig2_submodule_disabled_below_threshold():
    """1 page JBIG2 sur 4 : sous le seuil de declenchement (50%)."""
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    jbig2_bytes = make_jbig2_pdf_bytes(['Scan'])
    text_bytes = make_multi_page_pdf_bytes(['A', 'B', 'C'])

    writer = PdfWriter()
    writer.add_page(PdfReader(io.BytesIO(jbig2_bytes)).pages[0])
    for p in PdfReader(io.BytesIO(text_bytes)).pages:
        writer.add_page(p)
    file_path = os.path.join(inputs_dir, 'mixed.pdf')
    with open(file_path, 'wb') as f:
        writer.write(f)

    InputFile.objects.create(
        operation=operation, original_filename='mixed.pdf',
        storage_path=file_path, order_index=0, page_count=4,
    )
    CompressionConfig.objects.create(
        operation=operation,
        compression_level=CompressionConfig.LEVEL_BALANCED,
        original_size_bytes=os.path.getsize(file_path),
    )

    compress_pdfs(str(operation.id))

    config = CompressionConfig.objects.get(operation=operation)
    assert config.used_jbig2_reencoding is False


@requires_jbig2enc
def test_compress_jbig2_submodule_disabled_when_jbig2enc_unavailable():
    operation = _make_operation_with_jbig2_file(['Alpha', 'Beta', 'Gamma'])

    with patch('compress.jbig2.is_jbig2enc_available', return_value=False):
        compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    config = CompressionConfig.objects.get(operation=operation)
    assert config.used_jbig2_reencoding is False


@requires_jbig2enc
def test_compress_jbig2_submodule_failure_falls_back_silently():
    operation = _make_operation_with_jbig2_file(['Alpha', 'Beta', 'Gamma'])

    with patch(
        'compress.jbig2.compress_with_jbig2_submodule',
        side_effect=RuntimeError('boom'),
    ):
        compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    config = CompressionConfig.objects.get(operation=operation)
    assert config.used_jbig2_reencoding is False


@requires_jbig2enc
def test_compress_jbig2_flag_aggregates_across_multiple_files():
    """Un seul fichier du lot declenchant le sous-module suffit a mettre
    le flag global a True (regression : un fichier suivant qui ne
    declenche pas ne doit pas l'effacer)."""
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    jbig2_bytes = make_jbig2_pdf_bytes_independent(['REPEATED TEXT'] * 8)
    file1 = os.path.join(inputs_dir, 'scan.pdf')
    with open(file1, 'wb') as f:
        f.write(jbig2_bytes)

    text_bytes = make_multi_page_pdf_bytes(['A', 'B'])
    file2 = os.path.join(inputs_dir, 'text.pdf')
    with open(file2, 'wb') as f:
        f.write(text_bytes)

    InputFile.objects.create(
        operation=operation, original_filename='scan.pdf',
        storage_path=file1, order_index=0, page_count=8,
    )
    InputFile.objects.create(
        operation=operation, original_filename='text.pdf',
        storage_path=file2, order_index=1, page_count=2,
    )
    CompressionConfig.objects.create(
        operation=operation,
        compression_level=CompressionConfig.LEVEL_BALANCED,
        original_size_bytes=len(jbig2_bytes) + len(text_bytes),
    )

    compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
    config = CompressionConfig.objects.get(operation=operation)
    assert config.used_jbig2_reencoding is True


@requires_jbig2enc
def test_compress_jbig2_flag_false_when_reencoding_is_larger():
    """Regression : trouve en verifiant le sous-module sur un vrai livre
    scanne (677 pages) deja encode avec un dictionnaire de symboles JBIG2
    partage efficace - le reencodage peut reussir sans erreur tout en
    produisant un resultat plus gros que l'original. Dans ce cas, le
    garde-fou de non-regression restaure l'original, et used_jbig2_reencoding
    doit rester False : le sous-module s'est execute, mais son resultat
    n'est pas ce qui a ete livre a l'utilisateur."""
    operation = _make_operation_with_jbig2_file(['Alpha', 'Beta', 'Gamma'])
    input_file = InputFile.objects.get(operation=operation)
    original_size = os.path.getsize(input_file.storage_path)

    def _fake_submodule_producing_larger_file(
        src, dst, jbig2_pages, total_pages, compress_fn, timeout
    ):
        with open(dst, 'wb') as f:
            f.write(b'0' * (original_size * 2))

    with patch(
        'compress.jbig2.compress_with_jbig2_submodule',
        side_effect=_fake_submodule_producing_larger_file,
    ):
        compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    assert os.path.getsize(result_path) == original_size

    config = CompressionConfig.objects.get(operation=operation)
    assert config.used_jbig2_reencoding is False


@requires_jbig2enc
def test_compress_jbig2_submodule_skipped_beyond_max_pages():
    """Un document dont le nombre de pages JBIG2 depasse
    jbig2.JBIG2_MAX_PAGES ne doit jamais tenter le sous-module, meme si
    la proportion de pages JBIG2 est de 100%."""
    operation = _make_operation_with_jbig2_file(['Alpha', 'Beta', 'Gamma'])

    with patch.object(jbig2_module, 'JBIG2_MAX_PAGES', 2):
        compress_pdfs(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
    config = CompressionConfig.objects.get(operation=operation)
    assert config.used_jbig2_reencoding is False
