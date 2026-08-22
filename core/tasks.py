from celery import shared_task
from django.utils import timezone


@shared_task(name='core.tasks.send_operation_ready_email')
def send_operation_ready_email(to_email, operation_id, link):
    """
    Envoie par email le lien de telechargement d'une operation reclamee
    via OperationClaimView (utilisateur connecte apres avoir traite un
    fichier anonymement). Dispatchee en tache Celery plutot qu'appelee en
    synchrone dans la vue : un appel HTTP sortant vers Resend ne doit
    jamais faire attendre la reponse de connexion de l'utilisateur.
    """
    from .email_client import send_email

    send_email(
        to=to_email,
        subject='Votre fichier PDFly est pret',
        html=(
            '<p>Bonjour,</p>'
            '<p>Le fichier que vous avez traite sur PDFly est pret.</p>'
            f'<p><a href="{link}">Cliquez ici pour le telecharger</a>.</p>'
            "<p>Ce lien reste valable jusqu'a l'expiration de "
            "l'operation.</p>"
        ),
    )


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
