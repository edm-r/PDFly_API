from rest_framework import serializers
from core.models import Operation, InputFile
from .models import WatermarkConfig


class WatermarkInputFileSerializer(serializers.ModelSerializer):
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
                f'/api/watermark/operations/{obj.operation_id}'
                f'/thumbnails/{obj.id}'
            )
        return None


class WatermarkConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = WatermarkConfig
        fields = [
            'id', 'watermark_type', 'text_content', 'font_family',
            'font_size', 'color', 'opacity', 'rotation', 'position',
            'image_scale', 'target_pages',
        ]


class WatermarkOperationSerializer(serializers.ModelSerializer):
    input_files = WatermarkInputFileSerializer(many=True, read_only=True)
    watermark_config = WatermarkConfigSerializer(read_only=True)

    class Meta:
        model = Operation
        fields = [
            'id', 'type', 'status', 'created_at', 'expires_at',
            'error_message', 'input_files', 'watermark_config',
        ]


class WatermarkConfigInputSerializer(serializers.Serializer):
    watermark_type = serializers.ChoiceField(
        choices=['text', 'image'], default='text'
    )
    text_content = serializers.CharField(
        max_length=500, required=False, allow_blank=True
    )
    font_family = serializers.ChoiceField(
        choices=['Helvetica', 'Times-Roman', 'Courier'],
        default='Helvetica',
        required=False,
    )
    font_size = serializers.IntegerField(min_value=6, max_value=200, default=48)
    color = serializers.RegexField(
        r'^#[0-9A-Fa-f]{6}$', default='#000000', required=False
    )
    opacity = serializers.FloatField(min_value=0, max_value=100, default=30.0)
    rotation = serializers.FloatField(default=45.0)
    position = serializers.ChoiceField(
        choices=[
            'center', 'top_left', 'top_right',
            'bottom_left', 'bottom_right', 'tiled',
        ],
        default='center',
    )
    image_scale = serializers.FloatField(
        min_value=0.05, max_value=2.0, default=0.3, required=False
    )
    target_pages = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        default=list,
        required=False,
    )
