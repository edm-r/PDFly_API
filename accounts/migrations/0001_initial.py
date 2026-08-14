# Ecrite a la main plutot que generee par `makemigrations` : l'auto-
# detecteur de Django, lorsque deux modeles non geres (managed = False)
# sont crees dans la meme migration et que l'un porte une cle etrangere
# vers l'autre, omet silencieusement le champ de cle etrangere plutot
# que de reordonner les operations ou d'ajouter une etape AddField
# separee comme il le ferait pour des modeles geres. Cree BetterAuthUser
# avant BetterAuthSession pour lever toute ambiguite, et inclut
# explicitement le champ `user`.
#
# Aucune de ces operations n'execute de DDL reel (managed = False) :
# les tables "user" et "session" existent deja, creees par l'adaptateur
# Postgres de Better Auth (frontend/src/lib/auth.ts, applique via
# `npx @better-auth/cli migrate`). Cette migration ne fait qu'informer
# Django de leur forme, pour que l'ORM (select_related, filter(user=...))
# fonctionne correctement.
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name='BetterAuthUser',
            fields=[
                (
                    'id',
                    models.TextField(primary_key=True, serialize=False),
                ),
                ('name', models.TextField()),
                ('email', models.TextField(unique=True)),
                (
                    'email_verified',
                    models.BooleanField(db_column='emailVerified'),
                ),
                ('image', models.TextField(null=True)),
                ('created_at', models.DateTimeField(db_column='createdAt')),
                ('updated_at', models.DateTimeField(db_column='updatedAt')),
                ('role', models.TextField(null=True)),
                ('banned', models.BooleanField(null=True)),
                (
                    'ban_reason',
                    models.TextField(db_column='banReason', null=True),
                ),
                (
                    'ban_expires',
                    models.DateTimeField(db_column='banExpires', null=True),
                ),
                ('last_seen_at', models.DateTimeField(null=True)),
            ],
            options={
                'db_table': 'user',
                'managed': False,
            },
        ),
        migrations.CreateModel(
            name='BetterAuthSession',
            fields=[
                (
                    'id',
                    models.TextField(primary_key=True, serialize=False),
                ),
                (
                    'expires_at',
                    models.DateTimeField(db_column='expiresAt'),
                ),
                ('token', models.TextField(unique=True)),
                ('created_at', models.DateTimeField(db_column='createdAt')),
                ('updated_at', models.DateTimeField(db_column='updatedAt')),
                (
                    'ip_address',
                    models.TextField(db_column='ipAddress', null=True),
                ),
                (
                    'user_agent',
                    models.TextField(db_column='userAgent', null=True),
                ),
                (
                    'impersonated_by',
                    models.TextField(db_column='impersonatedBy', null=True),
                ),
                (
                    'user',
                    models.ForeignKey(
                        db_column='userId',
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name='sessions',
                        to='accounts.betterauthuser',
                    ),
                ),
            ],
            options={
                'db_table': 'session',
                'managed': False,
            },
        ),
    ]
