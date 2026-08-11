from rest_framework import serializers
from core.models import Operation, InputFile, OutputFile
from .models import CompressionConfig


class CompressInputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = InputFile
        fields = ['id', 'original_filename', 'order_index', 'page_count']


class CompressOutputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutputFile
        fields = ['id', 'filename', 'order_index', 'page_count']


class CompressionConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompressionConfig
        fields = [
            'compression_level', 'original_size_bytes',
            'compressed_size_bytes', 'used_jbig2_reencoding',
        ]


class CompressOperationSerializer(serializers.ModelSerializer):
    input_files = CompressInputFileSerializer(many=True, read_only=True)
    output_files = CompressOutputFileSerializer(many=True, read_only=True)
    compression_config = CompressionConfigSerializer(read_only=True)

    class Meta:
        model = Operation
        fields = [
            'id', 'type', 'status', 'created_at', 'expires_at',
            'error_message', 'input_files', 'output_files',
            'compression_config',
        ]
