from rest_framework.permissions import BasePermission

# Matrice role/permission centralisee (spec section 8 : "une unique
# fonction de verification reutilisee par toutes les vues
# d'administration, pour eviter une divergence progressive entre
# endpoints"). Miroir exact de frontend/src/lib/permissions.ts (les
# permissions Better Auth elles-memes s'appliquent aux routes
# Next.js/Better Auth ; celle-ci s'applique aux endpoints /api/admin/*
# exposes par Django, processus distinct qui ne peut pas reutiliser
# directement l'objet AccessControl JavaScript). Toute modification d'un
# cote doit etre reportee de l'autre.
ROLE_PERMISSIONS = {
    'user': frozenset(),
    'support': frozenset({
        'dashboard:read',
        'users:read',
        'securityLogs:read',
    }),
    'super_admin': frozenset({
        'dashboard:read',
        'users:read',
        'users:write',
        'users:impersonate',
        'sessions:revoke',
        'securityLogs:read',
    }),
}


def role_has_permission(role, permission):
    """
    True si `role` (chaine, ou None) dispose de `permission`
    (ex. 'users:write'). Toujours False pour un role inconnu ou None,
    plutot que de lever une exception : un role absent ou mal forme ne
    doit jamais etre traite comme disposant d'un acces implicite.
    """
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


class HasPermission(BasePermission):
    """
    Permission DRF parametree par une chaine 'resource:action'
    (ex. 'users:impersonate'). Usage :

        class SomeAdminView(APIView):
            permission_classes = [HasPermission('users:write')]

    Refuse (403) si aucune session valide n'a ete resolue par
    BetterAuthSessionAuthentication (request.user reste anonyme) ou si
    le role resolu ne dispose pas de la permission demandee. Ne
    distingue jamais, dans la reponse, "role insuffisant" de "aucune
    session" (spec section 9 : message generique, sans detailler la
    permission precise manquante).
    """

    message = 'Acces reserve a un role dispose de la permission requise.'

    def __init__(self, permission):
        self.permission = permission

    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        if user is None or not getattr(user, 'is_authenticated', False):
            return False
        return role_has_permission(getattr(user, 'role', None), self.permission)

    # DRF instancie permission_classes sans arguments (`Permission()`) ;
    # ce constructeur retourne une factory pour que
    # `permission_classes = [HasPermission('x:y')]` fonctionne tel quel,
    # sans classe intermediaire par permission.
    def __call__(self):
        return self
