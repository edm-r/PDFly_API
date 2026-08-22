import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

RESEND_ENDPOINT = 'https://api.resend.com/emails'

# Cote Next.js, l'envoi d'email (verification, reinitialisation de mot de
# passe) passe par le SDK officiel `resend` (frontend/src/lib/auth.ts).
# Django n'a pas cet equivalent Python installe ni de raison d'en ajouter
# un pour un unique appel : le SDK ne fait lui-meme qu'un POST sur cet
# endpoint (https://resend.com/docs/api-reference/emails/send-email),
# reproduit ici directement avec `requests`, deja une dependance du
# projet (posthog-python).


def send_email(to, subject, html):
    """
    Envoie un email via l'API Resend. Absence de cle -> aucun envoi, sans
    erreur (meme logique que core/posthog_client.py : une integration
    tierce non configuree ne doit jamais faire echouer le flux
    applicatif qui la declenche). Les erreurs reseau/HTTP sont
    journalisees mais jamais propagees, pour la meme raison.
    """
    api_key = getattr(settings, 'RESEND_API_KEY', None)
    if not api_key:
        logger.warning(
            'RESEND_API_KEY absent : email "%s" a %s non envoye.',
            subject, to,
        )
        return

    try:
        response = requests.post(
            RESEND_ENDPOINT,
            headers={'Authorization': f'Bearer {api_key}'},
            json={
                'from': getattr(
                    settings, 'EMAIL_FROM', 'PDFly <no-reply@pdfly.app>'
                ),
                'to': [to],
                'subject': subject,
                'html': html,
            },
            timeout=10,
        )
        if response.status_code >= 400:
            logger.error(
                'Echec envoi email Resend (%s) : %s',
                response.status_code, response.text[:300],
            )
    except requests.RequestException as exc:
        logger.error('Echec envoi email Resend : %s', exc)
