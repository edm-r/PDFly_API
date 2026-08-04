import uuid
from django.db import models
from core.models import Operation


class ProtectConfig(models.Model):
    """
    Configuration de protection/deverrouillage associee a une operation de
    type protect. Ne contient volontairement aucun champ mot de passe :
    celui-ci n'est jamais persiste en base de donnees ni ecrit sur disque,
    il est fourni exclusivement au moment du declenchement du traitement
    (endpoint /start) et transmis directement, en memoire, a la tache
    Celery correspondante.
    """
    ACTION_PROTECT = 'protect'
    ACTION_UNLOCK = 'unlock'
    ACTION_CHOICES = [
        (ACTION_PROTECT, 'Protect'),
        (ACTION_UNLOCK, 'Unlock'),
    ]

    ALGO_AES_128 = 'aes_128'
    ALGO_AES_256 = 'aes_256'
    ALGORITHM_CHOICES = [
        (ALGO_AES_128, 'AES 128 bits'),
        (ALGO_AES_256, 'AES 256 bits'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.OneToOneField(
        Operation, on_delete=models.CASCADE, related_name='protect_config'
    )
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    encryption_algorithm = models.CharField(
        max_length=10, choices=ALGORITHM_CHOICES, default=ALGO_AES_256
    )
    allow_printing = models.BooleanField(default=True)
    allow_copying = models.BooleanField(default=True)

    def __str__(self):
        return f'ProtectConfig [{self.action}] (op={self.operation_id})'
