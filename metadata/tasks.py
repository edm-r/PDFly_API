import os
import zipfile
from celery import shared_task


def read_original_metadata(pdf_path):
    """Lecture seule des metadonnees standard, utilisee de maniere
    synchrone a l'upload (section 2.8 : affichage immediat sans attendre
    de traitement asynchrone)."""
    import pikepdf

    with pikepdf.open(pdf_path) as pdf:
        info = pdf.docinfo
        if not info:
            return {}

        def _get(key):
            value = info.get(key)
            return str(value) if value else None

        return {
            'title': _get('/Title'),
            'author': _get('/Author'),
            'subject': _get('/Subject'),
            'keywords': _get('/Keywords'),
            'creator': _get('/Creator'),
            'producer': _get('/Producer'),
            'creation_date': _get('/CreationDate'),
            'modification_date': _get('/ModDate'),
        }


def _apply_metadata(input_path, output_path, config):
    """
    Utilise pikepdf plutot qu'une reconstruction via PdfWriter : un
    PdfWriter fraichement cree n'herite pas des metadonnees du document
    d'origine (il injecte son propre /Producer par defaut), ce qui
    obligerait a recopier manuellement chaque champ non modifie. pikepdf
    opere directement sur le dictionnaire d'information existant, ce qui
    garantit qu'un champ non touche reste inchange, et que la suppression
    totale retire reellement le dictionnaire /Info (et le flux XMP s'il
    existe) plutot que de le vider en conservant une entree residuelle.
    """
    import pikepdf

    with pikepdf.open(input_path) as pdf:
        if config.clear_all:
            if '/Info' in pdf.trailer:
                del pdf.trailer['/Info']
            if '/Metadata' in pdf.Root:
                del pdf.Root['/Metadata']
        else:
            if config.new_title is not None:
                pdf.docinfo['/Title'] = config.new_title
            if config.new_author is not None:
                pdf.docinfo['/Author'] = config.new_author
            if config.new_subject is not None:
                pdf.docinfo['/Subject'] = config.new_subject
            if config.new_keywords is not None:
                pdf.docinfo['/Keywords'] = config.new_keywords

        pdf.save(output_path)


@shared_task(name='metadata.tasks.rewrite_metadata', bind=True)
def rewrite_metadata(self, operation_id):
    from core.models import Operation, InputFile, OutputFile
    from core.utils import get_operation_dir, enforce_page_limit
    from .models import MetadataConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        config = MetadataConfig.objects.get(operation=operation)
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

        if len(input_files) == 1:
            output_path = os.path.join(work_dir, 'result.pdf')
            _apply_metadata(input_files[0].storage_path, output_path, config)
        else:
            outputs_dir = os.path.join(work_dir, 'outputs')
            os.makedirs(outputs_dir, exist_ok=True)

            for idx, input_file in enumerate(input_files):
                out_name = f'cleaned_{input_file.original_filename}'
                out_path = os.path.join(outputs_dir, out_name)
                _apply_metadata(input_file.storage_path, out_path, config)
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

        operation.status = Operation.STATUS_SUCCESS
        operation.save(update_fields=['status'])

    except Exception as exc:
        if operation is not None:
            operation.status = Operation.STATUS_FAILED
            operation.error_message = str(exc)
            operation.save(update_fields=['status', 'error_message'])
        raise
