import requests
from django.conf import settings

# Cote lecture de l'integration PostHog (distinct de core/posthog_client.py,
# cote ecriture) : interroge l'API de requete HogQL de PostHog pour les
# endpoints /api/admin/analytics/* (spec 7.10), avec la cle personnelle
# (POSTHOG_PERSONAL_API_KEY, portee lecture "Insight"). @current dans
# l'URL resout automatiquement au projet associe a la cle utilisee,
# jamais besoin de stocker un identifiant de projet en dur.
_TIMEOUT_SECONDS = 10


def is_configured():
    return bool(getattr(settings, 'POSTHOG_PERSONAL_API_KEY', None))


def query_hogql(hogql_query):
    """
    Execute une requete HogQL et retourne (columns, results), ou
    (None, None) si aucune cle personnelle n'est configuree - jamais
    d'exception pour une simple absence de configuration analytics
    (meme principe que core/posthog_client.py, dont l'absence de
    court-circuit correct a deja fait planter un traitement PDF reel
    en Phase 11bis).
    """
    if not is_configured():
        return None, None

    host = getattr(settings, 'POSTHOG_HOST', 'https://eu.i.posthog.com')
    response = requests.post(
        f'{host}/api/projects/@current/query/',
        headers={
            'Authorization': f'Bearer {settings.POSTHOG_PERSONAL_API_KEY}',
            'Content-Type': 'application/json',
        },
        json={'query': {'kind': 'HogQLQuery', 'query': hogql_query}},
        timeout=_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    body = response.json()
    return body.get('columns'), body.get('results')


def rows_as_dicts(columns, results):
    if not columns or results is None:
        return []
    return [dict(zip(columns, row)) for row in results]
