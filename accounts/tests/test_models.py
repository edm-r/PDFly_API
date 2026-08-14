import uuid

import pytest
from django.utils import timezone

from accounts.models import BetterAuthUser

pytestmark = pytest.mark.django_db


def _make_user(banned=False):
    now = timezone.now()
    return BetterAuthUser.objects.create(
        id=str(uuid.uuid4()),
        name='Test User',
        email=f'{uuid.uuid4()}@example.com',
        email_verified=True,
        created_at=now,
        updated_at=now,
        role='user',
        banned=banned,
    )


class TestBetterAuthUserDuckTyping:
    # Django/DRF (IsAuthenticated, etc.) s'attendent a ces attributs sur
    # tout objet place sur request.user, meme hors de AbstractBaseUser
    # (accounts/models.py explique pourquoi ce modele ne l'herite pas).
    def test_is_authenticated_always_true(self):
        assert _make_user().is_authenticated is True

    def test_is_anonymous_always_false(self):
        assert _make_user().is_anonymous is False

    def test_is_active_reflects_banned_status(self):
        assert _make_user(banned=False).is_active is True
        assert _make_user(banned=True).is_active is False

    def test_str_returns_email(self):
        user = _make_user()
        assert str(user) == user.email
