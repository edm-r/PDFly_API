import importlib

import posthog
import pytest


# Ce module teste core.posthog_client directement (pas seulement via
# core.signals, qui mocke capture() et ne peut donc jamais detecter ce
# genre de regression) : un bug reel a ete decouvert en test manuel de
# bout en bout, jamais en test unitaire, precisement parce que les tests
# de core/tests/test_signals.py mockent core.signals.capture avant
# meme d'atteindre le SDK posthog reel. Sans cle configuree, le SDK
# posthog-python tente neanmoins d'instancier un Client() reel a la
# premiere capture() (a travers posthog._proxy()), dont le constructeur
# exige un api_key de type str - y compris lorsque `disabled=True` est
# passe, ce flag ne prenant effet qu'apres construction reussie. Sans
# le court-circuit explicite de core.posthog_client.capture(), chaque
# tache Celery des 8 modules aurait plante a la premiere tentative de
# capture, dans tout environnement sans cle PostHog reelle (developpement
# et toute nouvelle installation en production avant configuration).
@pytest.fixture(autouse=True)
def reset_posthog_module_state():
    original_api_key = posthog.api_key
    yield
    posthog.api_key = original_api_key
    posthog.default_client = None


def _reload_with_key(settings, api_key):
    settings.POSTHOG_PROJECT_API_KEY = api_key
    import core.posthog_client as module

    return importlib.reload(module)


class TestPostHogClientWithoutApiKey:
    def test_capture_never_calls_real_sdk(self, settings, monkeypatch):
        module = _reload_with_key(settings, None)

        called = []
        monkeypatch.setattr(
            posthog, 'capture', lambda **kwargs: called.append(kwargs)
        )

        # Ne doit lever aucune exception (c'etait le bug reel) et ne
        # jamais atteindre le SDK.
        module.capture('user-1', 'operation_started', {'module': 'merge'})
        assert called == []

    def test_capture_does_not_construct_real_client(self, settings):
        # Reproduit exactement le scenario du bug reel : sans mock sur
        # posthog.capture, un appel non court-circuite tenterait
        # d'instancier posthog.Client(api_key=None, ...) et leverait
        # AssertionError ("api_key must have..."). Ce test echoue si le
        # court-circuit est retire.
        module = _reload_with_key(settings, None)
        module.capture('user-1', 'operation_started', {'module': 'merge'})


class TestPostHogClientWithApiKey:
    def test_sets_module_level_api_key_attribute(self, settings):
        # Attribut reellement lu par posthog._proxy() (voir
        # posthog/__init__.py) : project_api_key est un attribut
        # distinct qui ne suffit pas, erreur commise puis corrigee
        # pendant le developpement de cette integration.
        _reload_with_key(settings, 'phc_test_key_123')
        assert posthog.api_key == 'phc_test_key_123'

    def test_capture_forwards_to_real_sdk_when_key_present(
        self, settings, monkeypatch
    ):
        module = _reload_with_key(settings, 'phc_test_key_123')

        called = []
        monkeypatch.setattr(
            posthog, 'capture', lambda **kwargs: called.append(kwargs)
        )

        module.capture('user-1', 'operation_started', {'module': 'merge'})

        assert len(called) == 1
        assert called[0]['distinct_id'] == 'user-1'
        assert called[0]['event'] == 'operation_started'
        assert called[0]['properties'] == {'module': 'merge'}

    def test_capture_defaults_properties_to_empty_dict(
        self, settings, monkeypatch
    ):
        module = _reload_with_key(settings, 'phc_test_key_123')
        called = []
        monkeypatch.setattr(
            posthog, 'capture', lambda **kwargs: called.append(kwargs)
        )

        module.capture('user-1', 'operation_started')

        assert called[0]['properties'] == {}
