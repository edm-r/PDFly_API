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

# Emplacement du fichier SQLite configurable (DJANGO_DB_PATH) : en
# production, ce fichier doit vivre sur un volume persistant distinct du
# code de l'application (contrairement au bind-mount de developpement
# ou BASE_DIR suffit), pour survivre a un remplacement d'image sans
# perdre les metadonnees d'operation.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': os.environ.get('DJANGO_DB_PATH', str(BASE_DIR / 'db.sqlite3')),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# DRF
REST_FRAMEWORK = {
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '1000/day',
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
