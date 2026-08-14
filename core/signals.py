import time

from celery.signals import task_failure, task_postrun, task_prerun

from .posthog_client import capture

# Hooks Celery centralises pour operation_started/operation_completed
# (spec 2.13, phase 11bis : "instrumentation... via des hooks
# centralises plutot que disperses module par module"). Les signaux
# Celery se declenchent pour les 8 modules de traitement PDF sans
# qu'aucun de leurs fichiers tasks.py n'ait besoin d'importer PostHog ni
# d'etre modifie individuellement.
#
# Exclut explicitement core.tasks.purge_expired_operations : ce n'est
# pas une operation PDF declenchee par un utilisateur, elle ne doit pas
# polluer les evenements produit.
_EXCLUDED_TASKS = {'core.tasks.purge_expired_operations'}

# Horodatage de debut par id de tache, pour calculer la duree reelle de
# traitement (propriete de operation_completed, spec 2.13). Un dict en
# memoire suffit : Celery Beat/worker ne redemarre pas entre le prerun
# et le postrun d'une meme tache.
_task_start_times = {}


def _module_from_task_name(task_name):
    # 'merge.tasks.merge_pdfs' -> 'merge'
    return task_name.split('.')[0] if task_name else 'unknown'


def _operation_id_from_args(args):
    # operation_id est systematiquement le premier argument positionnel
    # des taches des 8 modules (verifie : merge_pdfs(self, operation_id),
    # apply_watermark(self, operation_id), encrypt_pdf(self, operation_id,
    # password, ...), etc.)
    return args[0] if args else None


def _distinct_id_for_operation(operation_id):
    """
    Identifiant PostHog associe a l'operation : celui du compte
    utilisateur si l'operation est authentifiee, sinon un identifiant
    anonyme stable derive de l'operation elle-meme (aucune session
    anonyme PostHog n'est disponible cote serveur, contrairement au
    client posthog-js qui en genere une par appareil).
    """
    from django.core.exceptions import ValidationError

    from .models import Operation

    try:
        operation = Operation.objects.select_related('user').get(
            id=operation_id
        )
    except (Operation.DoesNotExist, ValueError, TypeError, ValidationError):
        # ValidationError : leve par UUIDField lui-meme pour un
        # operation_id malforme (pas seulement par le ORM lookup) -
        # decouvert en test reel, un identifiant invalide levait cette
        # exception non capturee plutot que de degrader proprement.
        return f'anonymous-operation-{operation_id}', None

    if operation.user_id:
        return operation.user_id, operation
    return f'anonymous-operation-{operation_id}', operation


def _on_task_prerun(sender=None, task_id=None, task=None, args=None, **kwargs):
    task_name = getattr(task, 'name', None) or ''
    if task_name in _EXCLUDED_TASKS or not task_name:
        return
    _task_start_times[task_id] = time.monotonic()

    operation_id = _operation_id_from_args(args)
    if operation_id is None:
        return
    distinct_id, operation = _distinct_id_for_operation(operation_id)
    module = _module_from_task_name(task_name)
    capture(
        distinct_id,
        'operation_started',
        {
            'module': module,
            'operation_id': str(operation_id),
            'file_count': (
                operation.input_files.count() if operation else None
            ),
        },
    )


def _on_task_postrun(
    sender=None, task_id=None, task=None, args=None, state=None, **kwargs
):
    task_name = getattr(task, 'name', None) or ''
    if task_name in _EXCLUDED_TASKS or not task_name:
        return

    started_at = _task_start_times.pop(task_id, None)
    # `is not None`, jamais une simple verite : time.monotonic() peut en
    # theorie renvoyer une valeur qui s'evalue a False (0.0), qu'un test
    # de veracite confondrait avec "aucun horodatage enregistre".
    duration = (
        time.monotonic() - started_at if started_at is not None else None
    )

    operation_id = _operation_id_from_args(args)
    if operation_id is None:
        return
    distinct_id, _ = _distinct_id_for_operation(operation_id)
    module = _module_from_task_name(task_name)
    # SUCCESS -> succes ; toute autre valeur (FAILURE, RETRY...) ->
    # echec du point de vue produit. task_failure (ci-dessous) complete
    # avec le detail de l'erreur mais ne duplique pas cet evenement :
    # postrun se declenche dans tous les cas, y compris en echec.
    status = 'success' if state == 'SUCCESS' else 'failed'
    capture(
        distinct_id,
        'operation_completed',
        {
            'module': module,
            'operation_id': str(operation_id),
            'status': status,
            'duration_seconds': duration,
        },
    )


def _on_task_failure(
    sender=None, task_id=None, args=None, exception=None, **kwargs
):
    task_name = getattr(sender, 'name', None) or ''
    if task_name in _EXCLUDED_TASKS or not task_name:
        return
    operation_id = _operation_id_from_args(args)
    if operation_id is None:
        return
    distinct_id, _ = _distinct_id_for_operation(operation_id)
    capture(
        distinct_id,
        'operation_failed_detail',
        {
            'module': _module_from_task_name(task_name),
            'operation_id': str(operation_id),
            'error': str(exception) if exception else None,
        },
    )


def register():
    task_prerun.connect(_on_task_prerun, weak=False)
    task_postrun.connect(_on_task_postrun, weak=False)
    task_failure.connect(_on_task_failure, weak=False)
