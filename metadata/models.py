import uuid
from django.db import models
from core.models import Operation


class MetadataConfig(models.Model):
    """
    Configuration de gestion des metadonnees associee a une operation de
    type metadata. original_metadata est un instantane en lecture seule,
    pris au moment de l'upload, des metadonnees standard du document.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.OneToOneField(
        Operation, on_delete=models.CASCADE, related_name='metadata_config'
    )
    original_metadata = models.JSONField(default=dict, blank=True)
    clear_all = models.BooleanField(default=False)
    new_title = models.CharField(max_length=500, null=True, blank=True)
    new_author = models.CharField(max_length=500, null=True, blank=True)
    new_subject = models.CharField(max_length=500, null=True, blank=True)
    new_keywords = models.CharField(max_length=500, null=True, blank=True)

    def __str__(self):
        return f'MetadataConfig (op={self.operation_id})'
