import os
import zipfile
from celery import shared_task


def _pages_in_range(total, page_range):
    if not page_range:
        return list(range(1, total + 1))
    pages = set()
    for r in page_range:
        start = max(1, int(r.get('start', 1)))
        end = min(total, int(r.get('end', start)))
        pages.update(range(start, end + 1))
    return sorted(pages)


@shared_task(name='extract.tasks.extract_text', bind=True)
def extract_text(self, operation_id):
    from pypdf import PdfReader
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir
    from .models import ExtractConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        config = ExtractConfig.objects.get(operation=operation)
        input_files = list(
            InputFile.objects.filter(operation=operation).order_by(
                'order_index'
            )
        )
        if not input_files:
            raise ValueError('Aucun fichier a traiter.')

        work_dir = get_operation_dir(operation_id)
        text_parts = []

        for input_file in input_files:
            reader = PdfReader(input_file.storage_path)
            total = len(reader.pages)
            pages_to_extract = _pages_in_range(total, config.page_range)
            for idx in pages_to_extract:
                page = reader.pages[idx - 1]
                page_text = page.extract_text() or ''
                if page_text.strip():
                    text_parts.append(page_text.strip())

        full_text = '\n\n'.join(text_parts)
        text_found = bool(full_text.strip())

        if config.output_format == ExtractConfig.FORMAT_DOCX:
            from docx import Document
            doc = Document()
            if text_found:
                for paragraph in full_text.split('\n\n'):
                    doc.add_paragraph(paragraph)
            else:
                doc.add_paragraph(
                    "Aucun texte n'a ete detecte dans ce document."
                )
            output_path = os.path.join(work_dir, 'result.docx')
            doc.save(output_path)
        else:
            output_path = os.path.join(work_dir, 'result.txt')
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write(full_text)

        config.text_found = text_found
        config.save(update_fields=['text_found'])

        operation.status = Operation.STATUS_SUCCESS
        operation.save(update_fields=['status'])

    except Exception as exc:
        if operation is not None:
            operation.status = Operation.STATUS_FAILED
            operation.error_message = str(exc)
            operation.save(update_fields=['status', 'error_message'])
        raise


@shared_task(name='extract.tasks.extract_images', bind=True)
def extract_images(self, operation_id):
    from pypdf import PdfReader
    from core.models import Operation, InputFile, OutputFile
    from core.utils import get_operation_dir
    from .models import ExtractConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        config = ExtractConfig.objects.get(operation=operation)
        input_files = list(
            InputFile.objects.filter(operation=operation).order_by(
                'order_index'
            )
        )
        if not input_files:
            raise ValueError('Aucun fichier a traiter.')

        work_dir = get_operation_dir(operation_id)
        outputs_dir = os.path.join(work_dir, 'outputs')
        os.makedirs(outputs_dir, exist_ok=True)

        image_idx = 0
        for input_file in input_files:
            reader = PdfReader(input_file.storage_path)
            total = len(reader.pages)
            pages_to_extract = _pages_in_range(total, config.page_range)
            for page_num in pages_to_extract:
                page = reader.pages[page_num - 1]
                for img in page.images:
                    image_idx += 1
                    fmt = (img.image.format or 'PNG').upper()
                    is_jpeg = fmt in ('JPEG', 'JPG')
                    ext = 'jpg' if is_jpeg else 'png'
                    filename = f'image_{image_idx:03d}.{ext}'
                    out_path = os.path.join(outputs_dir, filename)

                    pil_image = img.image
                    if is_jpeg and pil_image.mode in ('RGBA', 'P'):
                        pil_image = pil_image.convert('RGB')
                    pil_image.save(
                        out_path, format='JPEG' if is_jpeg else 'PNG'
                    )

                    OutputFile.objects.create(
                        operation=operation,
                        filename=filename,
                        storage_path=out_path,
                        order_index=image_idx - 1,
                    )

        config.image_count = image_idx
        config.save(update_fields=['image_count'])

        if image_idx > 0:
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
