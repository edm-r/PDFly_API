import uuid
from django.db import models
from core.models import Operation


class RotateConfig(models.Model):
    MODE_WHOLE = 'whole_document'
    MODE_PER_PAGE = 'per_page'
    MODE_CHOICES = [
        (MODE_WHOLE, 'Whole document'),
        (MODE_PER_PAGE, 'Per page'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.OneToOneField(
        Operation, on_delete=models.CASCADE, related_name='rotate_config'
    )
    rotation_mode = models.CharField(
        max_length=20, choices=MODE_CHOICES, default=MODE_WHOLE
    )
    global_rotation = models.IntegerField(null=True, blank=True)
    # Dictionnaire {numero_de_page_global: angle}, numero base 1 sur la
    # sequence concatenee de tous les fichiers d'entree.
    page_rotations = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f'RotateConfig [{self.rotation_mode}] (op={self.operation_id})'
