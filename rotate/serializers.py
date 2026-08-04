from rest_framework import serializers
from core.models import Operation, InputFile
from .models import RotateConfig


class RotateInputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = InputFile
        fields = ['id', 'original_filename', 'order_index', 'page_count']


class RotateConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = RotateConfig
        fields = ['rotation_mode', 'global_rotation', 'page_rotations']


class RotateOperationSerializer(serializers.ModelSerializer):
    input_files = RotateInputFileSerializer(many=True, read_only=True)
    rotate_config = RotateConfigSerializer(read_only=True)

    class Meta:
        model = Operation
        fields = [
            'id', 'type', 'status', 'created_at', 'expires_at',
            'error_message', 'input_files', 'rotate_config',
        ]
