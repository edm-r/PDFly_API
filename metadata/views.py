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
from .models import MetadataConfig
from .serializers import MetadataOperationSerializer
from .tasks import read_original_metadata, rewrite_metadata


class UploadThrottle(AnonRateThrottle):
    scope = 'upload'


class MetadataOperationCreateView(APIView):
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
            type=Operation.TYPE_METADATA, user=owner
        )

        try:
            input_files = persist_input_files(operation, files)
        except ValueError as exc:
            purge_operation_files(operation.id)
            operation.delete()
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        try:
            original_metadata = read_original_metadata(
                input_files[0].storage_path
            )
        except Exception:
            original_metadata = {}

        MetadataConfig.objects.create(
            operation=operation, original_metadata=original_metadata
        )

        serializer = MetadataOperationSerializer(operation)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class MetadataOperationDetailView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_METADATA)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = MetadataOperationSerializer(operation)
        return Response(serializer.data)


class MetadataOperationConfigView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_METADATA)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        config = MetadataConfig.objects.filter(operation=operation).first()
        if not config:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        clear_all = str(request.data.get('clear_all', 'false')).lower() in (
            '1', 'true', 'yes', 'on'
        )

        config.clear_all = clear_all
        if not clear_all:
            config.new_title = request.data.get('new_title') or None
            config.new_author = request.data.get('new_author') or None
            config.new_subject = request.data.get('new_subject') or None
            config.new_keywords = request.data.get('new_keywords') or None
        config.save()

        serializer = MetadataOperationSerializer(operation)
        return Response(serializer.data)


class MetadataOperationStartView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_METADATA)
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

        if not MetadataConfig.objects.filter(operation=operation).exists():
            return Response(
                {'error': 'La configuration est requise.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        quota_error = check_operation_quota(request)
        if quota_error:
            return quota_error

        operation.status = Operation.STATUS_PENDING
        operation.error_message = None
        operation.save(update_fields=['status', 'error_message'])

        rewrite_metadata.delay(str(operation.id))
        increment_operation_quota(request)
        return Response({'status': 'processing'})


class MetadataOperationViewFileView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_METADATA)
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
                    'un fichier unique. Utilisez le telechargement groupe '
                    'pour recuperer vos fichiers.'
                )},
                status=status.HTTP_400_BAD_REQUEST,
            )

        response = FileResponse(
            open(result_path, 'rb'), content_type='application/pdf'
        )
        response['Content-Disposition'] = 'inline; filename="cleaned.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response


class MetadataOperationDownloadView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_METADATA)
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
                'cleaned.pdf', pdf_path, 'application/pdf'
            )
        elif os.path.exists(zip_path):
            filename, path, content_type = (
                'cleaned.zip', zip_path, 'application/zip'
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
