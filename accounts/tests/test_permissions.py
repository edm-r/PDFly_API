import pytest

from accounts.permissions import HasPermission, ROLE_PERMISSIONS, role_has_permission


class FakeUser:
    def __init__(self, role, authenticated=True):
        self.role = role
        self.is_authenticated = authenticated


class FakeRequest:
    def __init__(self, user):
        self.user = user


# spec section 8 : "chaque endpoint d'administration verifie
# explicitement que le role de la session courante figure dans la liste
# des roles autorises pour cette ressource precise, plutot que de se
# contenter de verifier la presence d'une session valide." Ces tests
# couvrent la matrice entiere (3 roles x 4 ressources), pas un
# echantillon : une regression sur une seule permission serait aussi
# grave qu'un defaut de couverture complet.
@pytest.mark.parametrize(
    'role,permission,expected',
    [
        # user : aucune permission d'administration.
        ('user', 'dashboard:read', False),
        ('user', 'users:read', False),
        ('user', 'users:write', False),
        ('user', 'users:impersonate', False),
        ('user', 'sessions:revoke', False),
        ('user', 'securityLogs:read', False),
        # support : lecture seule (dashboard, users, journaux).
        ('support', 'dashboard:read', True),
        ('support', 'users:read', True),
        ('support', 'securityLogs:read', True),
        ('support', 'users:write', False),
        ('support', 'users:impersonate', False),
        ('support', 'sessions:revoke', False),
        # super_admin : lecture et ecriture completes.
        ('super_admin', 'dashboard:read', True),
        ('super_admin', 'users:read', True),
        ('super_admin', 'users:write', True),
        ('super_admin', 'users:impersonate', True),
        ('super_admin', 'sessions:revoke', True),
        ('super_admin', 'securityLogs:read', True),
        # role inconnu ou absent : jamais d'acces implicite.
        ('inconnu', 'dashboard:read', False),
        (None, 'dashboard:read', False),
        ('', 'dashboard:read', False),
    ],
)
def test_role_has_permission_matrix(role, permission, expected):
    assert role_has_permission(role, permission) is expected


def test_role_permissions_matrix_has_exactly_three_roles():
    # Garde-fou : si un role est ajoute/retire dans
    # accounts/permissions.py sans mettre a jour ce test, on veut un
    # echec explicite plutot qu'un trou de couverture silencieux.
    assert set(ROLE_PERMISSIONS) == {'user', 'support', 'super_admin'}


class TestHasPermission:
    def test_denies_anonymous_request(self):
        permission = HasPermission('dashboard:read')
        request = FakeRequest(user=None)
        assert permission.has_permission(request, view=None) is False

    def test_denies_unauthenticated_user_object(self):
        permission = HasPermission('dashboard:read')
        request = FakeRequest(user=FakeUser('super_admin', authenticated=False))
        assert permission.has_permission(request, view=None) is False

    def test_denies_insufficient_role(self):
        permission = HasPermission('users:write')
        request = FakeRequest(user=FakeUser('support'))
        assert permission.has_permission(request, view=None) is False

    def test_allows_sufficient_role(self):
        permission = HasPermission('users:write')
        request = FakeRequest(user=FakeUser('super_admin'))
        assert permission.has_permission(request, view=None) is True

    def test_instance_is_callable_and_returns_itself(self):
        # DRF appelle `permission()` sur chaque entree de
        # permission_classes (voir APIView.get_permissions) : cette
        # instance parametree doit donc etre son propre "constructeur".
        permission = HasPermission('sessions:revoke')
        assert permission() is permission
