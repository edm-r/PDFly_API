import os
import zipfile
from celery import shared_task


def _encrypt_one(src_path, dst_path, password, owner_password, algorithm, perms):
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(src_path)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)

    writer.encrypt(
        user_password=password,
        owner_password=owner_password or None,
        permissions_flag=perms,
        algorithm=algorithm,
    )

    with open(dst_path, 'wb') as f:
        writer.write(f)


def _build_permissions(allow_printing, allow_copying):
    from pypdf.constants import UserAccessPermissions as UAP

    perms = (
        UAP.PRINT | UAP.MODIFY | UAP.EXTRACT | UAP.ADD_OR_MODIFY
        | UAP.FILL_FORM_FIELDS | UAP.EXTRACT_TEXT_AND_GRAPHICS
        | UAP.ASSEMBLE_DOC | UAP.PRINT_TO_REPRESENTATION
    )
    if not allow_printing:
        perms &= ~(UAP.PRINT | UAP.PRINT_TO_REPRESENTATION)
    if not allow_copying:
        perms &= ~(UAP.EXTRACT | UAP.EXTRACT_TEXT_AND_GRAPHICS)
    return perms


@shared_task(name='protect.tasks.encrypt_pdf', bind=True)
def encrypt_pdf(self, operation_id, password, owner_password=None):
    from core.models import Operation, InputFile, OutputFile
    from core.utils import get_operation_dir, enforce_page_limit
    from .models import ProtectConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        config = ProtectConfig.objects.get(operation=operation)
        input_files = list(
            InputFile.objects.filter(operation=operation).order_by(
                'order_index'
            )
        )
        if not input_files:
            raise ValueError('Aucun fichier a proteger.')

        enforce_page_limit(
            sum((f.page_count or 0) for f in input_files)
        )

        algorithm = (
            'AES-256'
            if config.encryption_algorithm == ProtectConfig.ALGO_AES_256
            else 'AES-128'
        )
        perms = _build_permissions(config.allow_printing, config.allow_copying)

        work_dir = get_operation_dir(operation_id)

        # Le module Protection accepte plusieurs fichiers pour l'action
        # proteger (section 2.6 de la spec) : chacun est chiffre
        # individuellement avec la meme configuration. Comme pour la
        # compression (compress/tasks.py), un seul fichier produit un
        # result.pdf direct, plusieurs fichiers produisent une archive ZIP,
        # afin de ne jamais traiter silencieusement que le premier fichier
        # en ignorant les suivants.
        if len(input_files) == 1:
            output_path = os.path.join(work_dir, 'result.pdf')
            _encrypt_one(
                input_files[0].storage_path, output_path,
                password, owner_password, algorithm, perms,
            )
        else:
            outputs_dir = os.path.join(work_dir, 'outputs')
            os.makedirs(outputs_dir, exist_ok=True)

            for idx, input_file in enumerate(input_files):
                out_name = f'protected_{input_file.original_filename}'
                out_path = os.path.join(outputs_dir, out_name)
                _encrypt_one(
                    input_file.storage_path, out_path,
                    password, owner_password, algorithm, perms,
                )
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


@shared_task(name='protect.tasks.decrypt_pdf', bind=True)
def decrypt_pdf(self, operation_id, password):
    from pypdf import PdfReader, PdfWriter, PasswordType
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir, enforce_page_limit

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        input_file = InputFile.objects.filter(
            operation=operation
        ).order_by('order_index').first()
        if not input_file:
            raise ValueError('Aucun fichier a deverrouiller.')

        reader = PdfReader(input_file.storage_path)
        if reader.is_encrypted:
            result = reader.decrypt(password)
            if result == PasswordType.NOT_DECRYPTED:
                raise ValueError('Mot de passe incorrect.')

        # Le nombre de pages d'un fichier chiffre n'est pas connu avant
        # dechiffrement (page_count est absent en base pour ce cas, voir
        # persist_input_files) : la verification ne peut se faire qu'ici,
        # une fois le mot de passe valide.
        enforce_page_limit(len(reader.pages))

        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)

        work_dir = get_operation_dir(operation_id)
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
