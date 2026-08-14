from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core'

    def ready(self):
        # Enregistre les hooks Celery centralises pour les evenements
        # PostHog operation_started/operation_completed (core/signals.py,
        # spec 2.13/phase 11bis). Doit se faire ici plutot qu'a
        # l'import du module pour suivre le cycle de demarrage standard
        # de Django, et pour que le worker Celery (qui charge les apps
        # Django via bootstrap_django-like init) les enregistre aussi,
        # pas seulement le processus API.
        from . import signals

        signals.register()
