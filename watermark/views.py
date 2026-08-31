import os
from django.http import FileResponse, HttpResponse
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.throttling import AnonRateThrottle

from core.models import Operation, InputFile
from core.utils import (
    validate_pdf_file,
    ensure_operation_dir,
    purge_operation_files,
    generate_thumbnail,
    get_pdf_page_count,
    check_pdf_encrypted,
    check_download_authorized,
)
from accounts.quota import (
    get_max_file_size,
    check_operation_quota,
    increment_operation_quota,
)
from .models import WatermarkConfig
from .serializers import (
    WatermarkOperationSerializer,
    WatermarkConfigInputSerializer,
)
from .tasks import apply_watermark, apply_watermark_to_single_page


class UploadThrottle(AnonRateThrottle):
    scope = 'upload'


class WatermarkOperationCreateView(APIView):
    throttle_classes = [UploadThrottle]

    def post(self, request):
        from django.conf import settings

        files = request.FILES.getlist('files')
        if not files:
            return Response(
                {'error': 'Aucun fichier fourni.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        max_files = getattr(settings, 'PDFLY_MAX_FILES', 20)
        if len(files) > max_files:
            return Response(
                {'error': (
                    f'Le nombre de fichiers depasse la limite autorisee '
                    f'({max_files} fichiers maximum).'
                )},
                status=status.HTTP_400_BAD_REQUEST,
            )

        max_total = getattr(
            settings, 'PDFLY_MAX_TOTAL_SIZE', 200 * 1024 * 1024
        )
        if sum(f.size for f in files) > max_total:
            return Response(
                {'error': 'La taille totale des fichiers depasse 200 Mo.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        max_file_size = get_max_file_size(request)
        for f in files:
            try:
                validate_pdf_file(f, max_size=max_file_size)
            except ValueError as exc:
                return Response(
                    {'error': str(exc)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        owner = request.user if request.user.is_authenticated else None
        operation = Operation.objects.create(
            type=Operation.TYPE_WATERMARK, user=owner
        )
        work_dir = ensure_operation_dir(operation.id)
        inputs_dir = os.path.join(work_dir, 'inputs')
        thumbs_dir = os.path.join(work_dir, 'thumbnails')

        for idx, file in enumerate(files):
            safe_name = f'input_{idx}_{file.name}'
            file_path = os.path.join(inputs_dir, safe_name)

            with open(file_path, 'wb') as dest:
                for chunk in file.chunks():
                    dest.write(chunk)

            if check_pdf_encrypted(file_path):
                operation.delete()
                purge_operation_files(operation.id)
                return Response(
                    {'error': (
                        f'Le fichier "{file.name}" est protege par un '
                        f'mot de passe. Veuillez fournir un fichier '
                        f'deverrouille.'
                    )},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            page_count = get_pdf_page_count(file_path)
            input_file = InputFile.objects.create(
                operation=operation,
                original_filename=file.name,
                storage_path=file_path,
                order_index=idx,
                page_count=page_count,
            )

            thumb_path = os.path.join(
                thumbs_dir, f'thumb_{input_file.id}.jpg'
            )
            generate_thumbnail(file_path, thumb_path)

        serializer = WatermarkOperationSerializer(operation)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class WatermarkOperationFileDeleteView(APIView):
    """Retire un fichier de l'operation avant lancement. Supprime reellement
    la ligne InputFile et son fichier sur disque : sans cela, le traitement
    porterait quand meme sur ce fichier au demarrage, puisque la tache
    Celery travaille sur tous les InputFile persistes en base et non sur
    une liste transmise par le frontend."""

    def delete(self, request, pk, file_id):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_WATERMARK
            )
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
            operation.get_work_dir(), 'thumbnails',
            f'thumb_{input_file.id}.jpg',
        )
        if os.path.exists(thumb_path):
            os.remove(thumb_path)

        input_file.delete()

        serializer = WatermarkOperationSerializer(operation)
        return Response(serializer.data)


class WatermarkOperationOrderView(APIView):
    """Persiste l'ordre affiche cote frontend : la tache Celery concatene
    les fichiers dans l'ordre `order_index`, pas dans l'ordre d'upload."""

    def patch(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_WATERMARK
            )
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

        serializer = WatermarkOperationSerializer(operation)
        return Response(serializer.data)


class WatermarkOperationDetailView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_WATERMARK
            )
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = WatermarkOperationSerializer(operation)
        return Response(serializer.data)


class WatermarkOperationConfigView(APIView):
    throttle_classes = [UploadThrottle]

    def post(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_WATERMARK
            )
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        image_file = request.FILES.get('watermark_image')

        serializer = WatermarkConfigInputSerializer(data=data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        validated = serializer.validated_data

        if validated['watermark_type'] == 'text' and not validated.get('text_content'):
            return Response(
                {'error': 'Le contenu du texte est requis pour un filigrane texte.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if validated['watermark_type'] == 'image' and not image_file:
            existing = WatermarkConfig.objects.filter(operation=operation).first()
            if not existing or not existing.image_path:
                return Response(
                    {'error': "Une image est requise pour un filigrane image."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        image_path = None
        if image_file:
            work_dir = operation.get_work_dir()
            ext = os.path.splitext(image_file.name)[1].lower()
            if ext not in ('.png', '.jpg', '.jpeg'):
                return Response(
                    {'error': "Seuls les formats PNG et JPEG sont acceptes."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            image_path = os.path.join(work_dir, f'watermark_image{ext}')
            with open(image_path, 'wb') as f:
                for chunk in image_file.chunks():
                    f.write(chunk)

        config, _ = WatermarkConfig.objects.get_or_create(operation=operation)
        config.watermark_type = validated['watermark_type']
        config.text_content = validated.get('text_content')
        config.font_family = validated.get('font_family', 'Helvetica')
        config.font_size = validated.get('font_size', 48)
        config.color = validated.get('color', '#000000')
        config.opacity = validated.get('opacity', 30.0)
        config.rotation = validated.get('rotation', 45.0)
        config.position = validated.get('position', 'center')
        config.image_scale = validated.get('image_scale', 0.3)
        config.target_pages = validated.get('target_pages', [])
        if image_path:
            config.image_path = image_path
        config.save()

        serializer = WatermarkOperationSerializer(operation)
        return Response(serializer.data)


class WatermarkOperationPreviewView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_WATERMARK
            )
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        first_file = operation.input_files.order_by('order_index').first()
        if not first_file:
            return Response(
                {'error': 'Aucun fichier disponible pour la previsualisation.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        image_file = request.FILES.get('watermark_image')

        input_serializer = WatermarkConfigInputSerializer(data=data)
        if not input_serializer.is_valid():
            return Response(
                input_serializer.errors, status=status.HTTP_400_BAD_REQUEST
            )

        validated = input_serializer.validated_data

        class _TmpConfig:
            pass

        cfg = _TmpConfig()
        cfg.watermark_type = validated['watermark_type']
        cfg.text_content = validated.get('text_content', '')
        cfg.font_family = validated.get('font_family', 'Helvetica')
        cfg.font_size = validated.get('font_size', 48)
        cfg.color = validated.get('color', '#000000')
        cfg.opacity = validated.get('opacity', 30.0)
        cfg.rotation = validated.get('rotation', 45.0)
        cfg.position = validated.get('position', 'center')
        cfg.image_scale = validated.get('image_scale', 0.3)
        cfg.image_path = None

        if image_file:
            import tempfile
            suffix = os.path.splitext(image_file.name)[1].lower() or '.png'
            with tempfile.NamedTemporaryFile(
                suffix=suffix, delete=False
            ) as tmp:
                for chunk in image_file.chunks():
                    tmp.write(chunk)
                cfg.image_path = tmp.name
        elif validated['watermark_type'] == 'image':
            existing = WatermarkConfig.objects.filter(
                operation=operation
            ).first()
            if existing and existing.image_path:
                cfg.image_path = existing.image_path

        import tempfile
        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as tmp_out:
            tmp_out_path = tmp_out.name

        try:
            preview_page = request.data.get('preview_page', 1)
            try:
                preview_page = max(1, int(preview_page))
            except (TypeError, ValueError):
                preview_page = 1

            total_pages = apply_watermark_to_single_page(
                first_file.storage_path,
                tmp_out_path,
                cfg,
                preview_page,
                validated.get('target_pages') or None,
            )

            try:
                from pdf2image import convert_from_path
                pages = convert_from_path(
                    tmp_out_path, first_page=1, last_page=1, size=(800, None)
                )
            except Exception:
                return Response(
                    {'error': (
                        'poppler est requis pour la previsualisation. '
                        'Installez-le avec : brew install poppler'
                    )},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )
            if not pages:
                return Response(
                    {'error': 'Impossible de generer la previsualisation.'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

            import io
            buf = io.BytesIO()
            pages[0].save(buf, format='JPEG', quality=90)
            buf.seek(0)

            response = HttpResponse(buf.read(), content_type='image/jpeg')
            response['X-Total-Pages'] = str(total_pages)
            response['X-Preview-Page'] = str(min(preview_page, total_pages))
            response['Access-Control-Expose-Headers'] = (
                'X-Total-Pages, X-Preview-Page'
            )
            return response

        finally:
            if os.path.exists(tmp_out_path):
                os.remove(tmp_out_path)
            if image_file and cfg.image_path and os.path.exists(cfg.image_path):
                os.remove(cfg.image_path)


class WatermarkOperationStartView(APIView):
    def post(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_WATERMARK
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

        if not WatermarkConfig.objects.filter(operation=operation).exists():
            return Response(
                {'error': 'La configuration du filigrane est requise avant de lancer le traitement.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        quota_error = check_operation_quota(request)
        if quota_error:
            return quota_error

        operation.status = Operation.STATUS_PENDING
        operation.error_message = None
        operation.save(update_fields=['status', 'error_message'])

        apply_watermark.delay(str(operation.id))
        increment_operation_quota(request)
        return Response({'status': 'processing'})


class WatermarkOperationViewFileView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_WATERMARK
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
                {'error': 'Fichier resultat introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        response = FileResponse(
            open(result_path, 'rb'),
            content_type='application/pdf',
        )
        response['Content-Disposition'] = 'inline; filename="watermarked.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response


class WatermarkOperationDownloadView(APIView):
    def get(self, request, pk):
        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_WATERMARK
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
            'attachment; filename="watermarked.pdf"'
        )
        return response


class WatermarkThumbnailView(APIView):
    def get(self, request, pk, file_id):
        from django.conf import settings

        try:
            operation = Operation.objects.get(
                id=pk, type=Operation.TYPE_WATERMARK
            )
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
