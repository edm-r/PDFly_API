from django.core.cache import cache
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework import status

from core.models import Operation
from . import posthog_query
from .admin_base import AdminAPIView
from .admin_serializers import (
    AdminUserDetailSerializer,
    AdminUserListSerializer,
    AuditLogSerializer,
)
from .models import AuditLog, BetterAuthSession, BetterAuthUser
from .permissions import HasPermission

# Duree de mise en cache des reponses PostHog (spec 7.10 : "mise en
# cache cote Django pour limiter le nombre d'appels"). Cache Redis
# partage, deja utilise pour le throttling DRF.
_ANALYTICS_CACHE_SECONDS = 60


class AdminDashboardView(AdminAPIView):
    permission_classes = [HasPermission('dashboard:read')]

    def get(self, request):
        now = timezone.now()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        operations_qs = Operation.objects.all()
        total_recent = operations_qs.filter(
            created_at__gte=now - timezone.timedelta(hours=24)
        ).count()
        success_recent = operations_qs.filter(
            created_at__gte=now - timezone.timedelta(hours=24),
            status=Operation.STATUS_SUCCESS,
        ).count()
        success_rate = (
            round(success_recent / total_recent * 100, 1)
            if total_recent else None
        )

        plan_counts = {'free': 0, 'pro': 0}
        for user in BetterAuthUser.objects.all().only('id'):
            plan_counts[user.subscription_plan] = (
                plan_counts.get(user.subscription_plan, 0) + 1
            )

        return Response({
            'active_operations': operations_qs.filter(
                status=Operation.STATUS_PROCESSING
            ).count(),
            'operations_last_24h': total_recent,
            'success_rate_last_24h': success_rate,
            'signups_today': BetterAuthUser.objects.filter(
                created_at__gte=today_start
            ).count(),
            'plan_distribution': plan_counts,
        })


class AdminUserPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


class AdminUserListView(AdminAPIView):
    permission_classes = [HasPermission('users:read')]
    pagination_class = AdminUserPagination

    def get(self, request):
        qs = BetterAuthUser.objects.all().order_by('-created_at')

        search = request.query_params.get('search')
        if search:
            qs = qs.filter(
                Q(email__icontains=search) | Q(name__icontains=search)
            )
        role = request.query_params.get('role')
        if role:
            qs = qs.filter(role=role)

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(qs, request)
        serializer = AdminUserListSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)


class AdminUserDetailView(AdminAPIView):
    permission_classes = [HasPermission('users:read')]

    def get(self, request, user_id):
        try:
            user = BetterAuthUser.objects.get(id=user_id)
        except BetterAuthUser.DoesNotExist:
            return Response(
                {'error': 'Utilisateur introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        user.operation_count = Operation.objects.filter(  # type: ignore
            user_id=user.id
        ).count()
        serializer = AdminUserDetailSerializer(user)
        return Response(serializer.data)


class AdminUserRoleView(AdminAPIView):
    permission_classes = [HasPermission('users:write')]
    _VALID_ROLES = {'user', 'support', 'super_admin'}

    def patch(self, request, user_id):
        new_role = request.data.get('role')
        if new_role not in self._VALID_ROLES:
            return Response(
                {'error': 'Role invalide.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            user = BetterAuthUser.objects.get(id=user_id)
        except BetterAuthUser.DoesNotExist:
            return Response(
                {'error': 'Utilisateur introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        old_role = user.role
        user.role = new_role
        user.save(update_fields=['role'])

        self.log_action(
            request, 'user.role_changed', target_type='User',
            target_id=user.id,
            metadata={'old_role': old_role, 'new_role': new_role},
        )
        return Response({'id': user.id, 'role': user.role})


class AdminUserRevokeSessionsView(AdminAPIView):
    permission_classes = [HasPermission('sessions:revoke')]

    def post(self, request, user_id):
        try:
            user = BetterAuthUser.objects.get(id=user_id)
        except BetterAuthUser.DoesNotExist:
            return Response(
                {'error': 'Utilisateur introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Suppression directe des lignes "session" partagees (spec 3.2) :
        # revocation a effet immediat pour le pont d'authentification
        # Django (accounts/authentication.py), sans dependre d'une
        # action cote Better Auth qui ne peut de toute facon pas
        # s'executer depuis ce processus Django.
        revoked_count = BetterAuthSession.objects.filter(user=user).count()
        BetterAuthSession.objects.filter(user=user).delete()

        self.log_action(
            request, 'user.session_revoked', target_type='User',
            target_id=user.id, metadata={'revoked_count': revoked_count},
        )
        return Response({'revoked_count': revoked_count})


class AdminUserImpersonateView(AdminAPIView):
    permission_classes = [HasPermission('users:impersonate')]

    def post(self, request, user_id):
        try:
            user = BetterAuthUser.objects.get(id=user_id)
        except BetterAuthUser.DoesNotExist:
            return Response(
                {'error': 'Utilisateur introuvable.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Journalise AVANT l'ouverture effective de la session (spec 8 :
        # "jamais apres, pour ne pas risquer de perdre la trace d'une
        # impersonation interrompue"). Django ne peut pas creer une
        # session valide au sens de Better Auth (cycle de vie possede
        # par ce systeme distinct, cote Next.js) : ce endpoint autorise
        # et journalise l'action, puis le frontend appelle
        # authClient.admin.impersonateUser (plugin admin natif) pour
        # ouvrir effectivement la session, immediatement apres.
        self.log_action(
            request, 'user.impersonated', target_type='User',
            target_id=user.id, metadata={'target_email': user.email},
        )
        return Response({'user_id': user.id, 'email': user.email})


class AdminSecurityLogsView(AdminAPIView):
    permission_classes = [HasPermission('securityLogs:read')]
    pagination_class = AdminUserPagination

    def get(self, request):
        qs = AuditLog.objects.select_related('actor').all()

        action = request.query_params.get('action')
        if action:
            qs = qs.filter(action=action)
        actor_id = request.query_params.get('actor')
        if actor_id:
            qs = qs.filter(actor_id=actor_id)

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(qs, request)
        serializer = AuditLogSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)


class AdminAnalyticsOverviewView(AdminAPIView):
    permission_classes = [HasPermission('dashboard:read')]

    def get(self, request):
        cache_key = 'admin-analytics-overview'
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        if not posthog_query.is_configured():
            return Response(
                {'configured': False, 'events_by_type': []}
            )

        columns, results = posthog_query.query_hogql(
            "SELECT event, count() AS n FROM events "
            "WHERE timestamp > now() - INTERVAL 30 DAY "
            "GROUP BY event ORDER BY n DESC LIMIT 20"
        )
        data = {
            'configured': True,
            'events_by_type': posthog_query.rows_as_dicts(columns, results),
        }
        cache.set(cache_key, data, timeout=_ANALYTICS_CACHE_SECONDS)
        return Response(data)


class AdminAnalyticsMapView(AdminAPIView):
    permission_classes = [HasPermission('dashboard:read')]

    def get(self, request):
        cache_key = 'admin-analytics-map'
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        if not posthog_query.is_configured():
            return Response({'configured': False, 'countries': []})

        # Agrege par pays uniquement (spec 2.12/2.13 : jamais de suivi
        # de localisation precise individuelle) - les evenements
        # cote navigateur (posthog-js) portent $geoip_country_name via
        # la geolocalisation IP cote serveur PostHog, jamais l'IP
        # complete elle-meme.
        columns, results = posthog_query.query_hogql(
            "SELECT properties.$geoip_country_name AS country, "
            "count() AS n FROM events "
            "WHERE timestamp > now() - INTERVAL 30 DAY "
            "AND properties.$geoip_country_name IS NOT NULL "
            "GROUP BY country ORDER BY n DESC LIMIT 100"
        )
        data = {
            'configured': True,
            'countries': posthog_query.rows_as_dicts(columns, results),
        }
        cache.set(cache_key, data, timeout=_ANALYTICS_CACHE_SECONDS)
        return Response(data)


class AdminAnalyticsFeaturesView(AdminAPIView):
    permission_classes = [HasPermission('dashboard:read')]

    def get(self, request):
        cache_key = 'admin-analytics-features'
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        # Classement des 8 modules par nombre d'operations et taux de
        # complétion (spec 2.12) : source directe Django (Operation),
        # plus fiable que de recalculer depuis PostHog puisque
        # l'information existe deja integralement en base applicative.
        is_success = Q(status=Operation.STATUS_SUCCESS)
        rows = (
            Operation.objects.values('type')
            .annotate(
                started=Count('id'),
                completed=Count('id', filter=is_success),
            )
            .order_by('-started')
        )
        features = [
            {
                'module': row['type'],
                'started': row['started'],
                'completed': row['completed'],
                'completion_rate': (
                    round(row['completed'] / row['started'] * 100, 1)
                    if row['started'] else 0
                ),
            }
            for row in rows
        ]
        data = {'features': features}
        cache.set(cache_key, data, timeout=_ANALYTICS_CACHE_SECONDS)
        return Response(data)
