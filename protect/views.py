import os
from django.http import FileResponse, HttpResponse
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.throttling import AnonRateThrottle

from core.models import Operation
from core.utils import (
    validate_upload_batch,
    persist_input_files,
    purge_operation_files,
    check_pdf_encrypted,
    check_download_authorized,
)
from accounts.quota import (
    get_max_file_size,
    check_operation_quota,
    increment_operation_quota,
)
from .models import ProtectConfig
from .serializers import ProtectOperationSerializer
from .tasks import encrypt_pdf, decrypt_pdf


class UploadThrottle(AnonRateThrottle):
    scope = 'upload'


def _to_bool(value, default):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).lower() in ('1', 'true', 'yes', 'on')


class ProtectOperationCreateView(APIView):
    throttle_classes = [UploadThrottle]

    def post(self, request):
        files = request.FILES.getlist('files')
        action = request.data.get('action')

        if action not in (ProtectConfig.ACTION_PROTECT, ProtectConfig.ACTION_UNLOCK):
            return Response(
                {'error': "L'action doit etre 'protect' ou 'unlock'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if action == ProtectConfig.ACTION_UNLOCK and len(files) != 1:
            return Response(
                {'error': (
                    'Le deverrouillage ne traite qu\'un seul fichier a la '
                    'fois.'
                )},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            validate_upload_batch(
                files, max_file_size=get_max_file_size(request)
            )
        except ValueError as exc:
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        owner = request.user if request.user.is_authenticated else None
        operation = Operation.objects.create(
            type=Operation.TYPE_PROTECT, user=owner
        )

        try:
            persist_input_files(
                operation, files,
                reject_encrypted=(action == ProtectConfig.ACTION_PROTECT),
            )
        except ValueError as exc:
            purge_operation_files(operation.id)
            operation.delete()
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        if action == ProtectConfig.ACTION_UNLOCK:
            input_file = operation.input_files.first()
            if not check_pdf_encrypted(input_file.storage_path):
                purge_operation_files(operation.id)
                operation.delete()
                return Response(
                    {'error': "Ce fichier n'est pas protege par un mot de passe."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        ProtectConfig.objects.create(operation=operation, action=action)

        serializer = ProtectOperationSerializer(operation)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ProtectOperationDetailView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_PROTECT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = ProtectOperationSerializer(operation)
        return Response(serializer.data)


class ProtectOperationConfigView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_PROTECT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        config = ProtectConfig.objects.filter(operation=operation).first()
        if not config:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if config.action != ProtectConfig.ACTION_PROTECT:
            return Response(
                {'error': (
                    "La configuration n'est disponible que pour l'action "
                    "proteger."
                )},
                status=status.HTTP_400_BAD_REQUEST,
            )

        algorithm = request.data.get(
            'encryption_algorithm', ProtectConfig.ALGO_AES_256
        )
        valid_algos = [c[0] for c in ProtectConfig.ALGORITHM_CHOICES]
        if algorithm not in valid_algos:
            return Response(
                {'error': 'Algorithme de chiffrement invalide.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        config.encryption_algorithm = algorithm
        config.allow_printing = _to_bool(
            request.data.get('allow_printing'), True
        )
        config.allow_copying = _to_bool(
            request.data.get('allow_copying'), True
        )
        config.save()

        serializer = ProtectOperationSerializer(operation)
        return Response(serializer.data)


class ProtectOperationStartView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_PROTECT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if operation.status == Operation.STATUS_PROCESSING:
            return Response(
                {'error': 'Le traitement est deja en cours.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        config = ProtectConfig.objects.filter(operation=operation).first()
        if not config:
            return Response(
                {'error': 'La configuration est requise.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        password = request.data.get('password')
        if not password:
            return Response(
                {'error': 'Le mot de passe est requis.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        quota_error = check_operation_quota(request)
        if quota_error:
            return quota_error

        operation.status = Operation.STATUS_PENDING
        operation.error_message = None
        operation.save(update_fields=['status', 'error_message'])

        if config.action == ProtectConfig.ACTION_PROTECT:
            owner_password = request.data.get('owner_password') or None
            encrypt_pdf.delay(str(operation.id), password, owner_password)
        else:
            decrypt_pdf.delay(str(operation.id), password)

        increment_operation_quota(request)
        return Response({'status': 'processing'})


class ProtectOperationViewFileView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_PROTECT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        config = ProtectConfig.objects.filter(operation=operation).first()
        if config and config.action == ProtectConfig.ACTION_PROTECT:
            return Response(
                {'error': (
                    "La previsualisation n'est pas disponible pour un "
                    'document protege : il est chiffre et necessite le '
                    'mot de passe pour etre ouvert. Telechargez-le '
                    'directement.'
                )},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if operation.status != Operation.STATUS_SUCCESS:
            return Response(
                {'error': "Le fichier n'est pas encore disponible."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
        if not os.path.exists(result_path):
            # Cet endpoint n'est jamais atteint pour l'action proteger
            # (bloque plus haut) ni pour un deverrouillage multi-fichiers
            # (restreint a un seul fichier a la creation) : l'absence du
            # fichier ici est donc une veritable anomalie, jamais un cas
            # multi-fichiers a orienter vers le telechargement groupe.
            return Response(
                {'error': 'Fichier resultat introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        response = FileResponse(
            open(result_path, 'rb'), content_type='application/pdf'
        )
        response['Content-Disposition'] = 'inline; filename="unlocked.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response


class ProtectOperationDownloadView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_PROTECT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        auth_error = check_download_authorized(request, operation)
        if auth_error:
            return auth_error

        if operation.status != Operation.STATUS_SUCCESS:
            return Response(
                {'error': "Le fichier n'est pas encore disponible."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        work_dir = operation.get_work_dir()
        pdf_path = os.path.join(work_dir, 'result.pdf')
        zip_path = os.path.join(work_dir, 'result.zip')

        if os.path.exists(pdf_path):
            result_path = pdf_path
            content_type = 'application/pdf'
        elif os.path.exists(zip_path):
            result_path = zip_path
            content_type = 'application/zip'
        else:
            return Response(
                {'error': 'Fichier resultat introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        with open(result_path, 'rb') as f:
            content = f.read()

        operation.downloaded_at = timezone.now()
        operation.save(update_fields=['downloaded_at'])
        purge_operation_files(operation.id)

        config = ProtectConfig.objects.filter(operation=operation).first()
        is_protect = config and config.action == ProtectConfig.ACTION_PROTECT
        if content_type == 'application/zip':
            filename = 'protected.zip'
        elif is_protect:
            filename = 'protected.pdf'
        else:
            filename = 'unlocked.pdf'

        response = HttpResponse(content, content_type=content_type)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
