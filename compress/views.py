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
    check_download_authorized,
)
from accounts.quota import (
    get_max_file_size,
    check_operation_quota,
    increment_operation_quota,
)
from accounts.quota import get_plan
from accounts.models import Subscription
from .models import CompressionConfig
from .serializers import CompressOperationSerializer
from .tasks import compress_pdfs

# Niveaux reserves au palier Pro (spec 15.1 : "acces aux reglages
# avances tels que le niveau de compression maximal reserve au palier
# Pro") : 'low'/'balanced' restent ouverts a tous, seuls les deux
# niveaux les plus agressifs sont restreints.
PRO_ONLY_COMPRESSION_LEVELS = {
    CompressionConfig.LEVEL_MAXIMUM, CompressionConfig.LEVEL_LOSSLESS,
}


class UploadThrottle(AnonRateThrottle):
    scope = 'upload'


class CompressOperationCreateView(APIView):
    throttle_classes = [UploadThrottle]

    def post(self, request):
        files = request.FILES.getlist('files')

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
            type=Operation.TYPE_COMPRESS, user=owner
        )

        try:
            persist_input_files(operation, files)
        except ValueError as exc:
            purge_operation_files(operation.id)
            operation.delete()
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        CompressionConfig.objects.create(
            operation=operation,
            original_size_bytes=sum(f.size for f in files),
        )

        serializer = CompressOperationSerializer(operation)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class CompressOperationDetailView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_COMPRESS
            )
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = CompressOperationSerializer(operation)
        return Response(serializer.data)


class CompressOperationConfigView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_COMPRESS
            )
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        level = request.data.get('compression_level', 'balanced')
        valid_levels = [c[0] for c in CompressionConfig.LEVEL_CHOICES]
        if level not in valid_levels:
            return Response(
                {'error': 'Niveau de compression invalide.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if (
            level in PRO_ONLY_COMPRESSION_LEVELS
            and get_plan(request.user) != Subscription.PLAN_PRO
        ):
            return Response(
                {
                    'error': (
                        'Ce niveau de compression est reserve au palier '
                        'Pro. Passez au palier Pro pour y acceder.'
                    ),
                    'code': 'pro_required',
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        config, _ = CompressionConfig.objects.get_or_create(
            operation=operation
        )
        config.compression_level = level
        config.save(update_fields=['compression_level'])

        serializer = CompressOperationSerializer(operation)
        return Response(serializer.data)


class CompressOperationStartView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_COMPRESS
            )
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

        if not CompressionConfig.objects.filter(operation=operation).exists():
            return Response(
                {'error': 'La configuration de compression est requise.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        quota_error = check_operation_quota(request)
        if quota_error:
            return quota_error

        operation.status = Operation.STATUS_PENDING
        operation.error_message = None
        operation.save(update_fields=['status', 'error_message'])

        compress_pdfs.delay(str(operation.id))
        increment_operation_quota(request)
        return Response({'status': 'processing'})


class CompressOperationViewFileView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_COMPRESS
            )
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if operation.status != Operation.STATUS_SUCCESS:
            return Response(
                {'error': "Le fichier n'est pas encore disponible."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
        if not os.path.exists(result_path):
            return Response(
                {'error': (
                    'La previsualisation est disponible uniquement pour '
                    'une compression a fichier unique. Utilisez le '
                    'telechargement groupe pour recuperer vos fichiers.'
                )},
                status=status.HTTP_400_BAD_REQUEST,
            )

        response = FileResponse(
            open(result_path, 'rb'), content_type='application/pdf'
        )
        response['Content-Disposition'] = 'inline; filename="compressed.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response


class CompressOperationDownloadView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_COMPRESS
            )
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
            filename, path, content_type = (
                'compressed.pdf', pdf_path, 'application/pdf'
            )
        elif os.path.exists(zip_path):
            filename, path, content_type = (
                'compressed.zip', zip_path, 'application/zip'
            )
        else:
            return Response(
                {'error': 'Fichier resultat introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        with open(path, 'rb') as f:
            content = f.read()

        operation.downloaded_at = timezone.now()
        operation.save(update_fields=['downloaded_at'])
        purge_operation_files(operation.id)

        response = HttpResponse(content, content_type=content_type)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
