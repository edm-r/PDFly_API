import os
import shutil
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
    from . import jbig2 as jbig2_module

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

        # Contrairement aux autres modules, la compression n'applique pas
        # le garde-fou generique enforce_page_limit (core/utils.py) :
        # traiter de tres gros documents scannes (plusieurs centaines de
        # pages) est un cas d'usage legitime central de ce module (voir
        # sous-module JBIG2, section 2.3.1 de la spec, concu et teste
        # specifiquement pour ce profil de document). La protection anti
        # deni de service reste assuree par le timeout Ghostscript
        # (PDFLY_PROCESSING_TIMEOUT) et par le seuil dedie et plus
        # conservateur JBIG2_MAX_PAGES (compress/jbig2.py).
        timeout = getattr(settings, 'PDFLY_PROCESSING_TIMEOUT', 120)
        # L'encodage JBIG2 en mode symboles est nettement plus lent que
        # Ghostscript a nombre de pages egal (voir compress/jbig2.py,
        # JBIG2_MAX_PAGES) ; un delai dedie, plus genereux, lui est
        # accorde plutot que de reutiliser le delai standard.
        jbig2_timeout = getattr(settings, 'PDFLY_JBIG2_TIMEOUT', 180)
        used_jbig2_reencoding = False

        def compress_with_standard_pipeline(src_path, dst_path):
            if config.compression_level == CompressionConfig.LEVEL_LOSSLESS:
                compress_lossless(src_path, dst_path)
            else:
                compress_with_ghostscript(
                    src_path, dst_path, config.compression_level, timeout
                )

        def compress_one(src_path, dst_path):
            nonlocal used_jbig2_reencoding

            attempted_jbig2 = False
            if (
                config.compression_level != CompressionConfig.LEVEL_LOSSLESS
                and jbig2_module.is_jbig2enc_available()
            ):
                try:
                    from pypdf import PdfReader
                    jbig2_pages = jbig2_module.detect_jbig2_pages(src_path)
                    total_pages = len(PdfReader(src_path).pages)
                    if jbig2_module.should_attempt_jbig2_reencoding(
                        jbig2_pages, total_pages,
                        max_pages=jbig2_module.JBIG2_MAX_PAGES,
                    ):
                        jbig2_module.compress_with_jbig2_submodule(
                            src_path, dst_path, jbig2_pages, total_pages,
                            compress_with_standard_pipeline,
                            jbig2_timeout,
                        )
                        attempted_jbig2 = True
                except Exception:
                    # Repli silencieux sur le pipeline standard : ce
                    # sous-module est une optimisation, pas une exigence ;
                    # son echec ne doit jamais faire echouer la
                    # compression dans son ensemble. used_jbig2_reencoding
                    # n'est pas reinitialise ici : dans un traitement
                    # multi-fichiers, l'echec de ce sous-module sur un
                    # fichier ne doit pas effacer un succes deja obtenu
                    # sur un fichier precedent.
                    attempted_jbig2 = False

            if not attempted_jbig2:
                compress_with_standard_pipeline(src_path, dst_path)

            # Garde-fou : certains PDF (scans encodes en JBIG2, deja tres
            # optimises) ressortent plus gros apres reencodage, Ghostscript
            # ne sachant pas reecrire du JBIG2. Ne jamais livrer un
            # resultat pire que l'original. Le flag used_jbig2_reencoding
            # n'est confirme qu'ici : si ce garde-fou restaure l'original,
            # le sous-module n'a pas ete reellement utilise dans le
            # resultat livre, meme s'il s'est execute sans erreur.
            if os.path.getsize(dst_path) > os.path.getsize(src_path):
                shutil.copyfile(src_path, dst_path)
                attempted_jbig2 = False

            if attempted_jbig2:
                used_jbig2_reencoding = True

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
        config.used_jbig2_reencoding = used_jbig2_reencoding
        config.save(
            update_fields=['compressed_size_bytes', 'used_jbig2_reencoding']
        )

        operation.status = Operation.STATUS_SUCCESS
        operation.save(update_fields=['status'])

    except Exception as exc:
        if operation is not None:
            operation.status = Operation.STATUS_FAILED
            operation.error_message = str(exc)
            operation.save(update_fields=['status', 'error_message'])
        raise
