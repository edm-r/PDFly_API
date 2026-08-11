import os
import zipfile

import pytest
from pypdf import PdfReader, PasswordType
from pypdf.constants import UserAccessPermissions as UAP

from core.models import Operation, InputFile, OutputFile
from protect.models import ProtectConfig
from protect.tasks import encrypt_pdf, decrypt_pdf, _build_permissions
from conftest import make_pdf_bytes, make_encrypted_pdf_bytes

pytestmark = pytest.mark.django_db


def _make_operation_with_files(count=1, texts=None):
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    texts = texts or [f'content {i}' for i in range(count)]
    for i, text in enumerate(texts):
        file_path = os.path.join(inputs_dir, f'doc{i}.pdf')
        with open(file_path, 'wb') as f:
            f.write(make_pdf_bytes(text))
        InputFile.objects.create(
            operation=operation,
            original_filename=f'doc{i}.pdf',
            storage_path=file_path,
            order_index=i,
            page_count=1,
        )
    return operation


# --- _build_permissions ---

def test_build_permissions_all_allowed():
    perms = _build_permissions(allow_printing=True, allow_copying=True)
    assert perms & UAP.PRINT
    assert perms & UAP.EXTRACT


def test_build_permissions_printing_disabled():
    perms = _build_permissions(allow_printing=False, allow_copying=True)
    assert not (perms & UAP.PRINT)
    assert not (perms & UAP.PRINT_TO_REPRESENTATION)
    assert perms & UAP.EXTRACT


def test_build_permissions_copying_disabled():
    perms = _build_permissions(allow_printing=True, allow_copying=False)
    assert perms & UAP.PRINT
    assert not (perms & UAP.EXTRACT)
    assert not (perms & UAP.EXTRACT_TEXT_AND_GRAPHICS)


def test_build_permissions_both_disabled():
    perms = _build_permissions(allow_printing=False, allow_copying=False)
    assert not (perms & UAP.PRINT)
    assert not (perms & UAP.EXTRACT)


# --- encrypt_pdf : single file (nominal) ---

def test_encrypt_pdf_single_file_aes256():
    operation = _make_operation_with_files(count=1)
    ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT,
        encryption_algorithm=ProtectConfig.ALGO_AES_256,
    )

    encrypt_pdf(str(operation.id), password='secret123')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    assert os.path.exists(result_path)
    assert not os.path.exists(
        os.path.join(operation.get_work_dir(), 'result.zip')
    )

    reader = PdfReader(result_path)
    assert reader.is_encrypted
    assert reader.decrypt('secret123') != PasswordType.NOT_DECRYPTED


def test_encrypt_pdf_single_file_aes128():
    operation = _make_operation_with_files(count=1)
    ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT,
        encryption_algorithm=ProtectConfig.ALGO_AES_128,
    )

    encrypt_pdf(str(operation.id), password='secret123')

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert reader.is_encrypted
    assert reader.decrypt('secret123') != PasswordType.NOT_DECRYPTED


def test_encrypt_pdf_owner_password_also_opens_document():
    operation = _make_operation_with_files(count=1)
    ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT,
    )

    encrypt_pdf(str(operation.id), password='user123', owner_password='owner456')

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert reader.decrypt('owner456') != PasswordType.NOT_DECRYPTED


def test_encrypt_pdf_wrong_password_does_not_open():
    operation = _make_operation_with_files(count=1)
    ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT,
    )

    encrypt_pdf(str(operation.id), password='correct-password')

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert reader.decrypt('wrong-password') == PasswordType.NOT_DECRYPTED


# --- encrypt_pdf : multi-file (regression - voir protect/tasks.py) ---
# Trouve en lisant le code avant les tests e2e : le frontend autorise
# plusieurs fichiers pour l'action proteger (conforme a la spec section
# 2.6), mais la tache ne traitait que le premier fichier uploade, les
# suivants etant silencieusement ignores sans aucune erreur.

def test_encrypt_pdf_multiple_files_produces_zip_with_all_files():
    operation = _make_operation_with_files(
        count=3, texts=['Doc A', 'Doc B', 'Doc C']
    )
    ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT,
    )

    encrypt_pdf(str(operation.id), password='secret123')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    work_dir = operation.get_work_dir()
    zip_path = os.path.join(work_dir, 'result.zip')
    assert os.path.exists(zip_path)
    assert not os.path.exists(os.path.join(work_dir, 'result.pdf'))

    with zipfile.ZipFile(zip_path) as zf:
        names = sorted(zf.namelist())
    assert names == [
        'protected_doc0.pdf', 'protected_doc1.pdf', 'protected_doc2.pdf'
    ]

    outputs = list(
        OutputFile.objects.filter(operation=operation).order_by('order_index')
    )
    assert len(outputs) == 3

    # Chacun des 3 fichiers doit etre reellement chiffre et ouvrable avec
    # le mot de passe fourni, pas seulement le premier.
    for out in outputs:
        reader = PdfReader(out.storage_path)
        assert reader.is_encrypted
        assert reader.decrypt('secret123') != PasswordType.NOT_DECRYPTED


def test_encrypt_pdf_multiple_files_applies_same_config_to_all():
    operation = _make_operation_with_files(count=2)
    ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT,
        allow_printing=False, allow_copying=False,
    )

    encrypt_pdf(str(operation.id), password='secret123')

    work_dir = operation.get_work_dir()
    with zipfile.ZipFile(os.path.join(work_dir, 'result.zip')) as zf:
        assert len(zf.namelist()) == 2


def test_encrypt_pdf_rejects_beyond_page_limit(settings):
    settings.PDFLY_MAX_PAGES = 1
    operation = _make_operation_with_files(count=2)
    ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT,
    )

    with pytest.raises(ValueError):
        encrypt_pdf(str(operation.id), password='secret123')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'nombre total de pages' in operation.error_message


def test_encrypt_pdf_no_input_files_fails():
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)
    ProtectConfig.objects.create(
        operation=operation, action=ProtectConfig.ACTION_PROTECT,
    )

    with pytest.raises(ValueError):
        encrypt_pdf(str(operation.id), password='secret123')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'Aucun fichier' in operation.error_message


def test_encrypt_pdf_missing_config_fails():
    operation = _make_operation_with_files(count=1)

    with pytest.raises(ProtectConfig.DoesNotExist):
        encrypt_pdf(str(operation.id), password='secret123')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED


# --- decrypt_pdf ---

def _make_operation_with_encrypted_file(password='secret'):
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)

    file_path = os.path.join(inputs_dir, 'locked.pdf')
    with open(file_path, 'wb') as f:
        f.write(make_encrypted_pdf_bytes(password=password))

    InputFile.objects.create(
        operation=operation, original_filename='locked.pdf',
        storage_path=file_path, order_index=0,
    )
    return operation


def test_decrypt_pdf_rejects_beyond_page_limit(settings):
    """Le nombre de pages d'un fichier chiffre n'est connu qu'apres
    dechiffrement (page_count est absent en base) : la limite doit donc
    etre appliquee une fois le mot de passe verifie, pas avant."""
    settings.PDFLY_MAX_PAGES = 0
    operation = _make_operation_with_encrypted_file(password='secret')

    with pytest.raises(ValueError):
        decrypt_pdf(str(operation.id), password='secret')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'nombre total de pages' in operation.error_message


def test_decrypt_pdf_success():
    operation = _make_operation_with_encrypted_file(password='secret')

    decrypt_pdf(str(operation.id), password='secret')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS

    result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
    reader = PdfReader(result_path)
    assert not reader.is_encrypted
    assert len(reader.pages) == 1


def test_decrypt_pdf_wrong_password_fails():
    operation = _make_operation_with_encrypted_file(password='secret')

    with pytest.raises(ValueError):
        decrypt_pdf(str(operation.id), password='wrong')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'incorrect' in operation.error_message.lower()


def test_decrypt_pdf_no_input_file_fails():
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)

    with pytest.raises(ValueError):
        decrypt_pdf(str(operation.id), password='secret')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_FAILED
    assert 'Aucun fichier' in operation.error_message


def test_decrypt_pdf_not_actually_encrypted_passes_through():
    """Cas defensif : la vue empeche normalement ce scenario (elle exige
    un fichier chiffre pour l'action deverrouiller), mais la tache ne doit
    pas planter si jamais un fichier non chiffre lui parvient malgre
    tout."""
    operation = Operation.objects.create(type=Operation.TYPE_PROTECT)
    work_dir = operation.get_work_dir()
    inputs_dir = os.path.join(work_dir, 'inputs')
    os.makedirs(inputs_dir, exist_ok=True)
    file_path = os.path.join(inputs_dir, 'plain.pdf')
    with open(file_path, 'wb') as f:
        f.write(make_pdf_bytes())
    InputFile.objects.create(
        operation=operation, original_filename='plain.pdf',
        storage_path=file_path, order_index=0,
    )

    decrypt_pdf(str(operation.id), password='whatever')

    operation.refresh_from_db()
    assert operation.status == Operation.STATUS_SUCCESS
