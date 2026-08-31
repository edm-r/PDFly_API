import os
from django.http import FileResponse, HttpResponse
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.throttling import AnonRateThrottle

from core.models import Operation, OutputFile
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
from .models import SplitConfig
from .serializers import SplitOperationSerializer
from .tasks import split_pdf


class UploadThrottle(AnonRateThrottle):
    scope = 'upload'


class SplitOperationCreateView(APIView):
    throttle_classes = [UploadThrottle]

    def post(self, request):
        files = request.FILES.getlist('files')

        if len(files) > 1:
            return Response(
                {'error': (
                    'Le decoupage ne traite qu\'un seul fichier a la fois.'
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
            type=Operation.TYPE_SPLIT, user=owner
        )

        try:
            persist_input_files(operation, files)
        except ValueError as exc:
            purge_operation_files(operation.id)
            operation.delete()
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        serializer = SplitOperationSerializer(operation)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class SplitOperationDetailView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_SPLIT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = SplitOperationSerializer(operation)
        return Response(serializer.data)


class SplitOperationConfigView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_SPLIT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        split_mode = request.data.get('split_mode', SplitConfig.MODE_RANGES)
        valid_modes = [c[0] for c in SplitConfig.MODE_CHOICES]
        if split_mode not in valid_modes:
            return Response(
                {'error': 'Mode de decoupage invalide.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        config, _ = SplitConfig.objects.get_or_create(operation=operation)
        config.split_mode = split_mode
        config.page_ranges = request.data.get('page_ranges', [])
        config.pages_per_split = request.data.get('pages_per_split')
        config.selected_pages = request.data.get('selected_pages', [])
        config.save()

        serializer = SplitOperationSerializer(operation)
        return Response(serializer.data)


class SplitOperationStartView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_SPLIT)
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

        if not SplitConfig.objects.filter(operation=operation).exists():
            return Response(
                {'error': 'La configuration du decoupage est requise.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        quota_error = check_operation_quota(request)
        if quota_error:
            return quota_error

        operation.status = Operation.STATUS_PENDING
        operation.error_message = None
        operation.save(update_fields=['status', 'error_message'])

        split_pdf.delay(str(operation.id))
        increment_operation_quota(request)
        return Response({'status': 'processing'})


class SplitOutputViewFileView(APIView):
    def get(self, request, pk, output_id):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_SPLIT)
            output = OutputFile.objects.get(id=output_id, operation=operation)
        except (Operation.DoesNotExist, OutputFile.DoesNotExist):
            return Response(
                {'error': 'Fichier introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not os.path.exists(output.storage_path):
            return Response(
                {'error': 'Fichier introuvable sur le disque.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        response = FileResponse(
            open(output.storage_path, 'rb'), content_type='application/pdf'
        )
        response['Content-Disposition'] = (
            f'inline; filename="{output.filename}"'
        )
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response


class SplitOutputDownloadView(APIView):
    """
    Telecharge un fichier de sortie individuel. Ne declenche pas la purge :
    seul le telechargement groupe (endpoint /download) purge l'operation,
    afin de permettre a l'utilisateur de recuperer les fichiers un par un
    sans perdre les autres en cours de route.
    """
    def get(self, request, pk, output_id):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_SPLIT)
            output = OutputFile.objects.get(id=output_id, operation=operation)
        except (Operation.DoesNotExist, OutputFile.DoesNotExist):
            return Response(
                {'error': 'Fichier introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        auth_error = check_download_authorized(request, operation)
        if auth_error:
            return auth_error

        if not os.path.exists(output.storage_path):
            return Response(
                {'error': 'Fichier introuvable sur le disque.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        with open(output.storage_path, 'rb') as f:
            content = f.read()

        response = HttpResponse(content, content_type='application/pdf')
        response['Content-Disposition'] = (
            f'attachment; filename="{output.filename}"'
        )
        return response


class SplitOperationDownloadView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_SPLIT)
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

        zip_path = os.path.join(operation.get_work_dir(), 'result.zip')
        if not os.path.exists(zip_path):
            return Response(
                {'error': 'Archive resultat introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        with open(zip_path, 'rb') as f:
            content = f.read()

        operation.downloaded_at = timezone.now()
        operation.save(update_fields=['downloaded_at'])
        purge_operation_files(operation.id)

        response = HttpResponse(content, content_type='application/zip')
        response['Content-Disposition'] = 'attachment; filename="split.zip"'
        return response


class SplitOriginalFileView(BaseOriginalFileView):
    operation_type = Operation.TYPE_SPLIT
