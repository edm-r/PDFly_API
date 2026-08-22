import base64
import glob
import hashlib
import hmac
import io
import os
import urllib.parse
import uuid
import pytest
from django.core.cache import cache

# Secret partage par les tests qui simulent un utilisateur Better Auth
# reellement connecte (voir make_authenticated_client ci-dessous) -
# distinct de tout secret reel, jamais utilise hors des tests.
BETTER_AUTH_TEST_SECRET = 'test-secret-for-authenticated-client-fixture'


def sign_session_token(token, secret=BETTER_AUTH_TEST_SECRET):
    """Reproduit la signature Better Auth (accounts/authentication.py,
    _verify_and_extract_token) pour fabriquer un cookie de session valide
    en test, sans dependre d'un vrai serveur Next.js."""
    signature = base64.b64encode(
        hmac.new(
            secret.encode('utf-8'), token.encode('utf-8'), hashlib.sha256
        ).digest()
    ).decode('ascii')
    return urllib.parse.quote(f'{token}.{signature}')


def make_authenticated_client(role='user', email=None):
    """
    Cree un client de test authentifie comme un vrai utilisateur Better
    Auth (ligne BetterAuthUser + BetterAuthSession + cookie de session
    signe), reutilisable par tous les modules pour tester un
    comportement qui distingue anonyme/connecte (ex.
    core.utils.check_download_authorized, appele par les 8 vues de
    telechargement). Necessite que le test appelant declare le fixture
    `better_auth_secret` ci-dessous (positionne settings.BETTER_AUTH_SECRET
    sur la meme valeur que sign_session_token).
    """
    from datetime import timedelta
    from django.test import Client
    from django.utils import timezone

    from accounts.authentication import _cookie_name
    from accounts.models import BetterAuthSession, BetterAuthUser

    now = timezone.now()
    user = BetterAuthUser.objects.create(
        id=str(uuid.uuid4()),
        name='Test User',
        email=email or f'{uuid.uuid4()}@example.com',
        email_verified=True,
        created_at=now,
        updated_at=now,
        role=role,
    )
    token = str(uuid.uuid4())
    BetterAuthSession.objects.create(
        id=str(uuid.uuid4()),
        token=token,
        expires_at=now + timedelta(days=1),
        created_at=now,
        updated_at=now,
        user=user,
    )
    client = Client()
    client.cookies[_cookie_name()] = sign_session_token(token)
    return client, user


@pytest.fixture
def better_auth_secret(settings):
    """A declarer explicitement (pas autouse) par les tests utilisant
    make_authenticated_client : positionner BETTER_AUTH_SECRET/DEBUG
    globalement pour toute la suite serait une portee plus large que
    necessaire."""
    settings.BETTER_AUTH_SECRET = BETTER_AUTH_TEST_SECRET
    settings.DEBUG = True


@pytest.fixture(scope='session')
def django_db_setup(django_db_setup, django_db_blocker):
    """
    Les tables Better Auth ("user", "session", "account", "verification")
    n'apparaissent jamais dans les migrations Django (accounts/models.py,
    managed = False : elles appartiennent a un systeme distinct, gere
    cote Next.js par frontend/src/lib/auth.ts) - la base de test
    ephemere que pytest-django cree via `migrate` ne les contient donc
    pas par defaut. Sans cette etape, tout test creant une
    BetterAuthUser/BetterAuthSession (accounts/tests/) echouerait avec
    "relation user does not exist". Execute directement le SQL genere
    par `npx @better-auth/cli generate` (frontend/better-auth_migrations/),
    en miroir exact de ce qu'une vraie base recoit via
    `npx @better-auth/cli migrate`, plutot que de redefinir ce schema une
    seconde fois a la main ici (risque de divergence).

    Ne bloque pas Operation.user (core/models.py) : ce champ est
    volontairement db_constraint=False (voir son commentaire), donc les
    migrations Django elles-memes n'ont jamais depende de l'existence de
    ces tables - seuls les nouveaux tests d'authentification/permissions
    (accounts/tests/) en ont besoin.
    """
    migrations_dir = os.path.join(
        os.path.dirname(__file__), '..', 'frontend', 'better-auth_migrations'
    )
    sql_files = sorted(glob.glob(os.path.join(migrations_dir, '*.sql')))
    if sql_files:
        from django.db import connection

        with django_db_blocker.unblock():
            with connection.cursor() as cursor:
                for path in sql_files:
                    with open(path) as f:
                        cursor.execute(f.read())


@pytest.fixture(autouse=True)
def clear_throttle_cache():
    """Evite que le rate limiting (DRF AnonRateThrottle) ne s'accumule
    entre les tests, qui partagent le meme processus et donc le meme
    cache en memoire."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def isolated_temp_root(settings, tmp_path):
    """
    Redirige PDFLY_TEMP_ROOT vers un repertoire temporaire propre a
    chaque test, plutot que /tmp/pdfly reellement utilise par
    l'application en cours d'usage. Les fichiers ecrits sur disque
    pendant un test ne beneficient pas du rollback de transaction
    Django ; sans cette isolation, des repertoires de test finiraient
    melanges avec ceux de vraies operations utilisateur.
    """
    settings.PDFLY_TEMP_ROOT = str(tmp_path / 'pdfly_test')


def make_pdf_bytes(text='Test content', pagesize=(595, 842)):
    """Genere un PDF minimal en memoire, avec une seule page de texte."""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=pagesize)
    c.setFont('Helvetica', 16)
    c.drawString(72, pagesize[1] - 100, text)
    c.save()
    buf.seek(0)
    return buf.read()


def make_multi_page_pdf_bytes(page_texts, pagesize=(595, 842)):
    """Genere un PDF multi-page en memoire, une ligne de texte par page."""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=pagesize)
    for text in page_texts:
        c.setFont('Helvetica', 16)
        c.drawString(72, pagesize[1] - 100, text)
        c.showPage()
    c.save()
    buf.seek(0)
    return buf.read()


def make_png_bytes(size=(100, 100), color=(255, 0, 0, 255)):
    """Genere une image PNG minimale en memoire (pour les tests de
    filigrane image)."""
    from PIL import Image

    buf = io.BytesIO()
    img = Image.new('RGBA', size, color)
    img.save(buf, format='PNG')
    buf.seek(0)
    return buf.read()


def make_jbig2_pdf_bytes(page_texts, page_size=(200, 300)):
    """
    Genere un PDF multi-page reel dont chaque page est une image bilevel
    encodee en JBIG2 avec un dictionnaire de symboles partage entre les
    pages (via le binaire jbig2enc), pour tester la detection et le
    reencodage JBIG2 (module compress.jbig2) sans dependre de fichiers
    externes. Necessite jbig2enc installe sur la machine de test
    (brew install jbig2enc) ; les tests l'utilisant doivent etre ignores
    (pytest.mark.skipif) si le binaire est absent.
    """
    import os
    import subprocess
    import tempfile
    from PIL import Image, ImageDraw
    from pikepdf import Pdf, Stream, Dictionary, Name, Page as PikePage

    with tempfile.TemporaryDirectory() as tmp_dir:
        raster_paths = []
        for i, text in enumerate(page_texts):
            img = Image.new('1', page_size, color=1)
            draw = ImageDraw.Draw(img)
            draw.text((10, 10 + (i % 3) * 20), text, fill=0)
            path = os.path.join(tmp_dir, f'page_{i}.png')
            img.save(path)
            raster_paths.append(path)

        basename = os.path.join(tmp_dir, 'encoded')
        subprocess.run(
            ['jbig2', '-s', '-p', '-b', basename] + raster_paths,
            capture_output=True, check=True,
        )

        with open(f'{basename}.sym', 'rb') as f:
            globals_data = f.read()

        page_files = sorted(
            p for p in os.listdir(tmp_dir)
            if p.startswith('encoded.') and not p.endswith('.sym')
        )

        pdf = Pdf.new()
        globals_stream = Stream(pdf, globals_data)
        w, h = page_size

        for pf in page_files:
            with open(os.path.join(tmp_dir, pf), 'rb') as f:
                img_data = f.read()
            img_stream = Stream(
                pdf, img_data,
                Type=Name.XObject, Subtype=Name.Image,
                Width=w, Height=h,
                ColorSpace=Name.DeviceGray, BitsPerComponent=1,
                Filter=Name.JBIG2Decode,
                DecodeParms=Dictionary(JBIG2Globals=globals_stream),
            )
            content = f'q {w} 0 0 {h} 0 0 cm /Im0 Do Q'.encode()
            content_stream = Stream(pdf, content)
            page_dict = Dictionary(
                Type=Name.Page,
                MediaBox=[0, 0, w, h],
                Resources=Dictionary(XObject=Dictionary(Im0=img_stream)),
                Contents=content_stream,
            )
            pdf.pages.append(PikePage(pdf.make_indirect(page_dict)))

        buf = io.BytesIO()
        pdf.save(buf)
        pdf.close()
        buf.seek(0)
        return buf.read()


def make_jbig2_pdf_bytes_independent(page_texts, page_size=(200, 300)):
    """
    Genere un PDF multi-page reel dont chaque page est une image bilevel
    encodee en JBIG2 independamment des autres (encodage generique par
    page, sans dictionnaire de symboles partage), pour modeliser le cas
    "naif" qu'un outil de scan basique produit reellement et que le
    sous-module compress.jbig2 est concu pour ameliorer. A la difference
    de make_jbig2_pdf_bytes (qui encode deja toutes les pages ensemble
    avec un dictionnaire partage, ne laissant rien a optimiser), ce
    fixture permet de verifier un gain de compression reel lorsque les
    pages partagent du contenu repete (texte identique). Necessite
    jbig2enc installe sur la machine de test.
    """
    import os
    import subprocess
    import tempfile
    from PIL import Image, ImageDraw
    from pikepdf import Pdf, Stream, Dictionary, Name, Page as PikePage

    with tempfile.TemporaryDirectory() as tmp_dir:
        pdf = Pdf.new()
        w, h = page_size

        for i, text in enumerate(page_texts):
            img = Image.new('1', page_size, color=1)
            draw = ImageDraw.Draw(img)
            draw.text((10, 10), text, fill=0)
            raster_path = os.path.join(tmp_dir, f'page_{i}.png')
            img.save(raster_path)

            result = subprocess.run(
                ['jbig2', '-p', raster_path],
                capture_output=True, check=True,
            )
            img_stream = Stream(
                pdf, result.stdout,
                Type=Name.XObject, Subtype=Name.Image,
                Width=w, Height=h,
                ColorSpace=Name.DeviceGray, BitsPerComponent=1,
                Filter=Name.JBIG2Decode,
            )
            content = f'q {w} 0 0 {h} 0 0 cm /Im0 Do Q'.encode()
            content_stream = Stream(pdf, content)
            page_dict = Dictionary(
                Type=Name.Page,
                MediaBox=[0, 0, w, h],
                Resources=Dictionary(XObject=Dictionary(Im0=img_stream)),
                Contents=content_stream,
            )
            pdf.pages.append(PikePage(pdf.make_indirect(page_dict)))

        buf = io.BytesIO()
        pdf.save(buf)
        pdf.close()
        buf.seek(0)
        return buf.read()


def make_encrypted_pdf_bytes(password='secret', text='Protected content'):
    """Genere un PDF chiffre en memoire (utilise par les modules protect/
    autres pour tester le rejet ou l'acceptation de fichiers proteges)."""
    from pypdf import PdfReader, PdfWriter

    pdf_bytes = make_pdf_bytes(text)
    reader = PdfReader(io.BytesIO(pdf_bytes))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(user_password=password, algorithm='AES-256')

    out = io.BytesIO()
    writer.write(out)
    out.seek(0)
    return out.read()
