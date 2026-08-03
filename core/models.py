import uuid
import os
from django.db import models
from django.utils import timezone
from datetime import timedelta
from django.conf import settings


def default_expires_at():
    minutes = getattr(settings, 'PDFLY_SESSION_EXPIRY_MINUTES', 30)
    return timezone.now() + timedelta(minutes=minutes)


class Operation(models.Model):
    TYPE_MERGE = 'merge'
    TYPE_WATERMARK = 'watermark'
    TYPE_CHOICES = [
        (TYPE_MERGE, 'Merge'),
        (TYPE_WATERMARK, 'Watermark'),
    ]

    STATUS_PENDING = 'pending'
    STATUS_PROCESSING = 'processing'
    STATUS_SUCCESS = 'success'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_PROCESSING, 'Processing'),
        (STATUS_SUCCESS, 'Success'),
        (STATUS_FAILED, 'Failed'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(default=default_expires_at)
    downloaded_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def get_work_dir(self):
        temp_root = getattr(settings, 'PDFLY_TEMP_ROOT', '/tmp/pdfly')
        return os.path.join(temp_root, str(self.id))

    def is_expired(self):
        return timezone.now() > self.expires_at

    def __str__(self):
        return f'Operation {self.type} {self.id} [{self.status}]'


class InputFile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.ForeignKey(
        Operation, on_delete=models.CASCADE, related_name='input_files'
    )
    original_filename = models.CharField(max_length=255)
    storage_path = models.CharField(max_length=1000)
    order_index = models.IntegerField(default=0)
    page_count = models.IntegerField(null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order_index']

    def __str__(self):
        return f'{self.original_filename} (op={self.operation_id})'
