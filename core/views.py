import os
import logging

from django.core.cache import cache
from django.db import connection
from django.http import FileResponse, JsonResponse
from django.views.decorators.http import require_GET
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from .models import Operation, InputFile


@require_GET
def health(request):
    """Verifie la base et Redis sans exposer de details d'infrastructure."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
        cache.get('pdfly:health')
    except Exception:
        logging.getLogger(__name__).exception('PDFly health check failed')
        return JsonResponse({'status': 'unavailable'}, status=503)
    return JsonResponse({'status': 'ok'})


class BaseOriginalFileView(APIView):
    """
    Sert le fichier PDF original tel qu'uploade, avant tout traitement.
    Utilise cote frontend pour le rendu client (react-pdf) des grilles de
    vignettes des modules decoupage et rotation, qui ont besoin de montrer
    toutes les pages du document source avant de lancer le traitement.
    """
    operation_type = None

    def get(self, request, pk, file_id):
        try:
            operation = Operation.objects.get(id=pk, type=self.operation_type)
            input_file = InputFile.objects.get(id=file_id, operation=operation)
        except (Operation.DoesNotExist, InputFile.DoesNotExist):
            return Response(
                {'error': 'Fichier introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not os.path.exists(input_file.storage_path):
            return Response(
                {'error': 'Fichier introuvable sur le disque.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        response = FileResponse(
            open(input_file.storage_path, 'rb'),
            content_type='application/pdf',
        )
        response['Content-Disposition'] = (
            f'inline; filename="{input_file.original_filename}"'
        )
        return response
