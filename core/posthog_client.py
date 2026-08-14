import posthog
from django.conf import settings

# Client PostHog cote serveur (spec section 4.1) : utilise pour les
# evenements dont l'emission doit etre garantie meme sans JavaScript
# cote client, ou dont une propriete cle (duree reelle de traitement)
# n'est connue que cote serveur une fois la tache Celery terminee (spec
# 2.13, evenement operation_completed). Distinct du client posthog-js
# cote navigateur (frontend/src/lib/posthog.ts).
_api_key = getattr(settings, 'POSTHOG_PROJECT_API_KEY', None)
if _api_key:
    # L'attribut de module reellement lu par posthog._proxy() est
    # `api_key`, pas `project_api_key` (qui existe aussi dans ce SDK
    # mais sert a un usage distinct) - confirme en lisant
    # posthog/__init__.py apres qu'une premiere tentative avec
    # project_api_key ait fait planter un traitement PDF reel en test
    # (voir capture() ci-dessous pour l'autre partie du correctif).
    posthog.api_key = _api_key
    posthog.host = getattr(
        settings, 'POSTHOG_HOST', 'https://eu.i.posthog.com'
    )


def capture(distinct_id, event, properties=None):
    """
    Fine mince autour de posthog.capture, pour centraliser
    l'emission cote serveur en un seul point importable
    (core.posthog_client.capture) plutot que d'importer le SDK
    directement dans chaque module.

    Court-circuite explicitement si aucune cle n'est configuree,
    plutot que de compter sur `posthog.disabled` : ce SDK instancie
    un Client reel a la premiere utilisation quel que soit `disabled`,
    et son constructeur exige un api_key de type str, meme desactive.
    Sans ce court-circuit, un environnement sans cle PostHog reelle
    (developpement) ferait planter chaque tache Celery a la premiere
    tentative de capture - constate en test reel (voir le journal
    /docs/test-reports).
    """
    if not _api_key:
        return
    posthog.capture(
        distinct_id=distinct_id, event=event, properties=properties or {}
    )
