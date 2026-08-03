import os
from celery import shared_task


@shared_task(name='merge.tasks.merge_pdfs', bind=True)
def merge_pdfs(self, operation_id):
    from pypdf import PdfReader, PdfWriter
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir
    from django.conf import settings

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        work_dir = get_operation_dir(operation_id)
        input_files = InputFile.objects.filter(
            operation=operation
        ).order_by('order_index')

        if not input_files.exists():
            raise ValueError('Aucun fichier a fusionner.')

        max_pages = getattr(settings, 'PDFLY_MAX_PAGES', 500)
        total_pages = 0
        writer = PdfWriter()

        for input_file in input_files:
            if not os.path.exists(input_file.storage_path):
                raise ValueError(
                    f'Fichier introuvable : {input_file.original_filename}.'
                )

            reader = PdfReader(input_file.storage_path)

            if reader.is_encrypted:
                raise ValueError(
                    f'Le fichier "{input_file.original_filename}" est '
                    f'protege par un mot de passe.'
                )

            page_count = len(reader.pages)
            total_pages += page_count

            if total_pages > max_pages:
                raise ValueError(
                    f'Le nombre total de pages depasse la limite autorisee '
                    f'({max_pages} pages maximum).'
                )

            for page in reader.pages:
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
