import pytest
from core.models import Operation
from extract.models import ExtractConfig

pytestmark = pytest.mark.django_db


def test_defaults():
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    config = ExtractConfig.objects.create(operation=operation)

    assert config.extract_mode == ExtractConfig.MODE_TEXT_CLASSIC
    assert config.output_format == ExtractConfig.FORMAT_TXT
    assert config.ocr_language == ExtractConfig.LANG_FRENCH
    assert config.page_range == []
    assert config.text_found is None
    assert config.ocr_pages_count is None
    assert config.image_count is None


def test_str():
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    config = ExtractConfig.objects.create(
        operation=operation, extract_mode=ExtractConfig.MODE_IMAGES
    )

    assert str(config) == f'ExtractConfig [images] (op={operation.id})'


def test_one_to_one_enforced():
    operation = Operation.objects.create(type=Operation.TYPE_EXTRACT)
    ExtractConfig.objects.create(operation=operation)

    with pytest.raises(Exception):
        ExtractConfig.objects.create(operation=operation)


def test_mode_and_ocr_groupings():
    assert ExtractConfig.TEXT_MODES == (
        ExtractConfig.MODE_TEXT_CLASSIC, ExtractConfig.MODE_TEXT_AUTO_OCR
    )
    assert ExtractConfig.OCR_MODES == (
        ExtractConfig.MODE_TEXT_AUTO_OCR, ExtractConfig.MODE_SEARCHABLE_PDF
    )
