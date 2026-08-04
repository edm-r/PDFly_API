import os
import zipfile
from celery import shared_task


@shared_task(name='compress.tasks.compress_pdfs', bind=True)
def compress_pdfs(self, operation_id):
    from django.conf import settings
    from core.models import Operation, InputFile, OutputFile
    from core.utils import (
        get_operation_dir,
        compress_with_ghostscript,
        compress_lossless,
    )
    from .models import CompressionConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        config = CompressionConfig.objects.get(operation=operation)
        work_dir = get_operation_dir(operation_id)
        input_files = list(
            InputFile.objects.filter(operation=operation).order_by(
                'order_index'
            )
        )

        if not input_files:
            raise ValueError('Aucun fichier a compresser.')

        timeout = getattr(settings, 'PDFLY_PROCESSING_TIMEOUT', 120)

        def compress_one(src_path, dst_path):
            if config.compression_level == CompressionConfig.LEVEL_LOSSLESS:
                compress_lossless(src_path, dst_path)
            else:
                compress_with_ghostscript(
                    src_path, dst_path, config.compression_level, timeout
                )

        if len(input_files) == 1:
            output_path = os.path.join(work_dir, 'result.pdf')
            compress_one(input_files[0].storage_path, output_path)
            total_compressed = os.path.getsize(output_path)
        else:
            outputs_dir = os.path.join(work_dir, 'outputs')
            os.makedirs(outputs_dir, exist_ok=True)

            for idx, input_file in enumerate(input_files):
                out_name = f'compressed_{input_file.original_filename}'
                out_path = os.path.join(outputs_dir, out_name)
                compress_one(input_file.storage_path, out_path)
                OutputFile.objects.create(
                    operation=operation,
                    filename=out_name,
                    storage_path=out_path,
                    order_index=idx,
                )

            outputs = list(
                OutputFile.objects.filter(operation=operation).order_by(
                    'order_index'
                )
            )
            zip_path = os.path.join(work_dir, 'result.zip')
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                for out in outputs:
                    zf.write(out.storage_path, arcname=out.filename)

            total_compressed = sum(
                os.path.getsize(o.storage_path) for o in outputs
            )

        config.compressed_size_bytes = total_compressed
        config.save(update_fields=['compressed_size_bytes'])

        operation.status = Operation.STATUS_SUCCESS
        operation.save(update_fields=['status'])

    except Exception as exc:
        if operation is not None:
            operation.status = Operation.STATUS_FAILED
            operation.error_message = str(exc)
            operation.save(update_fields=['status', 'error_message'])
        raise
