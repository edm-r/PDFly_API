from rest_framework.views import APIView
from rest_framework.response import Response

from .quota import get_quota_status


class UsageView(APIView):
    """GET /api/accounts/usage - etat du quota Free/Pro de l'auteur de la
    requete (spec 15.1/15.2), consomme par la page /account du frontend
    pour afficher la progression (ex. "3/10 operations ce mois-ci") et,
    pour un compte Free, un appel a l'action vers le passage au palier
    Pro. Accessible aussi bien anonyme (identite par IP, voir
    accounts.quota._quota_identity) que connecte, comme le reste des
    endpoints de traitement, meme si en pratique le frontend n'appelle
    cet endpoint que depuis une page necessitant deja une session."""

    def get(self, request):
        return Response(get_quota_status(request))
