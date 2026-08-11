import os
import io
from celery import shared_task


def _hex_to_rgb(hex_color):
    h = hex_color.lstrip('#')
    return tuple(int(h[i:i+2], 16) / 255.0 for i in (0, 2, 4))


def _get_anchor(page_width, page_height, position):
    positions = {
        'center':       (page_width * 0.5,  page_height * 0.5),
        'top_left':     (page_width * 0.2,  page_height * 0.8),
        'top_right':    (page_width * 0.8,  page_height * 0.8),
        'bottom_left':  (page_width * 0.2,  page_height * 0.2),
        'bottom_right': (page_width * 0.8,  page_height * 0.2),
    }
    return positions.get(position, (page_width * 0.5, page_height * 0.5))


def _build_text_overlay(page_width, page_height, config):
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.lib.colors import Color

    packet = io.BytesIO()
    c = rl_canvas.Canvas(
        packet, pagesize=(float(page_width), float(page_height))
    )

    r, g, b = _hex_to_rgb(config.color or '#000000')
    alpha = max(0.0, min(1.0, (config.opacity or 30.0) / 100.0))
    c.setFillColor(Color(r, g, b, alpha=alpha))

    font = config.font_family or 'Helvetica'
    size = float(config.font_size or 48)
    c.setFont(font, size)

    c.saveState()
    if config.position == 'tiled':
        text_w = c.stringWidth(config.text_content or '', font, size)
        step_x = max(text_w + 60, 120)
        step_y = size + 60
        x = -step_x
        while x < float(page_width) + step_x:
            y = -step_y
            while y < float(page_height) + step_y:
                c.saveState()
                c.translate(x, y)
                c.rotate(config.rotation or 45.0)
                c.drawCentredString(0, 0, config.text_content or '')
                c.restoreState()
                y += step_y
            x += step_x
    else:
        cx, cy = _get_anchor(
            float(page_width), float(page_height), config.position
        )
        c.translate(cx, cy)
        c.rotate(config.rotation or 45.0)
        c.drawCentredString(0, 0, config.text_content or '')

    c.restoreState()
    c.save()
    packet.seek(0)
    return packet


def _build_image_overlay(page_width, page_height, config):
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.lib.utils import ImageReader
    from PIL import Image as PILImage
    import io as _io

    packet = _io.BytesIO()
    c = rl_canvas.Canvas(
        packet, pagesize=(float(page_width), float(page_height))
    )

    alpha = max(0.0, min(1.0, (config.opacity or 30.0) / 100.0))
    scale = float(config.image_scale or 0.3)

    img = PILImage.open(config.image_path).convert('RGBA')
    img_w, img_h = img.size
    r_ch, g_ch, b_ch, a_ch = img.split()
    new_a = a_ch.point(lambda x: int(x * alpha))
    img = PILImage.merge('RGBA', (r_ch, g_ch, b_ch, new_a))

    draw_w = float(page_width) * scale
    draw_h = draw_w * (img_h / img_w)

    buf = _io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    img_reader = ImageReader(buf)

    cx, cy = _get_anchor(
        float(page_width), float(page_height), config.position
    )

    c.saveState()
    c.translate(cx, cy)
    c.rotate(config.rotation or 0.0)
    c.drawImage(
        img_reader, -draw_w / 2, -draw_h / 2,
        width=draw_w, height=draw_h, mask='auto',
    )
    c.restoreState()

    c.save()
    packet.seek(0)
    return packet


def apply_watermark_to_pdf(input_path, output_path, config, target_pages=None):
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(input_path)
    writer = PdfWriter()
    total = len(reader.pages)

    if not target_pages:
        pages_to_mark = list(range(total))
    else:
        pages_to_mark = [p - 1 for p in target_pages if 1 <= p <= total]

    for i, page in enumerate(reader.pages):
        if i in pages_to_mark:
            w = float(page.mediabox.width)
            h = float(page.mediabox.height)

            if config.watermark_type == 'image' and config.image_path:
                overlay_buf = _build_image_overlay(w, h, config)
            else:
                overlay_buf = _build_text_overlay(w, h, config)

            from pypdf import PdfReader as _PR
            overlay_reader = _PR(overlay_buf)
            page.merge_page(overlay_reader.pages[0])

        writer.add_page(page)

    with open(output_path, 'wb') as f:
        writer.write(f)


def apply_watermark_to_single_page(
    input_path, output_path, config, page_number, target_pages=None
):
    """
    Extrait une seule page du document et y applique le filigrane si elle
    fait partie des pages ciblees. Utilise pour l'apercu : evite de traiter
    tout le document a chaque changement de parametre.
    Retourne le nombre total de pages du document source.
    """
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(input_path)
    total = len(reader.pages)
    idx = max(0, min(page_number - 1, total - 1))
    page = reader.pages[idx]

    is_targeted = (not target_pages) or ((idx + 1) in target_pages)
    if is_targeted:
        w = float(page.mediabox.width)
        h = float(page.mediabox.height)

        if config.watermark_type == 'image' and config.image_path:
            overlay_buf = _build_image_overlay(w, h, config)
        else:
            overlay_buf = _build_text_overlay(w, h, config)

        from pypdf import PdfReader as _PR
        page.merge_page(_PR(overlay_buf).pages[0])

    writer = PdfWriter()
    writer.add_page(page)
    with open(output_path, 'wb') as f:
        writer.write(f)

    return total


@shared_task(name='watermark.tasks.apply_watermark', bind=True)
def apply_watermark(self, operation_id):
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir, enforce_page_limit
    from .models import WatermarkConfig as WMConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        config = WMConfig.objects.get(operation=operation)
        work_dir = get_operation_dir(operation_id)
        input_files = InputFile.objects.filter(
            operation=operation
        ).order_by('order_index')

        if not input_files.exists():
            raise ValueError('Aucun fichier a traiter.')

        enforce_page_limit(
            sum((f.page_count or 0) for f in input_files)
        )

        from pypdf import PdfWriter
        writer = PdfWriter()

        target_pages = config.target_pages or []

        for input_file in input_files:
            if not os.path.exists(input_file.storage_path):
                raise ValueError(
                    f'Fichier introuvable : {input_file.original_filename}.'
                )

            tmp_output = input_file.storage_path + '.wm.pdf'
            apply_watermark_to_pdf(
                input_file.storage_path,
                tmp_output,
                config,
                target_pages if target_pages else None,
            )

            from pypdf import PdfReader
            reader = PdfReader(tmp_output)
            for page in reader.pages:
                writer.add_page(page)

            os.remove(tmp_output)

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
