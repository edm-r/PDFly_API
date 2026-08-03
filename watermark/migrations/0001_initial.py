import uuid
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('core', '0001_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='WatermarkConfig',
            fields=[
                ('id', models.UUIDField(
                    default=uuid.uuid4,
                    editable=False,
                    primary_key=True,
                    serialize=False,
                )),
                ('operation', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='watermark_config',
                    to='core.operation',
                )),
                ('watermark_type', models.CharField(
                    choices=[('text', 'Text'), ('image', 'Image')],
                    default='text',
                    max_length=10,
                )),
                ('text_content', models.CharField(
                    blank=True, max_length=500, null=True
                )),
                ('font_family', models.CharField(
                    blank=True,
                    choices=[
                        ('Helvetica', 'Helvetica'),
                        ('Times-Roman', 'Times Roman'),
                        ('Courier', 'Courier'),
                    ],
                    default='Helvetica',
                    max_length=50,
                    null=True,
                )),
                ('font_size', models.IntegerField(
                    blank=True, default=48, null=True
                )),
                ('color', models.CharField(
                    blank=True, default='#000000', max_length=7, null=True
                )),
                ('opacity', models.FloatField(default=30.0)),
                ('rotation', models.FloatField(default=45.0)),
                ('position', models.CharField(
                    choices=[
                        ('center', 'Center'),
                        ('top_left', 'Top Left'),
                        ('top_right', 'Top Right'),
                        ('bottom_left', 'Bottom Left'),
                        ('bottom_right', 'Bottom Right'),
                        ('tiled', 'Tiled'),
                    ],
                    default='center',
                    max_length=20,
                )),
                ('image_path', models.CharField(
                    blank=True, max_length=1000, null=True
                )),
                ('image_scale', models.FloatField(
                    blank=True, default=0.3, null=True
                )),
                ('target_pages', models.JSONField(blank=True, default=list)),
            ],
        ),
    ]
