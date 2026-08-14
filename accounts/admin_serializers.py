from django.utils import timezone
from rest_framework import serializers

from .models import AuditLog, BetterAuthSession, BetterAuthUser


class AdminUserListSerializer(serializers.ModelSerializer):
    subscription_plan = serializers.CharField(read_only=True)

    class Meta:
        model = BetterAuthUser
        fields = [
            'id', 'email', 'name', 'role', 'banned', 'email_verified',
            'created_at', 'last_seen_at', 'subscription_plan',
        ]


class AdminSessionSerializer(serializers.ModelSerializer):
    class Meta:
        model = BetterAuthSession
        fields = [
            'id', 'created_at', 'expires_at', 'ip_address', 'user_agent',
            'impersonated_by',
        ]


class AdminUserDetailSerializer(AdminUserListSerializer):
    # SerializerMethodField plutot qu'un champ direct sur `sessions` :
    # Django interdit la reassignation directe de l'attribut manager
    # inverse (user.sessions = ...leve TypeError), qui serait de toute
    # facon dangereuse ici (elle tenterait de reassigner la relation
    # elle-meme, pas seulement de filtrer l'affichage). Ne montre que
    # les sessions non expirees (spec 2.12 : "liste des sessions
    # actives").
    sessions = serializers.SerializerMethodField()
    operation_count = serializers.IntegerField(read_only=True)

    class Meta(AdminUserListSerializer.Meta):
        fields = AdminUserListSerializer.Meta.fields + [
            'sessions', 'operation_count',
        ]

    def get_sessions(self, user):
        active = user.sessions.filter(expires_at__gt=timezone.now())
        return AdminSessionSerializer(active, many=True).data


class AuditLogSerializer(serializers.ModelSerializer):
    actor_email = serializers.CharField(
        source='actor.email', read_only=True, default=None
    )

    class Meta:
        model = AuditLog
        fields = [
            'id', 'actor', 'actor_email', 'action', 'target_type',
            'target_id', 'metadata', 'ip_address', 'created_at',
        ]
