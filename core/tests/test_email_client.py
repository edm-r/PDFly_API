import requests

from core.email_client import send_email


def test_send_email_noop_without_api_key(settings, monkeypatch):
    settings.RESEND_API_KEY = None
    called = []
    monkeypatch.setattr(
        requests, 'post', lambda *a, **kw: called.append((a, kw))
    )

    send_email('user@example.com', 'Sujet', '<p>corps</p>')

    assert called == []


def test_send_email_posts_to_resend_when_key_present(settings, monkeypatch):
    settings.RESEND_API_KEY = 'test_key_123'
    settings.EMAIL_FROM = 'PDFly <no-reply@pdfly.app>'
    captured = {}

    class FakeResponse:
        status_code = 200
        text = ''

    def fake_post(url, headers=None, json=None, timeout=None):
        captured['url'] = url
        captured['headers'] = headers
        captured['json'] = json
        return FakeResponse()

    monkeypatch.setattr(requests, 'post', fake_post)

    send_email('user@example.com', 'Votre fichier est pret', '<p>Lien</p>')

    assert captured['url'] == 'https://api.resend.com/emails'
    assert captured['headers']['Authorization'] == 'Bearer test_key_123'
    assert captured['json']['to'] == ['user@example.com']
    assert captured['json']['subject'] == 'Votre fichier est pret'
    assert captured['json']['from'] == 'PDFly <no-reply@pdfly.app>'


def test_send_email_never_raises_on_network_error(settings, monkeypatch):
    settings.RESEND_API_KEY = 'test_key_123'

    def raise_error(*a, **kw):
        raise requests.RequestException('boom')

    monkeypatch.setattr(requests, 'post', raise_error)

    # Ne doit lever aucune exception : un email non envoye ne doit
    # jamais faire echouer OperationClaimView (deja repondu 200 au
    # moment ou la tache Celery s'execute).
    send_email('user@example.com', 'Sujet', '<p>corps</p>')


def test_send_email_logs_http_error_without_raising(settings, monkeypatch):
    settings.RESEND_API_KEY = 'test_key_123'

    class FakeResponse:
        status_code = 422
        text = '{"message": "invalid to address"}'

    monkeypatch.setattr(
        requests, 'post', lambda *a, **kw: FakeResponse()
    )

    send_email('bad-address', 'Sujet', '<p>corps</p>')
