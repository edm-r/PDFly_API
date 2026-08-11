from rest_framework import serializers
from core.models import Operation, InputFile, OutputFile
from .models import ExtractConfig


class ExtractInputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = InputFile
        fields = ['id', 'original_filename', 'order_index', 'page_count']


class ExtractOutputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutputFile
        fields = ['id', 'filename', 'order_index', 'page_count']


class ExtractConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExtractConfig
        fields = [
            'extract_mode', 'output_format', 'ocr_language', 'page_range',
            'text_found', 'ocr_pages_count', 'image_count',
        ]


class ExtractOperationSerializer(serializers.ModelSerializer):
    input_files = ExtractInputFileSerializer(many=True, read_only=True)
    output_files = ExtractOutputFileSerializer(many=True, read_only=True)
    extract_config = ExtractConfigSerializer(read_only=True)

    class Meta:
        model = Operation
        fields = [
            'id', 'type', 'status', 'created_at', 'expires_at',
            'error_message', 'input_files', 'output_files', 'extract_config',
        ]
