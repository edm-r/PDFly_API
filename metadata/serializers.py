from rest_framework import serializers
from core.models import Operation, InputFile, OutputFile
from .models import MetadataConfig


class MetadataInputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = InputFile
        fields = ['id', 'original_filename', 'order_index', 'page_count']


class MetadataOutputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutputFile
        fields = ['id', 'filename', 'order_index']


class MetadataConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = MetadataConfig
        fields = [
            'original_metadata', 'clear_all',
            'new_title', 'new_author', 'new_subject', 'new_keywords',
        ]


class MetadataOperationSerializer(serializers.ModelSerializer):
    input_files = MetadataInputFileSerializer(many=True, read_only=True)
    output_files = MetadataOutputFileSerializer(many=True, read_only=True)
    metadata_config = MetadataConfigSerializer(read_only=True)

    class Meta:
        model = Operation
        fields = [
            'id', 'type', 'status', 'created_at', 'expires_at',
            'error_message', 'input_files', 'output_files',
            'metadata_config',
        ]
