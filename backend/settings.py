import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

_INSECURE_DEFAULT_KEY = 'dev-insecure-key-change-in-production'
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', _INSECURE_DEFAULT_KEY)
DEBUG = os.environ.get('DJANGO_DEBUG', 'true').lower() == 'true'
ALLOWED_HOSTS = os.environ.get(
    'ALLOWED_HOSTS', 'localhost,127.0.0.1'
).split(',')

# Garde-fou de demarrage : un DJANGO_SECRET_KEY explicite et distinct de la
# valeur par defaut est obligatoire dès que DEBUG est desactive, plutot que
# de laisser une instance de production tourner silencieusement avec une
# cle secrete connue publiquement (ce depot etant lui-meme public/partage).
if not DEBUG and SECRET_KEY == _INSECURE_DEFAULT_KEY:
    raise RuntimeError(
        'DJANGO_SECRET_KEY doit etre defini a une valeur secrete propre a '
        "l'environnement lorsque DJANGO_DEBUG=false. Generez-en une par "
        'exemple avec : python -c "from django.core.management.utils import '
        'get_random_secret_key; print(get_random_secret_key())"'
    )

# Securite HTTPS/cookies : n'a de sens qu'en production (DEBUG=false),
# lorsque l'application tourne derriere un reverse proxy TLS (nginx,
# load balancer) qui transmet le protocole d'origine via l'en-tete
# X-Forwarded-Proto. Laisser desactive en developpement, ou le trafic
# local est en clair par defaut.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = (
        os.environ.get('DJANGO_SECURE_SSL_REDIRECT', 'true').lower() == 'true'
    )
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30  # 30 jours
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_CONTENT_TYPE_NOSNIFF = True

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'corsheaders',
    'django_celery_beat',
    'django_celery_results',
    'accounts',
    'core',
    'merge',
    'watermark',
    'compress',
    'split',
    'rotate',
    'protect',
    'extract',
    'metadata',
]  # noqa: E501

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'backend.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'backend.wsgi.application'

# PostgreSQL, partagee avec les tables gerees par l'adaptateur Better Auth
# (utilisateur, session, compte lie, jeton de verification - cf. Phase 11
# de la spec, section 3.1/3.2). Remplace SQLite : la presence de comptes
# utilisateurs et de sessions rend PostgreSQL necessaire desormais, plutot
# qu'en montee en charge ulterieure comme envisage dans une version
# anterieure de la spec. Django et Better Auth (cote Next.js) pointent
# sur la meme base ; la validation de session cote Django (section 3.2)
# lit directement les tables Better Auth via des modeles non-geres
# (voir accounts/models_betterauth.py), plutot que par introspection
# HTTP - les deux partagent deja la connexion, l'aller-retour reseau
# supplementaire n'apporterait rien.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('POSTGRES_DB', 'pdfly'),
        'USER': os.environ.get('POSTGRES_USER', 'pdfly'),
        'PASSWORD': os.environ.get('POSTGRES_PASSWORD', 'pdfly'),
        'HOST': os.environ.get('POSTGRES_HOST', 'localhost'),
        'PORT': os.environ.get('POSTGRES_PORT', '5433'),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': (
            'django.contrib.auth.password_validation.'
            'UserAttributeSimilarityValidator'
        )
    },
    {
        'NAME': (
            'django.contrib.auth.password_validation.MinimumLengthValidator'
        )
    },
    {
        'NAME': (
            'django.contrib.auth.password_validation.CommonPasswordValidator'
        )
    },
    {
        'NAME': (
            'django.contrib.auth.password_validation.NumericPasswordValidator'
        )
    },
]

LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Secret partage avec l'application Next.js (frontend/.env,
# BETTER_AUTH_SECRET) : necessaire pour verifier la signature HMAC du
# cookie de session Better Auth cote Django (accounts/authentication.py,
# section 3.2 de la spec). Doit etre exactement la meme valeur des deux
# cotes ; contrairement a DJANGO_SECRET_KEY, aucun garde-fou de demarrage
# ne bloque son absence ici, car un Django sans cette valeur degrade
# simplement vers le mode anonyme (aucune session ne pourra jamais etre
# validee) plutot que de presenter un risque de securite.
BETTER_AUTH_SECRET = os.environ.get('BETTER_AUTH_SECRET')

# URL publique de l'application Next.js/Better Auth (ex. https://pdfly.app) :
# sert uniquement a determiner si le cookie de session porte le prefixe
# "__Secure-" (accounts/authentication.py), exactement comme Better Auth
# le decide lui-meme cote Next.js (frontend/node_modules/better-auth/dist/
# cookies/index.mjs - base sur le protocole de BETTER_AUTH_URL, jamais sur
# DJANGO_DEBUG). Deriver ce choix de DJANGO_DEBUG seul serait fragile : les
# deux ne coincident que par convention (DEBUG=false en production, ou le
# trafic est suppose HTTPS), pas par construction - un environnement avec
# DJANGO_DEBUG=false mais BETTER_AUTH_URL en http:// (constate en test reel,
# smoke-test MEP du 2026-08-14, sans TLS local) desynchronise les deux
# cotes : Better Auth emet un cookie sans prefixe, Django cherchait un
# cookie prefixe, la session semblait alors invalide et tous les endpoints
# /api/admin/* repondaient 403 malgre un role correct.
BETTER_AUTH_URL = os.environ.get('BETTER_AUTH_URL', '')

# DRF
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'accounts.authentication.BetterAuthSessionAuthentication',
    ],
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        # AnonRateThrottle ne limite jamais les requetes authentifiees
        # (il se neutralise lui-meme si request.user est authentifie) :
        # sans UserRateThrottle, les endpoints /api/admin/* (Phase 11ter,
        # tous authentifies) n'auraient eu absolument aucune limitation
        # de debit, une session compromise ou un client en boucle
        # pouvant les solliciter sans aucune contrainte.
        'rest_framework.throttling.UserRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '1000/day',
        'user': '300/hour',
        'upload': '50/hour',
    },
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
}

# CORS
if DEBUG:
    CORS_ALLOW_ALL_ORIGINS = True
else:
    CORS_ALLOWED_ORIGINS = os.environ.get(
        'CORS_ALLOWED_ORIGINS',
        'http://localhost:5173'
    ).split(',')

CORS_ALLOW_HEADERS = [
    'accept',
    'accept-encoding',
    'authorization',
    'content-type',
    'dnt',
    'origin',
    'user-agent',
    'x-csrftoken',
    'x-requested-with',
]

# Cache : backend Redis partage entre tous les processus/workers Gunicorn.
# Le cache en memoire locale par defaut de Django (LocMemCache) est propre a
# chaque processus : avec plusieurs workers Gunicorn, chacun aurait son
# propre compteur de throttling DRF, multipliant de fait la limite reelle
# par le nombre de workers. Redis (deja present dans la stack pour Celery)
# elimine ce probleme en centralisant le compteur.
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': os.environ.get('REDIS_URL', 'redis://localhost:6379/0'),
    }
}

# Celery
CELERY_BROKER_URL = os.environ.get('REDIS_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = 'django-db'
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'UTC'
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'
CELERY_BEAT_SCHEDULE = {
    'purge-expired-operations': {
        'task': 'core.tasks.purge_expired_operations',
        'schedule': 60.0 * 5,
    },
}
_timeout = int(os.environ.get('PDFLY_PROCESSING_TIMEOUT', '120'))
CELERY_TASK_SOFT_TIME_LIMIT = _timeout
CELERY_TASK_TIME_LIMIT = _timeout + 30

# File upload limits
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 25

# PDFly settings
PDFLY_TEMP_ROOT = os.environ.get('PDFLY_TEMP_ROOT', '/tmp/pdfly')
PDFLY_MAX_FILES = int(os.environ.get('PDFLY_MAX_FILES', '20'))
PDFLY_MAX_FILE_SIZE = int(
    os.environ.get('PDFLY_MAX_FILE_SIZE', str(50 * 1024 * 1024))
)
PDFLY_MAX_TOTAL_SIZE = int(
    os.environ.get('PDFLY_MAX_TOTAL_SIZE', str(200 * 1024 * 1024))
)
PDFLY_SESSION_EXPIRY_MINUTES = int(
    os.environ.get('PDFLY_SESSION_EXPIRY_MINUTES', '30')
)
PDFLY_MAX_PAGES = int(os.environ.get('PDFLY_MAX_PAGES', '500'))

# Quotas Free/Pro (spec section 15.1, accounts/quota.py) : palier Free
# par defaut (anonyme y compris - un compte anonyme n'a de toute facon
# jamais plus de droits qu'un compte Free, cf. Phase 12 qui reserve deja
# le telechargement aux comptes connectes). PDFLY_MAX_FILE_SIZE ci-dessus
# reste la valeur plancher historique utilisee quand aucune requete
# authentifiee n'est disponible (ex. taches Celery, tests directs).
PDFLY_FREE_MONTHLY_OPERATIONS = int(
    os.environ.get('PDFLY_FREE_MONTHLY_OPERATIONS', '10')
)
PDFLY_FREE_MAX_FILE_SIZE = int(
    os.environ.get('PDFLY_FREE_MAX_FILE_SIZE', str(20 * 1024 * 1024))
)
PDFLY_PRO_MAX_FILE_SIZE = int(
    os.environ.get('PDFLY_PRO_MAX_FILE_SIZE', str(50 * 1024 * 1024))
)

# PostHog (analytics produit, spec 2.13) : client cote serveur
# (core/posthog_client.py), utilise notamment par les hooks Celery
# centralises (core/signals.py) pour operation_started/
# operation_completed. Absence de cle -> client desactive (no-op),
# jamais d'erreur de traitement a cause d'analytics manquants.
POSTHOG_PROJECT_API_KEY = os.environ.get('POSTHOG_PROJECT_API_KEY')
POSTHOG_HOST = os.environ.get('POSTHOG_HOST', 'https://eu.i.posthog.com')
# Cle personnelle (prefixe phx_, portee lecture "Insight" suffisante) :
# distincte de POSTHOG_PROJECT_API_KEY (ecriture), utilisee uniquement
# par les endpoints /api/admin/analytics/* (section 7.10,
# accounts/posthog_query.py) pour interroger l'API de requete PostHog.
POSTHOG_PERSONAL_API_KEY = os.environ.get('POSTHOG_PERSONAL_API_KEY')

# Resend (core/email_client.py) : envoi du lien de telechargement par
# email lorsqu'une operation anonyme est rattachee a un compte apres
# connexion (core/views.py, OperationClaimView). Meme fournisseur que
# cote Next.js (frontend/src/lib/auth.ts, verification/reinitialisation
# de mot de passe), mais cle et expediteur configures independamment ici
# car Django ne dispose pas du SDK JS - un simple appel HTTP reproduit
# le meme comportement (core/email_client.py). Absence de cle -> aucun
# envoi, sans erreur (meme logique que POSTHOG_PROJECT_API_KEY).
RESEND_API_KEY = os.environ.get('RESEND_API_KEY')
EMAIL_FROM = os.environ.get('EMAIL_FROM', 'PDFly <no-reply@pdfly.app>')

# Origine publique du frontend Next.js, utilisee uniquement pour
# construire le lien de telechargement inclus dans l'email ci-dessus
# (ex. https://pdfly.app/merge?operation=<uuid>) - jamais pour du
# routage ou de la validation, ALLOWED_HOSTS/CORS_ALLOWED_ORIGINS s'en
# chargent deja independamment.
FRONTEND_URL = os.environ.get('FRONTEND_URL', 'http://localhost:3000')
