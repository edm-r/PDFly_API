import uuid
from django.db import models
from core.models import Operation


class CompressionConfig(models.Model):
    LEVEL_LOW = 'low'
    LEVEL_BALANCED = 'balanced'
    LEVEL_MAXIMUM = 'maximum'
    LEVEL_LOSSLESS = 'lossless'
    LEVEL_CHOICES = [
        (LEVEL_LOW, 'Low'),
        (LEVEL_BALANCED, 'Balanced'),
        (LEVEL_MAXIMUM, 'Maximum'),
        (LEVEL_LOSSLESS, 'Lossless'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.OneToOneField(
        Operation, on_delete=models.CASCADE, related_name='compression_config'
    )
    compression_level = models.CharField(
        max_length=20, choices=LEVEL_CHOICES, default=LEVEL_BALANCED
    )
    original_size_bytes = models.BigIntegerField(default=0)
    compressed_size_bytes = models.BigIntegerField(null=True, blank=True)
    used_jbig2_reencoding = models.BooleanField(default=False)

    def __str__(self):
        return f'CompressionConfig [{self.compression_level}] (op={self.operation_id})'
