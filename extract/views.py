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
from accounts.quota import (
    get_max_file_size,
    check_operation_quota,
    increment_operation_quota,
)
from .models import ExtractConfig
from .serializers import ExtractOperationSerializer
from .tasks import extract_text, extract_images, extract_searchable_pdf


class UploadThrottle(AnonRateThrottle):
    scope = 'upload'


IMAGE_CONTENT_TYPES = {
    'png': 'image/png',
    'jpg': 'image/jpeg',
}


class ExtractOperationCreateView(APIView):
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
            type=Operation.TYPE_EXTRACT, user=owner
        )

        try:
            persist_input_files(operation, files)
        except ValueError as exc:
            purge_operation_files(operation.id)
            operation.delete()
            return Response(
                {'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        ExtractConfig.objects.create(operation=operation)

        serializer = ExtractOperationSerializer(operation)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ExtractOperationDetailView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_EXTRACT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = ExtractOperationSerializer(operation)
        return Response(serializer.data)


class ExtractOperationConfigView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_EXTRACT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        config = ExtractConfig.objects.filter(operation=operation).first()
        if not config:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        extract_mode = request.data.get(
            'extract_mode', ExtractConfig.MODE_TEXT_CLASSIC
        )
        valid_modes = [c[0] for c in ExtractConfig.MODE_CHOICES]
        if extract_mode not in valid_modes:
            return Response(
                {'error': "Mode d'extraction invalide."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        output_format = request.data.get(
            'output_format', ExtractConfig.FORMAT_TXT
        )
        valid_formats = [c[0] for c in ExtractConfig.FORMAT_CHOICES]
        if output_format not in valid_formats:
            return Response(
                {'error': 'Format de sortie invalide.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ocr_language = request.data.get(
            'ocr_language', ExtractConfig.LANG_FRENCH
        )
        valid_languages = [c[0] for c in ExtractConfig.LANGUAGE_CHOICES]
        if ocr_language not in valid_languages:
            return Response(
                {'error': "Langue d'OCR invalide."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        config.extract_mode = extract_mode
        config.output_format = output_format
        config.ocr_language = ocr_language
        config.page_range = request.data.get('page_range', [])
        config.save()

        serializer = ExtractOperationSerializer(operation)
        return Response(serializer.data)


class ExtractOperationStartView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_EXTRACT)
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

        config = ExtractConfig.objects.filter(operation=operation).first()
        if not config:
            return Response(
                {'error': "La configuration de l'extraction est requise."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        quota_error = check_operation_quota(request)
        if quota_error:
            return quota_error

        operation.status = Operation.STATUS_PENDING
        operation.error_message = None
        operation.save(update_fields=['status', 'error_message'])

        if config.extract_mode == ExtractConfig.MODE_IMAGES:
            extract_images.delay(str(operation.id))
        elif config.extract_mode == ExtractConfig.MODE_SEARCHABLE_PDF:
            extract_searchable_pdf.delay(str(operation.id))
        else:
            extract_text.delay(str(operation.id))

        increment_operation_quota(request)
        return Response({'status': 'processing'})


class ExtractOperationViewFileView(APIView):
    """Pour les modes texte : retourne le contenu extrait en texte brut pour
    affichage direct dans l'interface, sans passer par une visionneuse PDF.
    Pour le mode PDF recherchable : retourne le PDF resultant pour affichage
    dans la visionneuse integree, comme les autres modules produisant un
    resultat PDF."""

    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_EXTRACT)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        config = ExtractConfig.objects.filter(operation=operation).first()
        if config and config.extract_mode == ExtractConfig.MODE_IMAGES:
            return Response(
                {'error': (
                    "La previsualisation n'est disponible que pour les "
                    "modes texte et PDF recherchable."
                )},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if operation.status != Operation.STATUS_SUCCESS:
            return Response(
                {'error': "Le resultat n'est pas encore disponible."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if config and config.extract_mode == ExtractConfig.MODE_SEARCHABLE_PDF:
            pdf_path = os.path.join(operation.get_work_dir(), 'result.pdf')
            if not os.path.exists(pdf_path):
                return Response(
                    {'error': 'Fichier resultat introuvable.'},
                    status=status.HTTP_404_NOT_FOUND,
                )
            response = FileResponse(
                open(pdf_path, 'rb'), content_type='application/pdf'
            )
            response['Content-Disposition'] = (
                'inline; filename="searchable.pdf"'
            )
            response['Access-Control-Expose-Headers'] = 'Content-Disposition'
            return response

        txt_path = os.path.join(operation.get_work_dir(), 'result.txt')
        if not os.path.exists(txt_path):
            return Response(
                {'error': (
                    "L'apercu textuel n'est disponible que pour le format "
                    "texte brut."
                )},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with open(txt_path, 'r', encoding='utf-8') as f:
            content = f.read()

        return HttpResponse(content, content_type='text/plain; charset=utf-8')


class ExtractOutputViewFileView(APIView):
    def get(self, request, pk, output_id):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_EXTRACT)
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

        ext = output.filename.rsplit('.', 1)[-1].lower()
        content_type = IMAGE_CONTENT_TYPES.get(ext, 'application/octet-stream')

        response = FileResponse(
            open(output.storage_path, 'rb'), content_type=content_type
        )
        response['Content-Disposition'] = (
            f'inline; filename="{output.filename}"'
        )
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response


class ExtractOutputDownloadView(APIView):
    """Telecharge une image individuelle sans declencher la purge, seul le
    telechargement groupe (endpoint /download) purge l'operation."""

    def get(self, request, pk, output_id):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_EXTRACT)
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

        ext = output.filename.rsplit('.', 1)[-1].lower()
        content_type = IMAGE_CONTENT_TYPES.get(ext, 'application/octet-stream')

        with open(output.storage_path, 'rb') as f:
            content = f.read()

        response = HttpResponse(content, content_type=content_type)
        response['Content-Disposition'] = (
            f'attachment; filename="{output.filename}"'
        )
        return response


class ExtractOperationDownloadView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(id=pk, type=Operation.TYPE_EXTRACT)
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
                {'error': "Le resultat n'est pas encore disponible."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        work_dir = operation.get_work_dir()
        candidates = [
            ('result.txt', 'extracted.txt', 'text/plain'),
            (
                'result.docx', 'extracted.docx',
                'application/vnd.openxmlformats-officedocument'
                '.wordprocessingml.document',
            ),
            ('result.pdf', 'searchable.pdf', 'application/pdf'),
            ('result.zip', 'images.zip', 'application/zip'),
        ]

        for local_name, download_name, content_type in candidates:
            path = os.path.join(work_dir, local_name)
            if os.path.exists(path):
                with open(path, 'rb') as f:
                    content = f.read()

                operation.downloaded_at = timezone.now()
                operation.save(update_fields=['downloaded_at'])
                purge_operation_files(operation.id)

                response = HttpResponse(content, content_type=content_type)
                response['Content-Disposition'] = (
                    f'attachment; filename="{download_name}"'
                )
                return response

        return Response(
            {'error': 'Fichier resultat introuvable.'},
            status=status.HTTP_404_NOT_FOUND,
        )
