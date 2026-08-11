import pytest
from core.models import Operation
from metadata.models import MetadataConfig

pytestmark = pytest.mark.django_db


def test_defaults():
    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    config = MetadataConfig.objects.create(operation=operation)

    assert config.original_metadata == {}
    assert config.clear_all is False
    assert config.new_title is None
    assert config.new_author is None
    assert config.new_subject is None
    assert config.new_keywords is None


def test_str():
    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    config = MetadataConfig.objects.create(operation=operation)

    assert str(config) == f'MetadataConfig (op={operation.id})'


def test_one_to_one_enforced():
    operation = Operation.objects.create(type=Operation.TYPE_METADATA)
    MetadataConfig.objects.create(operation=operation)

    with pytest.raises(Exception):
        MetadataConfig.objects.create(operation=operation)
