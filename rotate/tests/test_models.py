import pytest
from core.models import Operation
from rotate.models import RotateConfig

pytestmark = pytest.mark.django_db


def test_defaults():
    operation = Operation.objects.create(type=Operation.TYPE_ROTATE)
    config = RotateConfig.objects.create(operation=operation)

    assert config.rotation_mode == RotateConfig.MODE_WHOLE
    assert config.global_rotation is None
    assert config.page_rotations == {}


def test_str():
    operation = Operation.objects.create(type=Operation.TYPE_ROTATE)
    config = RotateConfig.objects.create(
        operation=operation, rotation_mode=RotateConfig.MODE_PER_PAGE
    )

    assert str(config) == f'RotateConfig [per_page] (op={operation.id})'


def test_one_to_one_enforced():
    operation = Operation.objects.create(type=Operation.TYPE_ROTATE)
    RotateConfig.objects.create(operation=operation)

    with pytest.raises(Exception):
        RotateConfig.objects.create(operation=operation)
