import os
from celery import shared_task


def _resolve_target_dimensions(config, first_input_path):
    """
    Determine les dimensions cibles (largeur, hauteur) en points PDF selon
    le format choisi, ou None si l'uniformisation n'est pas activee.
    """
    from core.utils import PAGE_FORMAT_SIZES
    from .models import MergeConfig

    if not config or not config.normalize_page_size:
        return None

    if config.target_format == MergeConfig.FORMAT_FIRST_PAGE:
        from pypdf import PdfReader
        first_page = PdfReader(first_input_path).pages[0]
        return (float(first_page.mediabox.width), float(first_page.mediabox.height))

    return PAGE_FORMAT_SIZES.get(
        config.target_format or MergeConfig.FORMAT_A4,
        PAGE_FORMAT_SIZES['a4'],
    )


@shared_task(name='merge.tasks.merge_pdfs', bind=True)
def merge_pdfs(self, operation_id):
    from pypdf import PdfReader, PdfWriter
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir, normalize_page_to_size
    from django.conf import settings
    from .models import MergeConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        work_dir = get_operation_dir(operation_id)
        input_files = list(
            InputFile.objects.filter(operation=operation).order_by(
                'order_index'
            )
        )

        if not input_files:
            raise ValueError('Aucun fichier a fusionner.')

        merge_config = MergeConfig.objects.filter(operation=operation).first()
        target_dims = _resolve_target_dimensions(
            merge_config, input_files[0].storage_path
        )

        max_pages = getattr(settings, 'PDFLY_MAX_PAGES', 500)
        total_pages = 0
        writer = PdfWriter()

        for input_file in input_files:
            if not os.path.exists(input_file.storage_path):
                raise ValueError(
                    f'Fichier introuvable : {input_file.original_filename}.'
                )

            reader = PdfReader(input_file.storage_path)

            if reader.is_encrypted and not reader.decrypt(''):
                raise ValueError(
                    f'Le fichier "{input_file.original_filename}" est '
                    "protege par un mot de passe d'ouverture."
                )

            page_count = len(reader.pages)
            total_pages += page_count

            if total_pages > max_pages:
                raise ValueError(
                    f'Le nombre total de pages depasse la limite autorisee '
                    f'({max_pages} pages maximum).'
                )

            for page in reader.pages:
                if target_dims:
                    page = normalize_page_to_size(
                        page, target_dims[0], target_dims[1]
                    )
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
