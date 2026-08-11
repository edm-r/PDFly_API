import uuid
from django.db import models
from core.models import Operation


class ExtractConfig(models.Model):
    MODE_TEXT_CLASSIC = 'text_classic'
    MODE_TEXT_AUTO_OCR = 'text_auto_ocr'
    MODE_SEARCHABLE_PDF = 'searchable_pdf'
    MODE_IMAGES = 'images'
    MODE_CHOICES = [
        (MODE_TEXT_CLASSIC, 'Classic text extraction'),
        (MODE_TEXT_AUTO_OCR, 'Automatic OCR'),
        (MODE_SEARCHABLE_PDF, 'OCR searchable PDF'),
        (MODE_IMAGES, 'Images'),
    ]
    TEXT_MODES = (MODE_TEXT_CLASSIC, MODE_TEXT_AUTO_OCR)
    OCR_MODES = (MODE_TEXT_AUTO_OCR, MODE_SEARCHABLE_PDF)

    FORMAT_TXT = 'txt'
    FORMAT_DOCX = 'docx'
    FORMAT_CHOICES = [
        (FORMAT_TXT, 'Plain text'),
        (FORMAT_DOCX, 'Word document'),
    ]

    LANG_FRENCH = 'fra'
    LANG_ENGLISH = 'eng'
    LANGUAGE_CHOICES = [
        (LANG_FRENCH, 'Francais'),
        (LANG_ENGLISH, 'English'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation = models.OneToOneField(
        Operation, on_delete=models.CASCADE, related_name='extract_config'
    )
    extract_mode = models.CharField(
        max_length=20, choices=MODE_CHOICES, default=MODE_TEXT_CLASSIC
    )
    output_format = models.CharField(
        max_length=10, choices=FORMAT_CHOICES, default=FORMAT_TXT,
        null=True, blank=True,
    )
    ocr_language = models.CharField(
        max_length=10, choices=LANGUAGE_CHOICES, default=LANG_FRENCH,
        null=True, blank=True,
    )
    page_range = models.JSONField(default=list, blank=True)
    text_found = models.BooleanField(null=True, blank=True)
    ocr_pages_count = models.IntegerField(null=True, blank=True)
    image_count = models.IntegerField(null=True, blank=True)

    def __str__(self):
        return f'ExtractConfig [{self.extract_mode}] (op={self.operation_id})'
