import pytest
from core.models import Operation
from split.models import SplitConfig

pytestmark = pytest.mark.django_db


def test_defaults():
    operation = Operation.objects.create(type=Operation.TYPE_SPLIT)
    config = SplitConfig.objects.create(operation=operation)

    assert config.split_mode == SplitConfig.MODE_RANGES
    assert config.page_ranges == []
    assert config.pages_per_split is None
    assert config.selected_pages == []


def test_str():
    operation = Operation.objects.create(type=Operation.TYPE_SPLIT)
    config = SplitConfig.objects.create(
        operation=operation, split_mode=SplitConfig.MODE_EVERY_N
    )

    assert str(config) == f'SplitConfig [every_n_pages] (op={operation.id})'


def test_one_to_one_enforced():
    operation = Operation.objects.create(type=Operation.TYPE_SPLIT)
    SplitConfig.objects.create(operation=operation)

    with pytest.raises(Exception):
        SplitConfig.objects.create(operation=operation)
