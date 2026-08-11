import pytest
from core.models import Operation
from protect.models import ProtectConfig

pytestmark = pytest.mark.django_db


def test_defaults():
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)
    config = ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT
    )

    assert config.encryption_algorithm == ProtectConfig.ALGO_AES_256
    assert config.allow_printing is True
    assert config.allow_copying is True


def test_str():
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)
    config = ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_UNLOCK
    )

    assert str(config) == f'ProtectConfig [unlock] (op={operation.id})'


def test_one_to_one_enforced():
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)
    ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT
    )

    with pytest.raises(Exception):
        ProtectConfig.objects.create(
            operation=operation, action=ProtectConfig.ACTION_PROTECT
        )


def test_no_password_field_exists():
    """Garde-fou structurel : aucun champ mot de passe ne doit jamais etre
    ajoute a ce modele (voir docstring de ProtectConfig)."""
    field_names = {f.name for f in ProtectConfig._meta.get_fields()}
    assert not any('password' in name for name in field_names)
