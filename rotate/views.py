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
from core.views import BaseOriginalFileView
from accounts.quota import (
    get_max_file_size,
    check_operation_quota,
    increment_operation_quota,
)
from .models import RotateConfig
from .serializers import RotateOperationSerializer
from .tasks import rotate_pdfs


class UploadThrottle(AnonRateThrottle):
    scope = 'upload'


class RotateOperationCreateView(APIView):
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
            type=Operation.TYPE_ROTATE, user=owner
        )

        try:
            persist_input_files(operation, files)
        except ValueError as exc:
            purge_operation_files(operation.id)
            operation.delete()
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        serializer = RotateOperationSerializer(operation)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class RotateOperationDetailView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_ROTATE)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = RotateOperationSerializer(operation)
        return Response(serializer.data)


class RotateOperationConfigView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_ROTATE)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        mode = request.data.get('rotation_mode', RotateConfig.MODE_WHOLE)
        valid_modes = [c[0] for c in RotateConfig.MODE_CHOICES]
        if mode not in valid_modes:
            return Response(
                {'error': 'Mode de rotation invalide.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        config, _ = RotateConfig.objects.get_or_create(operation=operation)
        config.rotation_mode = mode
        config.global_rotation = request.data.get('global_rotation')
        config.page_rotations = request.data.get('page_rotations', {})
        config.save()

        serializer = RotateOperationSerializer(operation)
        return Response(serializer.data)


class RotateOperationStartView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_ROTATE)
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

        if not RotateConfig.objects.filter(operation=operation).exists():
            return Response(
                {'error': 'La configuration de rotation est requise.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        quota_error = check_operation_quota(request)
        if quota_error:
            return quota_error

        operation.status = Operation.STATUS_PENDING
        operation.error_message = None
        operation.save(update_fields=['status', 'error_message'])

        rotate_pdfs.delay(str(operation.id))
        increment_operation_quota(request)
        return Response({'status': 'processing'})


class RotateOperationViewFileView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_ROTATE)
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
                {'error': 'Fichier resultat introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        response = FileResponse(
            open(result_path, 'rb'), content_type='application/pdf'
        )
        response['Content-Disposition'] = 'inline; filename="rotated.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response


class RotateOperationDownloadView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_ROTATE)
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

        result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
        if not os.path.exists(result_path):
            return Response(
                {'error': 'Fichier resultat introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        with open(result_path, 'rb') as f:
            content = f.read()

        operation.downloaded_at = timezone.now()
        operation.save(update_fields=['downloaded_at'])
        purge_operation_files(operation.id)

        response = HttpResponse(content, content_type='application/pdf')
        response['Content-Disposition'] = 'attachment; filename="rotated.pdf"'
        return response


class RotateOriginalFileView(BaseOriginalFileView):
    operation_type = Operation.TYPE_ROTATE
