import uuid

import pytest
from django.db import connection
from django.utils import timezone

from accounts.models import BetterAuthUser
from core.models import Operation

pytestmark = pytest.mark.django_db


def _make_user():
    now = timezone.now()
    return BetterAuthUser.objects.create(
        id=str(uuid.uuid4()),
        name='Test User',
        email=f'{uuid.uuid4()}@example.com',
        email_verified=True,
        created_at=now,
        updated_at=now,
        role='user',
    )


# spec section 10.1 : "verification qu'une operation creee par un
# utilisateur connecte porte bien la cle etrangere renseignee, qu'une
# operation anonyme la porte nulle."
class TestOperationUserAssociation:
    def test_anonymous_operation_has_null_user(self):
        operation = Operation.objects.create(type=Operation.TYPE_MERGE)
        assert operation.user is None
        assert operation.user_id is None

    def test_authenticated_operation_carries_user_fk(self):
        user = _make_user()
        operation = Operation.objects.create(
            type=Operation.TYPE_MERGE, user=user
        )

        operation.refresh_from_db()
        assert operation.user_id == user.id
        assert operation.user.email == user.email

    def test_user_operations_reverse_relation(self):
        user = _make_user()
        other_user = _make_user()
        own_op = Operation.objects.create(type=Operation.TYPE_MERGE, user=user)
        Operation.objects.create(type=Operation.TYPE_MERGE, user=other_user)
        Operation.objects.create(type=Operation.TYPE_MERGE)  # anonyme

        # related_name='operations' (core/models.py) : ne doit jamais
        # retourner les operations d'un autre compte ni les operations
        # anonymes (spec 10.1).
        ids = set(user.operations.values_list('id', flat=True))
        assert ids == {own_op.id}

    def test_raw_deletion_of_user_leaves_orphaned_reference(self):
        # db_constraint=False (core/models.py) : la suppression d'un
        # compte se fait via Better Auth, jamais via l'ORM Django, donc
        # ce test verifie explicitement l'absence de contrainte de cle
        # etrangere reelle plutot que de la supposer. Suppression SQL
        # brute (pas queryset.delete(), qui declencherait quand meme la
        # collecte on_delete=SET_NULL de Django cote Python malgre
        # db_constraint=False) pour reproduire fidelement ce que fait
        # Better Auth : un client Postgres entierement distinct de
        # Django, qui ne connait rien du modele Operation.
        user = _make_user()
        operation = Operation.objects.create(
            type=Operation.TYPE_MERGE, user=user
        )

        with connection.cursor() as cursor:
            cursor.execute('DELETE FROM "user" WHERE id = %s', [user.id])

        # Ne doit lever aucune IntegrityError : sans contrainte reelle,
        # la ligne Operation reste intacte (avec une reference orpheline
        # a un user_id qui n'existe plus, limite connue et documentee).
        operation.refresh_from_db()
        assert operation.user_id == user.id
