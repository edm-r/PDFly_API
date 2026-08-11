import pytest
from core.models import Operation
from merge.models import MergeConfig

pytestmark = pytest.mark.django_db


def test_merge_config_defaults():
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)
    config = MergeConfig.objects.create(operation=operation)

    assert config.normalize_page_size is False
    assert config.target_format == MergeConfig.FORMAT_A4


def test_merge_config_str():
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)
    config = MergeConfig.objects.create(
        operation=operation, normalize_page_size=True
    )

    assert str(operation.id) in str(config)
    assert 'True' in str(config)


def test_merge_config_is_optional_one_to_one():
    """Une operation de fusion peut exister sans aucune ligne MergeConfig
    associee (comportement par defaut : conserver les dimensions
    d'origine)."""
    operation = Operation.objects.create(type=Operation.TYPE_MERGE)

    assert MergeConfig.objects.filter(operation=operation).exists() is False
