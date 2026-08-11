import pytest
from core.models import Operation
from watermark.models import WatermarkConfig

pytestmark = pytest.mark.django_db


def test_defaults():
    operation = Operation.objects.create(type=Operation.TYPE_WATERMARK)
    config = WatermarkConfig.objects.create(operation=operation)

    assert config.watermark_type == WatermarkConfig.TYPE_TEXT
    assert config.font_family == WatermarkConfig.FONT_HELVETICA
    assert config.font_size == 48
    assert config.color == '#000000'
    assert config.opacity == 30.0
    assert config.rotation == 45.0
    assert config.position == WatermarkConfig.POSITION_CENTER
    assert config.image_scale == 0.3
    assert config.target_pages == []


def test_str():
    operation = Operation.objects.create(type=Operation.TYPE_WATERMARK)
    config = WatermarkConfig.objects.create(
        operation=operation, watermark_type=WatermarkConfig.TYPE_IMAGE
    )

    assert str(config) == f'WatermarkConfig [image] (op={operation.id})'


def test_one_to_one_enforced():
    operation = Operation.objects.create(type=Operation.TYPE_WATERMARK)
    WatermarkConfig.objects.create(operation=operation)

    with pytest.raises(Exception):
        WatermarkConfig.objects.create(operation=operation)
