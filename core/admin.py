from django.contrib import admin
from .models import Operation, InputFile


@admin.register(Operation)
class OperationAdmin(admin.ModelAdmin):
    list_display = ['id', 'type', 'status', 'created_at', 'expires_at']
    list_filter = ['type', 'status']
    readonly_fields = ['id', 'created_at']


@admin.register(InputFile)
class InputFileAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'original_filename', 'operation', 'order_index', 'page_count'
    ]
    readonly_fields = ['id', 'uploaded_at']
