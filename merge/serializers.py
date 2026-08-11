from rest_framework import serializers
from core.models import Operation, InputFile
from .models import MergeConfig


class InputFileSerializer(serializers.ModelSerializer):
    thumbnail_url = serializers.SerializerMethodField()

    class Meta:
        model = InputFile
        fields = [
            'id', 'original_filename', 'order_index',
            'page_count', 'uploaded_at', 'thumbnail_url',
        ]

    def get_thumbnail_url(self, obj):
        import os
        from django.conf import settings
        thumb_path = os.path.join(
            settings.PDFLY_TEMP_ROOT,
            str(obj.operation_id),
            'thumbnails',
            f'thumb_{obj.id}.jpg',
        )
        if os.path.exists(thumb_path):
            return (
                f'/api/merge/operations/{obj.operation_id}'
                f'/thumbnails/{obj.id}'
            )
        return None


class MergeConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = MergeConfig
        fields = ['normalize_page_size', 'target_format']


class MergeOperationSerializer(serializers.ModelSerializer):
    input_files = InputFileSerializer(many=True, read_only=True)
    merge_config = MergeConfigSerializer(read_only=True)

    class Meta:
        model = Operation
        fields = [
            'id', 'type', 'status', 'created_at',
            'expires_at', 'error_message', 'input_files', 'merge_config',
        ]
