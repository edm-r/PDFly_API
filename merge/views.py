import os
from django.http import FileResponse, HttpResponse
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.throttling import AnonRateThrottle

from core.models import Operation, InputFile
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
from .models import MergeConfig
from .serializers import MergeOperationSerializer
from .tasks import merge_pdfs


class UploadThrottle(AnonRateThrottle):
    scope = 'upload'


class MergeOperationCreateView(APIView):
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
            type=Operation.TYPE_MERGE, user=owner
        )

        try:
            persist_input_files(operation, files)
        except ValueError as exc:
            purge_operation_files(operation.id)
            operation.delete()
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        serializer = MergeOperationSerializer(operation)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class MergeOperationAddFilesView(APIView):
    """Ajoute des fichiers a une operation existante non encore lancee."""

    throttle_classes = [UploadThrottle]

    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_MERGE)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if operation.status == Operation.STATUS_PROCESSING:
            return Response(
                {'error': 'Impossible de modifier une operation en cours.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        existing = list(operation.input_files.all())
        existing_size = sum(
            os.path.getsize(f.storage_path)
            for f in existing
            if os.path.exists(f.storage_path)
        )

        files = request.FILES.getlist('files')
        try:
            validate_upload_batch(
                files, len(existing), existing_size,
                max_file_size=get_max_file_size(request),
            )
        except ValueError as exc:
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        next_index = max((f.order_index for f in existing), default=-1) + 1

        try:
            persist_input_files(operation, files, start_index=next_index)
        except ValueError as exc:
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        serializer = MergeOperationSerializer(operation)
        return Response(serializer.data)


class MergeOperationFileDeleteView(APIView):
    """Retire un fichier de l'operation avant lancement. Contrairement a un
    simple retrait local cote frontend, cet endpoint supprime reellement
    la ligne InputFile et son fichier sur disque, pour eviter qu'un
    fichier "retire" par l'utilisateur ne reapparaisse lors d'un ajout
    ulterieur (l'ajout et la reorganisation renvoient toujours l'etat
    complet des fichiers actuellement persistes en base)."""

    def delete(self, request, pk, file_id):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_MERGE)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if operation.status == Operation.STATUS_PROCESSING:
            return Response(
                {'error': 'Impossible de modifier une operation en cours.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            input_file = InputFile.objects.get(id=file_id, operation=operation)
        except InputFile.DoesNotExist:
            return Response(
                {'error': 'Fichier introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if os.path.exists(input_file.storage_path):
            os.remove(input_file.storage_path)

        thumb_path = os.path.join(
            operation.get_work_dir(), 'thumbnails', f'thumb_{input_file.id}.jpg'
        )
        if os.path.exists(thumb_path):
            os.remove(thumb_path)

        input_file.delete()

        serializer = MergeOperationSerializer(operation)
        return Response(serializer.data)


class MergeOperationDetailView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_MERGE)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = MergeOperationSerializer(operation)
        return Response(serializer.data)


class MergeOperationOrderView(APIView):
    def patch(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_MERGE)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if operation.status not in (
            Operation.STATUS_PENDING, Operation.STATUS_FAILED
        ):
            return Response(
                {'error': 'Impossible de modifier une operation en cours.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        order_data = request.data.get('order', [])
        for item in order_data:
            file_id = item.get('id')
            idx = item.get('order_index')
            if file_id is not None and idx is not None:
                InputFile.objects.filter(
                    id=file_id, operation=operation
                ).update(order_index=idx)

        serializer = MergeOperationSerializer(operation)
        return Response(serializer.data)


class MergeOperationConfigView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_MERGE)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if operation.status not in (
            Operation.STATUS_PENDING, Operation.STATUS_FAILED
        ):
            return Response(
                {'error': 'Impossible de modifier une operation en cours.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        normalize_page_size = str(
            request.data.get('normalize_page_size', 'false')
        ).lower() in ('1', 'true', 'yes', 'on')

        target_format = request.data.get(
            'target_format', MergeConfig.FORMAT_A4
        )
        valid_formats = [c[0] for c in MergeConfig.FORMAT_CHOICES]
        if target_format not in valid_formats:
            return Response(
                {'error': 'Format cible invalide.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        config, _ = MergeConfig.objects.get_or_create(operation=operation)
        config.normalize_page_size = normalize_page_size
        config.target_format = target_format
        config.save()

        serializer = MergeOperationSerializer(operation)
        return Response(serializer.data)


class MergeOperationStartView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_MERGE)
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

        if operation.input_files.count() < 2:
            return Response(
                {'error': (
                    'Au moins 2 fichiers sont necessaires pour la fusion.'
                )},
                status=status.HTTP_400_BAD_REQUEST,
            )

        quota_error = check_operation_quota(request)
        if quota_error:
            return quota_error

        operation.status = Operation.STATUS_PENDING
        operation.error_message = None
        operation.save(update_fields=['status', 'error_message'])

        merge_pdfs.delay(str(operation.id))
        increment_operation_quota(request)
        return Response({'status': 'processing'})


class MergeOperationViewFileView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_MERGE)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if operation.status != Operation.STATUS_SUCCESS:
            return Response(
                {'error': 'Le fichier n\'est pas encore disponible.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result_path = os.path.join(operation.get_work_dir(), 'result.pdf')
        if not os.path.exists(result_path):
            return Response(
                {'error': 'Fichier resultat introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        response = FileResponse(
            open(result_path, 'rb'),
            content_type='application/pdf',
        )
        response['Content-Disposition'] = 'inline; filename="merged.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response


class MergeOperationDownloadView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_MERGE)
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
                {'error': 'Le fichier n\'est pas encore disponible.'},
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
        response['Content-Disposition'] = (
            'attachment; filename="merged.pdf"'
        )
        return response


class MergeThumbnailView(APIView):
    def get(self, request, pk, file_id):
        from django.conf import settings

        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_MERGE)
            InputFile.objects.get(id=file_id, operation=operation)
        except (Operation.DoesNotExist, InputFile.DoesNotExist):
            return Response(
                {'error': 'Ressource introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        thumb_path = os.path.join(
            settings.PDFLY_TEMP_ROOT,
            str(pk),
            'thumbnails',
            f'thumb_{file_id}.jpg',
        )

        if not os.path.exists(thumb_path):
            return Response(
                {'error': 'Vignette introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        return FileResponse(open(thumb_path, 'rb'), content_type='image/jpeg')
