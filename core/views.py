import os
from django.conf import settings
from django.http import FileResponse
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from .models import Operation, InputFile
from .tasks import send_operation_ready_email

# Route frontend correspondante a chaque type d'operation, pour
# construire le lien inclus dans l'email de OperationClaimView
# ci-dessous.
MODULE_FRONTEND_ROUTES = {
    Operation.TYPE_MERGE: '/merge',
    Operation.TYPE_WATERMARK: '/watermark',
    Operation.TYPE_COMPRESS: '/compress',
    Operation.TYPE_SPLIT: '/split',
    Operation.TYPE_ROTATE: '/rotate',
    Operation.TYPE_PROTECT: '/protect',
    Operation.TYPE_EXTRACT: '/extract',
    Operation.TYPE_METADATA: '/metadata',
}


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


class OperationClaimView(APIView):
    """
    Rattache une operation terminee au compte de l'utilisateur qui vient
    de se connecter, et lui envoie le lien de telechargement par email.

    Appelee explicitement par le frontend juste apres une connexion
    reussie depuis la pop-up ouverte au clic sur "Telecharger" par un
    utilisateur anonyme (jamais automatiquement, jamais en polling) :
    le traitement PDF lui-meme reste accessible sans compte, seul le
    telechargement du resultat requiert desormais une session valide.
    """

    def post(self, request, pk):
        if not request.user or not request.user.is_authenticated:
            return Response(
                {'error': 'Authentification requise.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            operation = Operation.objects.get(id=pk)
        except Operation.DoesNotExist:
            return Response(
                {'error': 'Operation introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if operation.user_id and operation.user_id != request.user.pk:
            return Response(
                {'error': 'Cette operation appartient a un autre compte.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        if operation.status != Operation.STATUS_SUCCESS:
            return Response(
                {'error': "Le fichier n'est pas encore disponible."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if operation.is_expired():
            return Response(
                {'error': 'Cette operation a expire.'},
                status=status.HTTP_410_GONE,
            )

        if operation.user_id != request.user.pk:
            operation.user = request.user
            operation.save(update_fields=['user'])

        route = MODULE_FRONTEND_ROUTES.get(operation.type, '/')
        link = f'{settings.FRONTEND_URL}{route}?operation={operation.id}'
        send_operation_ready_email.delay(request.user.email, str(operation.id), link)

        return Response({'ok': True})
