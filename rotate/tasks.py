import os
from celery import shared_task


@shared_task(name='rotate.tasks.rotate_pdfs', bind=True)
def rotate_pdfs(self, operation_id):
    from pypdf import PdfReader, PdfWriter
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir, enforce_page_limit
    from .models import RotateConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        config = RotateConfig.objects.get(operation=operation)
        input_files = list(
            InputFile.objects.filter(operation=operation).order_by(
                'order_index'
            )
        )
        if not input_files:
            raise ValueError('Aucun fichier a faire pivoter.')

        enforce_page_limit(
            sum((f.page_count or 0) for f in input_files)
        )

        work_dir = get_operation_dir(operation_id)
        writer = PdfWriter()
        page_rotations = config.page_rotations or {}

        global_page_num = 0
        for input_file in input_files:
            reader = PdfReader(input_file.storage_path)
            for page in reader.pages:
                global_page_num += 1

                if config.rotation_mode == RotateConfig.MODE_WHOLE:
                    angle = config.global_rotation or 0
                else:
                    angle = page_rotations.get(str(global_page_num), 0)

                if angle:
                    page = page.rotate(angle)
                writer.add_page(page)

        output_path = os.path.join(work_dir, 'result.pdf')
        with open(output_path, 'wb') as f:
            writer.write(f)

        operation.status = Operation.STATUS_SUCCESS
        operation.save(update_fields=['status'])

    except Exception as exc:
        if operation is not None:
            operation.status = Operation.STATUS_FAILED
            operation.error_message = str(exc)
            operation.save(update_fields=['status', 'error_message'])
        raise
