from celery import shared_task
from django.utils import timezone


@shared_task(name='core.tasks.purge_expired_operations')
def purge_expired_operations():
    from .models import Operation
    from .utils import purge_operation_files

    expired = Operation.objects.filter(
        expires_at__lt=timezone.now(),
        downloaded_at__isnull=True,
    ).exclude(status=Operation.STATUS_FAILED)

    purged = 0
    for op in expired:
        purge_operation_files(op.id)
        op.status = Operation.STATUS_FAILED
        op.error_message = (
            'Operation expiree - fichiers supprimes automatiquement.'
        )
        op.save(update_fields=['status', 'error_message'])
        purged += 1

    return f'{purged} operation(s) expiree(s) purgee(s).'
