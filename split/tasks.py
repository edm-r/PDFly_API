import os
import zipfile
from celery import shared_task


def _extract_range(reader, writer_cls, start, end):
    total = len(reader.pages)
    start = max(1, start)
    end = min(total, end)
    if start > end:
        return None
    writer = writer_cls()
    for i in range(start - 1, end):
        writer.add_page(reader.pages[i])
    return writer


@shared_task(name='split.tasks.split_pdf', bind=True)
def split_pdf(self, operation_id):
    from pypdf import PdfReader, PdfWriter
    from core.models import Operation, InputFile, OutputFile
    from core.utils import get_operation_dir, enforce_page_limit
    from .models import SplitConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        config = SplitConfig.objects.get(operation=operation)
        input_file = InputFile.objects.filter(
            operation=operation
        ).order_by('order_index').first()

        if not input_file:
            raise ValueError('Aucun fichier a decouper.')

        enforce_page_limit(input_file.page_count or 0)

        work_dir = get_operation_dir(operation_id)
        outputs_dir = os.path.join(work_dir, 'outputs')
        os.makedirs(outputs_dir, exist_ok=True)

        reader = PdfReader(input_file.storage_path)
        total = len(reader.pages)
        produced = []

        if config.split_mode == SplitConfig.MODE_RANGES:
            ranges = config.page_ranges or []
            if not ranges:
                raise ValueError('Aucune plage de pages definie.')
            for r in ranges:
                start = int(r.get('start', 1))
                end = int(r.get('end', start))
                writer = _extract_range(reader, PdfWriter, start, end)
                if writer is not None:
                    produced.append((f'pages_{start}-{end}.pdf', writer))

        elif config.split_mode == SplitConfig.MODE_EVERY_N:
            n = config.pages_per_split or 0
            if n < 1:
                raise ValueError(
                    'Le nombre de pages par fichier doit etre superieur a '
                    'zero.'
                )
            page = 1
            while page <= total:
                end = min(page + n - 1, total)
                writer = _extract_range(reader, PdfWriter, page, end)
                if writer is not None:
                    produced.append((f'pages_{page}-{end}.pdf', writer))
                page = end + 1

        elif config.split_mode == SplitConfig.MODE_SELECTION:
            pages = sorted(
                {p for p in (config.selected_pages or []) if 1 <= p <= total}
            )
            if not pages:
                raise ValueError('Aucune page valide selectionnee.')
            writer = PdfWriter()
            for p in pages:
                writer.add_page(reader.pages[p - 1])
            produced.append(('selection.pdf', writer))

        else:
            raise ValueError('Mode de decoupage invalide.')

        if not produced:
            raise ValueError(
                "Le decoupage n'a produit aucun fichier. Verifiez les "
                'parametres saisis.'
            )

        for idx, (filename, writer) in enumerate(produced):
            out_path = os.path.join(outputs_dir, filename)
            with open(out_path, 'wb') as f:
                writer.write(f)
            OutputFile.objects.create(
                operation=operation,
                filename=filename,
                storage_path=out_path,
                order_index=idx,
                page_count=len(writer.pages),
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

        operation.status = Operation.STATUS_SUCCESS
        operation.save(update_fields=['status'])

    except Exception as exc:
        if operation is not None:
            operation.status = Operation.STATUS_FAILED
            operation.error_message = str(exc)
            operation.save(update_fields=['status', 'error_message'])
        raise
