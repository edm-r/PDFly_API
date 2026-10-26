import os
import tempfile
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


def _ocr_page_text(pdf_path, page_number, language):
    """Rasterise une seule page et lui applique Tesseract. N'est appele que
    pour les pages sans couche texte, ce qui evite d'appliquer l'OCR a un
    document entier lorsque ce n'est pas necessaire."""
    from pdf2image import convert_from_path
    import pytesseract

    pages = convert_from_path(
        pdf_path, first_page=page_number, last_page=page_number, dpi=300
    )
    if not pages:
        return ''
    return pytesseract.image_to_string(pages[0], lang=language)


@shared_task(name='extract.tasks.extract_text', bind=True)
def extract_text(self, operation_id):
    from pypdf import PdfReader
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir, enforce_page_limit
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

        enforce_page_limit(
            sum((f.page_count or 0) for f in input_files)
        )

        ocr_enabled = config.extract_mode == ExtractConfig.MODE_TEXT_AUTO_OCR
        language = config.ocr_language or ExtractConfig.LANG_FRENCH

        work_dir = get_operation_dir(operation_id)
        text_parts = []
        ocr_pages_used = 0

        for input_file in input_files:
            reader = PdfReader(input_file.storage_path)
            total = len(reader.pages)
            pages_to_extract = _pages_in_range(total, config.page_range)

            for idx in pages_to_extract:
                page = reader.pages[idx - 1]
                page_text = (page.extract_text() or '').strip()

                if not page_text and ocr_enabled:
                    page_text = _ocr_page_text(
                        input_file.storage_path, idx, language
                    ).strip()
                    if page_text:
                        ocr_pages_used += 1

                if page_text:
                    text_parts.append(page_text)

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
        config.ocr_pages_count = ocr_pages_used if ocr_enabled else None
        config.save(update_fields=['text_found', 'ocr_pages_count'])

        operation.status = Operation.STATUS_SUCCESS
        operation.save(update_fields=['status'])

    except Exception as exc:
        if operation is not None:
            operation.status = Operation.STATUS_FAILED
            operation.error_message = str(exc)
            operation.save(update_fields=['status', 'error_message'])
        raise


@shared_task(name='extract.tasks.extract_searchable_pdf', bind=True)
def extract_searchable_pdf(self, operation_id):
    """
    Mode 3 : transforme un ou plusieurs PDF scannes en un unique PDF
    recherchable via ocrmypdf, qui superpose une couche de texte invisible
    sur l'image d'origine sans en modifier l'apparence. skip_text=True
    reproduit la meme economie que le mode 2 : les pages disposant deja
    d'une couche texte ne sont pas re-OCRisees.
    """
    import ocrmypdf
    from pypdf import PdfReader, PdfWriter
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir, enforce_page_limit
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

        enforce_page_limit(
            sum((f.page_count or 0) for f in input_files)
        )

        language = config.ocr_language or ExtractConfig.LANG_FRENCH
        work_dir = get_operation_dir(operation_id)

        ocr_output_paths = []
        pages_needing_ocr = 0

        for idx, input_file in enumerate(input_files):
            reader = PdfReader(input_file.storage_path)
            pages_needing_ocr += sum(
                1 for p in reader.pages
                if not (p.extract_text() or '').strip()
            )

            ocr_out_path = os.path.join(work_dir, f'ocr_{idx}.pdf')
            # OCRmyPDF refuse tout chiffrement, meme si le PDF s'ouvre sans
            # mot de passe. Conserver l'original et nettoyer la copie de
            # travail egalement en cas d'echec du traitement.
            with tempfile.TemporaryDirectory(
                prefix=f'ocr_input_{idx}_', dir=work_dir,
            ) as temp_dir:
                ocr_input_path = input_file.storage_path
                if reader.is_encrypted:
                    import pikepdf
                    ocr_input_path = os.path.join(temp_dir, 'input.pdf')
                    with pikepdf.open(input_file.storage_path, password='') as pdf:
                        pdf.save(ocr_input_path)
                ocrmypdf.ocr(
                    ocr_input_path,
                    ocr_out_path,
                    language=language,
                    skip_text=True,
                    progress_bar=False,
                )
            ocr_output_paths.append(ocr_out_path)

        writer = PdfWriter()
        for path in ocr_output_paths:
            reader = PdfReader(path)
            for page in reader.pages:
                writer.add_page(page)

        output_path = os.path.join(work_dir, 'result.pdf')
        with open(output_path, 'wb') as f:
            writer.write(f)

        for path in ocr_output_paths:
            os.remove(path)

        final_reader = PdfReader(output_path)
        final_text = ''.join(
            (p.extract_text() or '') for p in final_reader.pages
        )

        config.ocr_pages_count = pages_needing_ocr
        config.text_found = bool(final_text.strip())
        config.save(update_fields=['ocr_pages_count', 'text_found'])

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
    from core.utils import get_operation_dir, enforce_page_limit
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

        enforce_page_limit(
            sum((f.page_count or 0) for f in input_files)
        )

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
