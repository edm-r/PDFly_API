import os
import pytest
from pypdf import PdfReader

from core.models import Operation, InputFile
from watermark.models import WatermarkConfig
from watermark.tasks import (
    _hex_to_rgb,
    _get_anchor,
    apply_watermark_to_pdf,
    apply_watermark_to_single_page,
    apply_watermark,
)
from conftest import make_multi_page_pdf_bytes, make_png_bytes

pytestmark = pytest.mark.django_db


class FakeConfig:
    """Objet simple imitant l'interface attendue par les fonctions de
    filigrane (WatermarkConfig ou config temporaire de previsualisation),
    sans necessiter d'ecriture en base pour les tests unitaires purs."""

    def __init__(self, **kwargs):
        self.watermark_type = 'text'
        self.text_content = 'CONFIDENTIEL'
        self.font_family = 'Helvetica'
        self.font_size = 40
        self.color = '#ff0000'
        self.opacity = 50.0
        self.rotation = 45.0
        self.position = 'center'
        self.image_scale = 0.3
        self.image_path = None
        for k, v in kwargs.items():
            setattr(self, k, v)


# --- _hex_to_rgb ---

def test_hex_to_rgb_pure_red():
    assert _hex_to_rgb('#ff0000') == pytest.approx((1.0, 0.0, 0.0))


def test_hex_to_rgb_black():
    assert _hex_to_rgb('#000000') == pytest.approx((0.0, 0.0, 0.0))


def test_hex_to_rgb_mixed():
    r, g, b = _hex_to_rgb('#336699')
    assert r == pytest.approx(0x33 / 255)
    assert g == pytest.approx(0x66 / 255)
    assert b == pytest.approx(0x99 / 255)


# --- _get_anchor ---

@pytest.mark.parametrize('position,expected', [
    ('center', (300, 400)),
    ('top_left', (120, 640)),
    ('top_right', (480, 640)),
    ('bottom_left', (120, 160)),
    ('bottom_right', (480, 160)),
])
def test_get_anchor_positions(position, expected):
    assert _get_anchor(600, 800, position) == pytest.approx(expected)


def test_get_anchor_unknown_defaults_to_center():
    assert _get_anchor(600, 800, 'nonexistent') == pytest.approx((300, 400))


# --- apply_watermark_to_pdf ---

def test_apply_watermark_to_pdf_marks_all_pages_by_default(tmp_path):
    input_path = tmp_path / 'in.pdf'
    input_path.write_bytes(
        make_multi_page_pdf_bytes(['Page A', 'Page B', 'Page C'])
    )
    output_path = tmp_path / 'out.pdf'

    config = FakeConfig(text_content='MARKED')
    apply_watermark_to_pdf(str(input_path), str(output_path), config)

    reader = PdfReader(str(output_path))
    assert len(reader.pages) == 3
    for page in reader.pages:
        assert 'MARKED' in page.extract_text()


def test_apply_watermark_to_pdf_target_pages_subset(tmp_path):
    input_path = tmp_path / 'in.pdf'
    input_path.write_bytes(
        make_multi_page_pdf_bytes(['Page A', 'Page B', 'Page C'])
    )
    output_path = tmp_path / 'out.pdf'

    config = FakeConfig(text_content='ONLY_PAGE_2')
    apply_watermark_to_pdf(
        str(input_path), str(output_path), config, target_pages=[2]
    )

    reader = PdfReader(str(output_path))
    assert 'ONLY_PAGE_2' not in reader.pages[0].extract_text()
    assert 'ONLY_PAGE_2' in reader.pages[1].extract_text()
    assert 'ONLY_PAGE_2' not in reader.pages[2].extract_text()


def test_apply_watermark_to_pdf_tiled_repeats_text(tmp_path):
    input_path = tmp_path / 'in.pdf'
    input_path.write_bytes(make_multi_page_pdf_bytes(['Page A']))
    output_path = tmp_path / 'out.pdf'

    config = FakeConfig(text_content='TILE', position='tiled')
    apply_watermark_to_pdf(str(input_path), str(output_path), config)

    reader = PdfReader(str(output_path))
    text = reader.pages[0].extract_text()
    assert text.count('TILE') > 1


def test_apply_watermark_to_pdf_image_type(tmp_path):
    input_path = tmp_path / 'in.pdf'
    input_path.write_bytes(make_multi_page_pdf_bytes(['Page A']))
    output_path = tmp_path / 'out.pdf'

    image_path = tmp_path / 'stamp.png'
    image_path.write_bytes(make_png_bytes())

    config = FakeConfig(watermark_type='image', image_path=str(image_path))
    apply_watermark_to_pdf(str(input_path), str(output_path), config)

    reader = PdfReader(str(output_path))
    assert len(reader.pages) == 1
    resources = reader.pages[0].get('/Resources', {})
    xobjects = resources.get('/XObject', {})
    assert len(xobjects) > 0


def test_apply_watermark_to_pdf_image_type_respects_rotation(tmp_path):
    """Regression : _build_image_overlay ignorait config.rotation alors que
    l'UI presente un controle de rotation commun aux deux types de
    filigrane (texte et image)."""
    input_path = tmp_path / 'in.pdf'
    input_path.write_bytes(make_multi_page_pdf_bytes(['Page A']))
    image_path = tmp_path / 'stamp.png'
    image_path.write_bytes(make_png_bytes())

    def _content_bytes(rotation):
        output_path = tmp_path / f'out_{rotation}.pdf'
        config = FakeConfig(
            watermark_type='image', image_path=str(image_path),
            rotation=rotation,
        )
        apply_watermark_to_pdf(str(input_path), str(output_path), config)
        return PdfReader(str(output_path)).pages[0].get_contents().get_data()

    assert _content_bytes(0) != _content_bytes(90)


# --- apply_watermark_to_single_page ---

def test_apply_watermark_to_single_page_returns_total_and_marks_only_target(tmp_path):
    input_path = tmp_path / 'in.pdf'
    input_path.write_bytes(
        make_multi_page_pdf_bytes(['Page A', 'Page B', 'Page C'])
    )
    output_path = tmp_path / 'out.pdf'

    config = FakeConfig(text_content='PREVIEW')
    total = apply_watermark_to_single_page(
        str(input_path), str(output_path), config, page_number=2
    )

    assert total == 3
    reader = PdfReader(str(output_path))
    assert len(reader.pages) == 1
    assert 'PREVIEW' in reader.pages[0].extract_text()


def test_apply_watermark_to_single_page_respects_target_pages(tmp_path):
    input_path = tmp_path / 'in.pdf'
    input_path.write_bytes(make_multi_page_pdf_bytes(['Page A', 'Page B']))
    output_path = tmp_path / 'out.pdf'

    config = FakeConfig(text_content='NOT_HERE')
    apply_watermark_to_single_page(
        str(input_path), str(output_path), config,
        page_number=1, target_pages=[2],
    )

    reader = PdfReader(str(output_path))
    assert 'NOT_HERE' not in reader.pages[0].extract_text()


def test_apply_watermark_to_single_page_clamps_out_of_range_page_number(tmp_path):
    input_path = tmp_path / 'in.pdf'
    input_path.write_bytes(make_multi_page_pdf_bytes(['Page A', 'Page B']))
    output_path = tmp_path / 'out.pdf'

    config = FakeConfig(text_content='CLAMPED')
    total = apply_watermark_to_single_page(
        str(input_path), str(output_path), config, page_number=99
    )

    assert total == 2
    reader = PdfReader(str(output_path))
    assert 'CLAMPED' in reader.pages[0].extract_text()


# --- apply_watermark (tache Celery, appelee directement - jamais .delay()) ---

def _make_operation_with_file(settings, text='Doc content', pages=1):
    operation = Operation.objects.create(type=Operation.TYPE_WATERMARK)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    file_path = os.path.join(inputs_dir, 'doc.pdf')
    with open(file_path, 'wb') as f:
        f.write(make_multi_page_pdf_bytes([text] * pages))

    InputFile.objects.create(
        operation=operation,
        original_filename='doc.pdf',
        storage_path=file_path,
        order_index=0,
        page_count=pages,
    )
    return operation


def test_apply_watermark_task_success(settings):
    operation = _make_operation_with_file(settings, pages=2)
    WatermarkConfig.objects.create(
        operation=operation, text_content='DONE', opacity=40.0
    )

    apply_watermark(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert len(reader.pages) == 2
    assert 'DONE' in reader.pages[0].extract_text()


def test_apply_watermark_task_combines_multiple_input_files(settings):
    operation = Operation.objects.create(type=Operation.TYPE_WATERMARK)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    for i, pages in enumerate([1, 2]):
        file_path = os.path.join(inputs_dir, f'doc{i}.pdf')
        with open(file_path, 'wb') as f:
            f.write(make_multi_page_pdf_bytes([f'doc{i}'] * pages))
        InputFile.objects.create(
            operation=operation,
            original_filename=f'doc{i}.pdf',
            storage_path=file_path,
            order_index=i,
            page_count=pages,
        )

    WatermarkConfig.objects.create(operation=operation, text_content='X')

    apply_watermark(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    assert len(PdfReader(result_path).pages) == 3


def test_apply_watermark_task_missing_config_fails(settings):
    operation = _make_operation_with_file(settings)

    with pytest.raises(WatermarkConfig.DoesNotExist):
        apply_watermark(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


def test_apply_watermark_task_no_input_files_fails(settings):
    operation = Operation.objects.create(type=Operation.TYPE_WATERMARK)
    WatermarkConfig.objects.create(operation=operation, text_content='X')

    with pytest.raises(ValueError):
        apply_watermark(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'Aucun fichier' in operation.error_message


def test_apply_watermark_task_rejects_beyond_page_limit(settings):
    """Garde-fou anti deni de service (core.utils.enforce_page_limit) :
    un lot depassant PDFLY_MAX_PAGES doit etre rejete avant tout
    traitement couteux."""
    settings.PDFLY_MAX_PAGES = 2
    operation = _make_operation_with_file(settings, pages=3)
    WatermarkConfig.objects.create(operation=operation, text_content='X')

    with pytest.raises(ValueError):
        apply_watermark(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'nombre total de pages' in operation.error_message


def test_apply_watermark_task_missing_file_on_disk_fails(settings):
    operation = Operation.objects.create(type=Operation.TYPE_WATERMARK)
    WatermarkConfig.objects.create(operation=operation, text_content='X')
    InputFile.objects.create(
        operation=operation,
        original_filename='ghost.pdf',
        storage_path='/nonexistent/ghost.pdf',
        order_index=0,
    )

    with pytest.raises(ValueError):
        apply_watermark(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'ghost.pdf' in operation.error_message


def test_apply_watermark_task_respects_target_pages(settings):
    operation = _make_operation_with_file(settings, pages=3)
    WatermarkConfig.objects.create(
        operation=operation, text_content='ONLY2', target_pages=[2]
    )

    apply_watermark(str(operation.id))

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert 'ONLY2' not in reader.pages[0].extract_text()
    assert 'ONLY2' in reader.pages[1].extract_text()
    assert 'ONLY2' not in reader.pages[2].extract_text()


def test_apply_watermark_task_image_type(settings, tmp_path):
    operation = _make_operation_with_file(settings)
    image_path = tmp_path / 'stamp.png'
    image_path.write_bytes(make_png_bytes())
    WatermarkConfig.objects.create(
        operation=operation,
        watermark_type=WatermarkConfig.TYPE_IMAGE,
        image_path=str(image_path),
    )

    apply_watermark(str(operation.id))

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
