import uuid
from django.db import models
from core.models import Operation


class MergeConfig(models.Model):
    """
    Configuration de mise en page associee a une operation de type merge.
    Optionnelle : l'absence de ligne MergeConfig pour une operation
    equivaut a conserver les dimensions d'origine de chaque page.
    """
    FORMAT_A4 = 'a4'
    FORMAT_LETTER = 'letter'
    FORMAT_FIRST_PAGE = 'first_page'
    FORMAT_CHOICES = [
        (FORMAT_A4, 'A4'),
        (FORMAT_LETTER, 'US Letter'),
        (FORMAT_FIRST_PAGE, 'First page of first document'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.OneToOneField(
        Operation, on_delete=models.CASCADE, related_name='merge_config'
    )
    normalize_page_size = models.BooleanField(default=False)
    target_format = models.CharField(
        max_length=20, choices=FORMAT_CHOICES, default=FORMAT_A4,
        null=True, blank=True,
    )

    def __str__(self):
        return f'MergeConfig [normalize={self.normalize_page_size}] (op={self.operation_id})'
