from rest_framework import serializers
from core.models import Operation, InputFile, OutputFile
from .models import SplitConfig


class SplitInputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = InputFile
        fields = ['id', 'original_filename', 'order_index', 'page_count']


class SplitOutputFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutputFile
        fields = ['id', 'filename', 'order_index', 'page_count']


class SplitConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = SplitConfig
        fields = [
            'split_mode', 'page_ranges', 'pages_per_split', 'selected_pages'
        ]


class SplitOperationSerializer(serializers.ModelSerializer):
    input_files = SplitInputFileSerializer(many=True, read_only=True)
    output_files = SplitOutputFileSerializer(many=True, read_only=True)
    split_config = SplitConfigSerializer(read_only=True)

    class Meta:
        model = Operation
        fields = [
            'id', 'type', 'status', 'created_at', 'expires_at',
            'error_message', 'input_files', 'output_files', 'split_config',
        ]
