import uuid
from django.db import models
from core.models import Operation


class WatermarkConfig(models.Model):
    TYPE_TEXT = 'text'
    TYPE_IMAGE = 'image'
    TYPE_CHOICES = [
        (TYPE_TEXT, 'Text'),
        (TYPE_IMAGE, 'Image'),
    ]

    POSITION_CENTER = 'center'
    POSITION_TOP_LEFT = 'top_left'
    POSITION_TOP_RIGHT = 'top_right'
    POSITION_BOTTOM_LEFT = 'bottom_left'
    POSITION_BOTTOM_RIGHT = 'bottom_right'
    POSITION_TILED = 'tiled'
    POSITION_CHOICES = [
        (POSITION_CENTER, 'Center'),
        (POSITION_TOP_LEFT, 'Top Left'),
        (POSITION_TOP_RIGHT, 'Top Right'),
        (POSITION_BOTTOM_LEFT, 'Bottom Left'),
        (POSITION_BOTTOM_RIGHT, 'Bottom Right'),
        (POSITION_TILED, 'Tiled'),
    ]

    FONT_HELVETICA = 'Helvetica'
    FONT_TIMES = 'Times-Roman'
    FONT_COURIER = 'Courier'
    FONT_CHOICES = [
        (FONT_HELVETICA, 'Helvetica'),
        (FONT_TIMES, 'Times Roman'),
        (FONT_COURIER, 'Courier'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.OneToOneField(
        Operation,
        on_delete=models.CASCADE,
        related_name='watermark_config',
    )
    watermark_type = models.CharField(
        max_length=10, choices=TYPE_CHOICES, default=TYPE_TEXT
    )
    text_content = models.CharField(max_length=500, null=True, blank=True)
    font_family = models.CharField(
        max_length=50,
        choices=FONT_CHOICES,
        default=FONT_HELVETICA,
        null=True,
        blank=True,
    )
    font_size = models.IntegerField(default=48, null=True, blank=True)
    color = models.CharField(max_length=7, default='#000000', null=True, blank=True)
    opacity = models.FloatField(default=30.0)
    rotation = models.FloatField(default=45.0)
    position = models.CharField(
        max_length=20,
        choices=POSITION_CHOICES,
        default=POSITION_CENTER,
    )
    image_path = models.CharField(max_length=1000, null=True, blank=True)
    image_scale = models.FloatField(default=0.3, null=True, blank=True)
    target_pages = models.JSONField(default=list, blank=True)

    def __str__(self):
        return f'WatermarkConfig [{self.watermark_type}] (op={self.operation_id})'
