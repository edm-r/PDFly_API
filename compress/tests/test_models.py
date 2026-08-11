import pytest
from core.models import Operation
from compress.models import CompressionConfig

pytestmark = pytest.mark.django_db


def test_defaults():
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    config = CompressionConfig.objects.create(operation=operation)

    assert config.compression_level == CompressionConfig.LEVEL_BALANCED
    assert config.original_size_bytes == 0
    assert config.compressed_size_bytes is None


def test_str():
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    config = CompressionConfig.objects.create(
        operation=operation, compression_level=CompressionConfig.LEVEL_MAXIMUM
    )

    assert str(config) == f'CompressionConfig [maximum] (op={operation.id})'


def test_one_to_one_enforced():
    operation = Operation.objects.create(type=Operation.TYPE_COMPRESS)
    CompressionConfig.objects.create(operation=operation)

    with pytest.raises(Exception):
        CompressionConfig.objects.create(operation=operation)
