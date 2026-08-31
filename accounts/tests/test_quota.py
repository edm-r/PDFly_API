import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import Client, RequestFactory

from accounts.models import Subscription
from accounts.quota import (
    get_plan,
    get_max_file_size,
    check_operation_quota,
    increment_operation_quota,
    get_quota_status,
    _quota_identity,
    _quota_cache_key,
)
from conftest import make_authenticated_client

pytestmark = pytest.mark.django_db


def anon_request(ip='10.0.0.1'):
    request = RequestFactory().get('/', REMOTE_ADDR=ip)
    request.user = AnonymousUser()
    return request


def auth_request(user, ip='10.0.0.1'):
    request = RequestFactory().get('/', REMOTE_ADDR=ip)
    request.user = user
    return request


# --- get_plan ---

def test_get_plan_anonymous_is_free():
    assert get_plan(AnonymousUser()) == Subscription.PLAN_FREE


def test_get_plan_authenticated_without_subscription_is_free(better_auth_secret):
    _, user = make_authenticated_client()
    assert get_plan(user) == Subscription.PLAN_FREE


def test_get_plan_authenticated_with_active_pro_subscription(better_auth_secret):
    _, user = make_authenticated_client()
    Subscription.objects.create(
        user=user, plan=Subscription.PLAN_PRO, status=Subscription.STATUS_ACTIVE
    )
    assert get_plan(user) == Subscription.PLAN_PRO


def test_get_plan_ignores_canceled_subscription(better_auth_secret):
    _, user = make_authenticated_client()
    Subscription.objects.create(
        user=user, plan=Subscription.PLAN_PRO,
        status=Subscription.STATUS_CANCELED,
    )
    assert get_plan(user) == Subscription.PLAN_FREE


# --- get_max_file_size ---

def test_get_max_file_size_anonymous_uses_free_setting(settings):
    settings.PDFLY_FREE_MAX_FILE_SIZE = 12345
    assert get_max_file_size(anon_request()) == 12345


def test_get_max_file_size_pro_account_uses_pro_setting(
    settings, better_auth_secret
):
    settings.PDFLY_PRO_MAX_FILE_SIZE = 98765
    _, user = make_authenticated_client()
    Subscription.objects.create(user=user, plan=Subscription.PLAN_PRO)

    assert get_max_file_size(auth_request(user)) == 98765


# --- quota identity / cache key ---

def test_quota_identity_anonymous_uses_ip():
    assert _quota_identity(anon_request('1.2.3.4')) == 'ip:1.2.3.4'


def test_quota_identity_authenticated_uses_user_pk(better_auth_secret):
    _, user = make_authenticated_client()
    assert _quota_identity(auth_request(user)) == f'user:{user.pk}'


def test_quota_cache_key_distinct_per_identity():
    key_a = _quota_cache_key(anon_request('1.1.1.1'))
    key_b = _quota_cache_key(anon_request('2.2.2.2'))
    assert key_a != key_b


# --- check_operation_quota / increment_operation_quota ---

def test_check_operation_quota_under_limit_allows(settings):
    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 3
    request = anon_request('9.9.9.1')
    assert check_operation_quota(request) is None


def test_increment_then_check_respects_limit(settings):
    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 2
    request = anon_request('9.9.9.2')

    assert check_operation_quota(request) is None
    increment_operation_quota(request)
    assert check_operation_quota(request) is None
    increment_operation_quota(request)

    blocked = check_operation_quota(request)
    assert blocked is not None
    assert blocked.status_code == 429
    assert blocked.data['code'] == 'quota_exceeded'


def test_increment_operation_quota_is_noop_for_pro(
    settings, better_auth_secret
):
    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 1
    _, user = make_authenticated_client()
    Subscription.objects.create(user=user, plan=Subscription.PLAN_PRO)
    request = auth_request(user)

    for _ in range(5):
        assert check_operation_quota(request) is None
        increment_operation_quota(request)

    assert check_operation_quota(request) is None


def test_quota_is_isolated_per_identity(settings):
    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 1
    request_a = anon_request('5.5.5.1')
    request_b = anon_request('5.5.5.2')

    increment_operation_quota(request_a)

    assert check_operation_quota(request_a) is not None
    assert check_operation_quota(request_b) is None


# --- get_quota_status ---

def test_get_quota_status_free_account_shape(settings):
    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 10
    settings.PDFLY_FREE_MAX_FILE_SIZE = 20 * 1024 * 1024
    request = anon_request('7.7.7.1')
    increment_operation_quota(request)

    status = get_quota_status(request)

    assert status == {
        'plan': Subscription.PLAN_FREE,
        'monthly_limit': 10,
        'monthly_used': 1,
        'max_file_size': 20 * 1024 * 1024,
    }


def test_get_quota_status_pro_account_shape(settings, better_auth_secret):
    settings.PDFLY_PRO_MAX_FILE_SIZE = 50 * 1024 * 1024
    _, user = make_authenticated_client()
    Subscription.objects.create(user=user, plan=Subscription.PLAN_PRO)

    status = get_quota_status(auth_request(user))

    assert status == {
        'plan': Subscription.PLAN_PRO,
        'monthly_limit': None,
        'monthly_used': None,
        'max_file_size': 50 * 1024 * 1024,
    }


def test_get_quota_status_caps_used_at_limit(settings):
    """Le compteur peut theoriquement depasser la limite (course entre
    deux toutes premieres requetes simultanees, documentee dans
    accounts.quota.increment_operation_quota) : l'affichage plafonne
    toujours a la limite plutot que de montrer un depassement."""
    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 1
    request = anon_request('7.7.7.2')
    increment_operation_quota(request)
    increment_operation_quota(request)

    assert get_quota_status(request)['monthly_used'] == 1


# --- GET /api/accounts/usage ---

def test_usage_endpoint_anonymous(settings):
    settings.PDFLY_FREE_MONTHLY_OPERATIONS = 10
    response = Client().get('/api/accounts/usage')

    assert response.status_code == 200
    data = response.json()
    assert data['plan'] == Subscription.PLAN_FREE
    assert data['monthly_limit'] == 10


def test_usage_endpoint_authenticated_pro(settings, better_auth_secret):
    settings.PDFLY_PRO_MAX_FILE_SIZE = 50 * 1024 * 1024
    auth_client, user = make_authenticated_client()
    Subscription.objects.create(user=user, plan=Subscription.PLAN_PRO)

    response = auth_client.get('/api/accounts/usage')

    assert response.status_code == 200
    data = response.json()
    assert data['plan'] == Subscription.PLAN_PRO
    assert data['monthly_limit'] is None
    assert data['max_file_size'] == 50 * 1024 * 1024
