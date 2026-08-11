from rest_framework import serializers
from core.models import Operation, InputFile, OutputFile
from .models import ProtectConfig


class ProtectInputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = InputFile
        fields = ['id', 'original_filename', 'order_index', 'page_count']


class ProtectOutputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutputFile
        fields = ['id', 'filename', 'order_index', 'page_count']


class ProtectConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProtectConfig
        fields = [
            'action', 'encryption_algorithm', 'allow_printing', 'allow_copying'
        ]


class ProtectOperationSerializer(serializers.ModelSerializer):
    input_files = ProtectInputFileSerializer(many=True, read_only=True)
    output_files = ProtectOutputFileSerializer(many=True, read_only=True)
    protect_config = ProtectConfigSerializer(read_only=True)

    class Meta:
        model = Operation
        fields = [
            'id', 'type', 'status', 'created_at', 'expires_at',
            'error_message', 'input_files', 'output_files', 'protect_config',
        ]
