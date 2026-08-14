import uuid

from django.db import models


class BetterAuthUser(models.Model):
    """
    Reflet non gere (managed = False) de la table "user" creee et
    maintenue par l'adaptateur Postgres de Better Auth (cote Next.js,
    frontend/src/lib/auth.ts), jamais par une migration Django. Les
    colonnes et leurs types exacts sont repris du fichier de migration
    genere par `npx @better-auth/cli generate`
    (frontend/better-auth_migrations/*.sql) plutot que devines : id est
    du texte (pas un uuid Postgres natif), meme si sa valeur est un UUID
    genere par advanced.database.generateId (voir auth.ts) pour rester
    coherent en format avec le reste des identifiants PDFly (section 5
    de la spec).

    role, banned, ban_reason, ban_expires proviennent du plugin `admin`
    de Better Auth (colonnes ajoutees automatiquement par ce plugin, pas
    par PDFly). last_seen_at est le seul champ additionnel propre a
    PDFly (spec section 5.12), declare via `user.additionalFields` dans
    auth.ts, mis a jour par Django (pont de session,
    accounts/authentication.py) et non par Better Auth lui-meme.
    """

    id = models.TextField(primary_key=True)
    name = models.TextField()
    email = models.TextField(unique=True)
    email_verified = models.BooleanField(db_column='emailVerified')
    image = models.TextField(null=True)
    created_at = models.DateTimeField(db_column='createdAt')
    updated_at = models.DateTimeField(db_column='updatedAt')
    role = models.TextField(null=True)
    banned = models.BooleanField(null=True)
    ban_reason = models.TextField(null=True, db_column='banReason')
    ban_expires = models.DateTimeField(null=True, db_column='banExpires')
    last_seen_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = 'user'

    def __str__(self):
        return self.email

    # Duck-typing attendu par Django/DRF pour tout objet place sur
    # request.user (IsAuthenticated, templates, etc.), sans heriter de
    # AbstractBaseUser : ce modele ne gere ni mot de passe ni session
    # lui-meme, ce role appartient entierement a Better Auth.
    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False

    @property
    def is_active(self):
        return not self.banned

    @property
    def subscription_plan(self):
        """
        Palier deduit de l'abonnement actif le plus recent (spec 5.12) :
        jamais duplique sur ce modele, pour conserver une unique source
        de verite. Free par defaut en l'absence de ligne Subscription
        active.
        """
        active_statuses = [
            Subscription.STATUS_ACTIVE, Subscription.STATUS_TRIALING
        ]
        latest = self.subscriptions.filter(
            status__in=active_statuses
        ).order_by('-started_at').first()
        return latest.plan if latest else Subscription.PLAN_FREE


class BetterAuthSession(models.Model):
    """
    Reflet non gere de la table "session" de Better Auth. Utilise
    uniquement en lecture par accounts/authentication.py pour resoudre
    une session a partir du cookie signe transmis par le navigateur
    (section 3.2 de la spec : validation par lecture Postgres partagee,
    plutot que par introspection HTTP, les deux services partageant deja
    la meme base).
    """

    id = models.TextField(primary_key=True)
    expires_at = models.DateTimeField(db_column='expiresAt')
    token = models.TextField(unique=True)
    created_at = models.DateTimeField(db_column='createdAt')
    updated_at = models.DateTimeField(db_column='updatedAt')
    ip_address = models.TextField(null=True, db_column='ipAddress')
    user_agent = models.TextField(null=True, db_column='userAgent')
    user = models.ForeignKey(
        BetterAuthUser,
        on_delete=models.DO_NOTHING,
        db_column='userId',
        related_name='sessions',
    )
    # Renseigne pendant une impersonation (plugin admin) : id de
    # l'administrateur a l'origine de la session, jamais celui de
    # l'utilisateur impersonne. Utilise pour afficher le bandeau
    # d'avertissement permanent cote frontend (spec 2.12) tant que cette
    # session reste active.
    impersonated_by = models.TextField(null=True, db_column='impersonatedBy')

    class Meta:
        managed = False
        db_table = 'session'


class Subscription(models.Model):
    """
    Abonnement d'un utilisateur a un palier payant (spec section 5.13).
    Un utilisateur sans ligne active est considere au palier Free par
    defaut (voir User.subscription_plan ci-dessous, deduit plutot que
    duplique). Table geree par Django (managed = True, a la difference
    de BetterAuthUser/BetterAuthSession) : propre a PDFly, pas a Better
    Auth.
    """

    PLAN_FREE = 'free'
    PLAN_PRO = 'pro'
    PLAN_CHOICES = [(PLAN_FREE, 'Free'), (PLAN_PRO, 'Pro')]

    STATUS_ACTIVE = 'active'
    STATUS_TRIALING = 'trialing'
    STATUS_PAST_DUE = 'past_due'
    STATUS_CANCELED = 'canceled'
    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'Active'),
        (STATUS_TRIALING, 'Trialing'),
        (STATUS_PAST_DUE, 'Past due'),
        (STATUS_CANCELED, 'Canceled'),
    ]

    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False
    )
    # db_constraint=False : meme raison que Operation.user (core/models.py)
    # - la table "user" est possedee par Better Auth, systeme distinct.
    user = models.ForeignKey(
        BetterAuthUser,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='subscriptions',
    )
    plan = models.CharField(
        max_length=10, choices=PLAN_CHOICES, default=PLAN_FREE
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_ACTIVE
    )
    started_at = models.DateTimeField(auto_now_add=True)
    current_period_end = models.DateTimeField(null=True, blank=True)
    canceled_at = models.DateTimeField(null=True, blank=True)
    # Integration effective d'un prestataire de paiement hors perimetre
    # (spec section 15) : ce champ prepare seulement l'integration.
    payment_provider_customer_id = models.CharField(
        max_length=255, null=True, blank=True
    )

    class Meta:
        ordering = ['-started_at']

    def __str__(self):
        return f'{self.user_id} - {self.plan} ({self.status})'


class ApiKey(models.Model):
    """
    Cle d'acces pour appeler l'API PDFly depuis un outil tiers (spec
    section 5.14). L'emission reste reservee au palier Pro pour cette
    version (spec 15.1 : "reserve aux comptes Pro, ou a une liste
    restreinte de comptes actives manuellement" - choix retenu : Pro
    uniquement, verifie par la vue de creation plutot que par un champ
    dedie).
    """

    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False
    )
    user = models.ForeignKey(
        BetterAuthUser,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='api_keys',
    )
    name = models.CharField(max_length=100)
    key_prefix = models.CharField(max_length=20)
    # Seule la version hachee est persistee (spec section 8) : la valeur
    # en clair n'est jamais stockee, montree qu'une seule fois a la
    # creation (accounts/views_admin.py).
    key_hash = models.CharField(max_length=128)
    scopes = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    # Une cle revoquee n'est jamais supprimee (spec 5.14) : seulement
    # desactivee, pour conserver la tracabilite de son historique d'usage.
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.key_prefix}...)'


class AuditLog(models.Model):
    """
    Journal d'audit immuable des actions sensibles (spec section 5.15).
    Ecriture seule du point de vue applicatif : aucun endpoint ne permet
    sa modification ou sa suppression, y compris pour un super_admin
    (spec section 8).
    """

    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False
    )
    # Nul pour une action declenchee par le systeme plutot que par un
    # utilisateur identifie (spec 5.15) - ex. purge automatique.
    actor = models.ForeignKey(
        BetterAuthUser,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        db_constraint=False,
        related_name='audit_actions',
    )
    action = models.CharField(max_length=100)
    target_type = models.CharField(max_length=100, null=True, blank=True)
    target_id = models.CharField(max_length=255, null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.action} @ {self.created_at}'
