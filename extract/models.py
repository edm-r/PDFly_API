import uuid
from django.db import models
from core.models import Operation


class ExtractConfig(models.Model):
    MODE_TEXT = 'text'
    MODE_IMAGES = 'images'
    MODE_CHOICES = [
        (MODE_TEXT, 'Text'),
        (MODE_IMAGES, 'Images'),
    ]

    FORMAT_TXT = 'txt'
    FORMAT_DOCX = 'docx'
    FORMAT_CHOICES = [
        (FORMAT_TXT, 'Plain text'),
        (FORMAT_DOCX, 'Word document'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.OneToOneField(
        Operation, on_delete=models.CASCADE, related_name='extract_config'
    )
    extract_mode = models.CharField(
        max_length=10, choices=MODE_CHOICES, default=MODE_TEXT
    )
    output_format = models.CharField(
        max_length=10, choices=FORMAT_CHOICES, default=FORMAT_TXT,
        null=True, blank=True,
    )
    page_range = models.JSONField(default=list, blank=True)
    text_found = models.BooleanField(null=True, blank=True)
    image_count = models.IntegerField(null=True, blank=True)

    def __str__(self):
        return f'ExtractConfig [{self.extract_mode}] (op={self.operation_id})'
