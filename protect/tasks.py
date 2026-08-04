import os
from celery import shared_task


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
    from pypdf import PdfReader, PdfWriter
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir
    from .models import ProtectConfig

    operation = None
    try:
        operation = Operation.objects.get(id=operation_id)
        operation.status = Operation.STATUS_PROCESSING
        operation.save(update_fields=['status'])

        config = ProtectConfig.objects.get(operation=operation)
        input_file = InputFile.objects.filter(
            operation=operation
        ).order_by('order_index').first()
        if not input_file:
            raise ValueError('Aucun fichier a proteger.')

        reader = PdfReader(input_file.storage_path)
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)

        algorithm = (
            'AES-256'
            if config.encryption_algorithm == ProtectConfig.ALGO_AES_256
            else 'AES-128'
        )
        perms = _build_permissions(config.allow_printing, config.allow_copying)

        writer.encrypt(
            user_password=password,
            owner_password=owner_password or None,
            permissions_flag=perms,
            algorithm=algorithm,
        )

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


@shared_task(name='protect.tasks.decrypt_pdf', bind=True)
def decrypt_pdf(self, operation_id, password):
    from pypdf import PdfReader, PdfWriter, PasswordType
    from core.models import Operation, InputFile
    from core.utils import get_operation_dir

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
