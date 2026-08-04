import uuid
from django.db import models
from core.models import Operation


class SplitConfig(models.Model):
    MODE_RANGES = 'ranges'
    MODE_EVERY_N = 'every_n_pages'
    MODE_SELECTION = 'page_selection'
    MODE_CHOICES = [
        (MODE_RANGES, 'Ranges'),
        (MODE_EVERY_N, 'Every N pages'),
        (MODE_SELECTION, 'Page selection'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.OneToOneField(
        Operation, on_delete=models.CASCADE, related_name='split_config'
    )
    split_mode = models.CharField(
        max_length=20, choices=MODE_CHOICES, default=MODE_RANGES
    )
    page_ranges = models.JSONField(default=list, blank=True)
    pages_per_split = models.IntegerField(null=True, blank=True)
    selected_pages = models.JSONField(default=list, blank=True)

    def __str__(self):
        return f'SplitConfig [{self.split_mode}] (op={self.operation_id})'
