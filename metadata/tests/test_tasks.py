import os
import shutil
import zipfile

import pytest
import pikepdf
from pypdf import PdfReader

from core.models import Operation, InputFile, OutputFile
from metadata.models import MetadataConfig
from metadata.tasks import read_original_metadata, rewrite_metadata
from conftest import make_pdf_bytes

pytestmark = pytest.mark.django_db

DIGITAL_DOC_WITH_METADATA = (
    '/Users/apple/Projects/PDFLy/docs_test/'
    'Application summary | TLScontact Yaoundé.pdf'
)


def _make_pdf_with_metadata(path, **fields):
    with open(path, 'wb') as f:
        f.write(make_pdf_bytes('Contenu de test'))
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        for key, value in fields.items():
            pdf.docinfo[f'/{key}'] = value
        pdf.save(path)


def _make_operation_with_file(tmp_path, filename='doc.pdf', **metadata_fields):
    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    file_path = os.path.join(inputs_dir, filename)
    _make_pdf_with_metadata(file_path, **metadata_fields)

    InputFile.objects.create(
        operation=operation, original_filename=filename,
        storage_path=file_path, order_index=0, page_count=1,
    )
    return operation, file_path


# --- read_original_metadata ---

def test_read_original_metadata_full_set(tmp_path):
    path = tmp_path / 'doc.pdf'
    _make_pdf_with_metadata(
        str(path), Title='Mon titre', Author='Jean Dupont',
        Subject='Un sujet', Keywords='mot1, mot2', Creator='ReportLab',
        Producer='ReportLab PDF Library',
    )

    result = read_original_metadata(str(path))

    assert result['title'] == 'Mon titre'
    assert result['author'] == 'Jean Dupont'
    assert result['subject'] == 'Un sujet'
    assert result['keywords'] == 'mot1, mot2'
    assert result['creator'] == 'ReportLab'
    assert result['producer'] == 'ReportLab PDF Library'


def test_read_original_metadata_empty_docinfo(tmp_path):
    path = tmp_path / 'doc.pdf'
    with open(path, 'wb') as f:
        f.write(make_pdf_bytes())
    # reportlab renseigne par defaut plusieurs champs (Title="untitled",
    # Author="anonymous", etc.) : on vide entierement /Info pour tester
    # le cas reellement vide (aucun champ renseigne du tout).
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        if '/Info' in pdf.trailer:
            del pdf.trailer['/Info']
        pdf.save(path)

    result = read_original_metadata(str(path))

    # Absence totale de dictionnaire /Info : dictionnaire vide plutot
    # qu'une exception ou des champs a une valeur par defaut silencieuse.
    assert result == {}


def test_read_original_metadata_real_document():
    """Verifie sur un document reel varie (titre, auteur, createur,
    producteur et dates tous renseignes) plutot que sur un seul champ a
    la fois."""
    result = read_original_metadata(DIGITAL_DOC_WITH_METADATA)

    assert result['title'] == 'Application summary | TLScontact Yaoundé'
    assert result['creator'] == 'Safari'
    assert 'PDFContext' in result['producer']
    assert result['creation_date'] is not None
    assert result['author'] is not None


# --- rewrite_metadata : modification champ par champ ---

def test_rewrite_updates_only_touched_fields(tmp_path):
    operation, file_path = _make_operation_with_file(
        tmp_path, Title='Ancien titre', Author='Ancien auteur',
        Producer='Logiciel Original',
    )
    MetadataConfig.objects.create(
        operation=operation, clear_all=False, new_title='Nouveau titre',
    )

    rewrite_metadata(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    with pikepdf.open(result_path) as pdf:
        info = pdf.docinfo
        assert str(info['/Title']) == 'Nouveau titre'
        # Champs non touches : doivent rester inchanges.
        assert str(info['/Author']) == 'Ancien auteur'
        assert str(info['/Producer']) == 'Logiciel Original'


def test_rewrite_updates_multiple_fields(tmp_path):
    operation, file_path = _make_operation_with_file(
        tmp_path, Title='X', Author='Y',
    )
    MetadataConfig.objects.create(
        operation=operation, clear_all=False,
        new_title='T2', new_author='A2', new_subject='S2',
        new_keywords='K2',
    )

    rewrite_metadata(str(operation.id))

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    with pikepdf.open(result_path) as pdf:
        info = pdf.docinfo
        assert str(info['/Title']) == 'T2'
        assert str(info['/Author']) == 'A2'
        assert str(info['/Subject']) == 'S2'
        assert str(info['/Keywords']) == 'K2'


def test_rewrite_no_fields_set_leaves_metadata_untouched(tmp_path):
    """Configuration sans clear_all et sans aucun champ renseigne : le
    document ne doit subir aucune modification de ses metadonnees."""
    operation, file_path = _make_operation_with_file(
        tmp_path, Title='Titre original', Producer='Original',
    )
    MetadataConfig.objects.create(operation=operation, clear_all=False)

    rewrite_metadata(str(operation.id))

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    with pikepdf.open(result_path) as pdf:
        info = pdf.docinfo
        assert str(info['/Title']) == 'Titre original'
        assert str(info['/Producer']) == 'Original'


# --- rewrite_metadata : suppression totale ---

def test_rewrite_clear_all_removes_info_dict(tmp_path):
    operation, file_path = _make_operation_with_file(
        tmp_path, Title='A effacer', Author='Aussi',
        Producer='Et aussi', Creator='Et encore',
    )
    MetadataConfig.objects.create(operation=operation, clear_all=True)

    rewrite_metadata(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    with pikepdf.open(result_path) as pdf:
        assert '/Info' not in pdf.trailer

    # Verification independante via pypdf : aucune metadonnee lisible.
    reader = PdfReader(result_path)
    assert not reader.metadata or dict(reader.metadata) == {}


def test_rewrite_clear_all_ignores_field_values_even_if_provided(tmp_path):
    """Priorite de clear_all sur toute valeur de champ fournie en meme
    temps (section 2.8 de la spec)."""
    operation, file_path = _make_operation_with_file(tmp_path, Title='X')
    MetadataConfig.objects.create(
        operation=operation, clear_all=True, new_title='Ce titre est ignore',
    )

    rewrite_metadata(str(operation.id))

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    with pikepdf.open(result_path) as pdf:
        assert '/Info' not in pdf.trailer


def test_rewrite_clear_all_removes_xmp_metadata_stream(tmp_path):
    """Le seul document reel fourni portant un flux XMP /Metadata embarque
    (contrairement aux PDF synthetiques reportlab) : verifie que clear_all
    le retire reellement, pas seulement le dictionnaire /Info."""
    with pikepdf.open(
        '/Users/apple/Projects/PDFLy/docs_test/'
        'Le Livre Des Morts Des Anciens egyptiens.pdf'
    ) as pdf:
        assert '/Metadata' in pdf.Root

    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)
    file_path = os.path.join(inputs_dir, 'doc.pdf')
    shutil.copy(
        '/Users/apple/Projects/PDFLy/docs_test/'
        'Le Livre Des Morts Des Anciens egyptiens.pdf',
        file_path,
    )
    InputFile.objects.create(
        operation=operation, original_filename='doc.pdf',
        storage_path=file_path, order_index=0,
    )
    MetadataConfig.objects.create(operation=operation, clear_all=True)

    rewrite_metadata(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    with pikepdf.open(result_path) as pdf:
        assert '/Metadata' not in pdf.Root
        assert '/Info' not in pdf.trailer


def test_rewrite_clear_all_preserves_page_content(tmp_path):
    """La suppression des metadonnees ne doit jamais alterer le contenu
    visuel du document (section 2.8)."""
    operation, file_path = _make_operation_with_file(tmp_path, Title='X')
    MetadataConfig.objects.create(operation=operation, clear_all=True)

    rewrite_metadata(str(operation.id))

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert len(reader.pages) == 1
    assert 'Contenu de test' in reader.pages[0].extract_text()


# --- rewrite_metadata : multi-fichiers ---

def test_rewrite_multiple_files_produces_zip_all_updated(tmp_path):
    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    for i in range(3):
        path = os.path.join(inputs_dir, f'doc{i}.pdf')
        _make_pdf_with_metadata(path, Title=f'Original {i}')
        InputFile.objects.create(
            operation=operation, original_filename=f'doc{i}.pdf',
            storage_path=path, order_index=i,
        )

    MetadataConfig.objects.create(
        operation=operation, clear_all=False, new_title='Titre commun',
    )

    rewrite_metadata(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    work_dir = operation.get_work_dir()
    zip_path = os.path.join(work_dir, 'result.zip')
    assert os.path.exists(zip_path)
    assert not os.path.exists(os.path.join(work_dir, 'result.pdf'))

    outputs = list(
        OutputFile.objects.filter(operation=operation).order_by('order_index')
    )
    assert len(outputs) == 3

    with zipfile.ZipFile(zip_path) as zf:
        assert sorted(zf.namelist()) == sorted(o.filename for o in outputs)

    for out in outputs:
        with pikepdf.open(out.storage_path) as pdf:
            assert str(pdf.docinfo['/Title']) == 'Titre commun'


def test_rewrite_multiple_files_clear_all_clears_each_independently(tmp_path):
    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    for i in range(2):
        path = os.path.join(inputs_dir, f'doc{i}.pdf')
        _make_pdf_with_metadata(
            path, Title=f'Original {i}', Author=f'Auteur {i}'
        )
        InputFile.objects.create(
            operation=operation, original_filename=f'doc{i}.pdf',
            storage_path=path, order_index=i,
        )

    MetadataConfig.objects.create(operation=operation, clear_all=True)

    rewrite_metadata(str(operation.id))

    outputs = list(
        OutputFile.objects.filter(operation=operation).order_by('order_index')
    )
    for out in outputs:
        with pikepdf.open(out.storage_path) as pdf:
            assert '/Info' not in pdf.trailer


# --- Erreurs ---

def test_rewrite_rejects_beyond_page_limit(settings, tmp_path):
    settings.PDFLY_MAX_PAGES = 0
    operation, _ = _make_operation_with_file(tmp_path, Title='X')
    MetadataConfig.objects.create(operation=operation, clear_all=True)

    with pytest.raises(ValueError):
        rewrite_metadata(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'nombre total de pages' in operation.error_message


def test_rewrite_no_input_files_fails():
    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    MetadataConfig.objects.create(operation=operation)

    with pytest.raises(ValueError):
        rewrite_metadata(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'Aucun fichier' in operation.error_message


def test_rewrite_missing_config_fails(tmp_path):
    operation, _ = _make_operation_with_file(tmp_path)

    with pytest.raises(MetadataConfig.DoesNotExist):
        rewrite_metadata(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
