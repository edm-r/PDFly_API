import os
import shutil
from django.conf import settings
from rest_framework.response import Response
from rest_framework import status


def check_download_authorized(request, operation):
    """
    Verifie qu'un telechargement peut avoir lieu (spec : le traitement PDF
    reste accessible anonymement, mais le telechargement du resultat
    requiert desormais une session valide - le lien est alors envoye par
    email plutot que telecharge directement, voir core.views.
    OperationClaimView). Retourne une Response d'erreur si le
    telechargement doit etre refuse, sinon None.

    Un utilisateur anonyme (`request.user` reste `AnonymousUser`, jamais
    `None`, cf. BetterAuthSessionAuthentication) recoit toujours un 401 :
    c'est ce signal precis que le frontend intercepte pour ouvrir la
    pop-up de connexion plutot que d'afficher une erreur generique.
    """
    if not request.user or not request.user.is_authenticated:
        return Response(
            {
                'error': 'Authentification requise pour telecharger.',
                'code': 'auth_required',
            },
            status=status.HTTP_401_UNAUTHORIZED,
        )

    if operation.user_id and operation.user_id != request.user.pk:
        return Response(
            {'error': 'Cette operation appartient a un autre compte.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    if operation.user_id is None:
        # Filet de securite : l'utilisateur est deja connecte mais
        # l'operation n'a jamais ete rattachee (ex. lien ouvert
        # directement, sans passer par la pop-up de connexion et
        # OperationClaimView) - rattachement silencieux, sans email
        # (le flux normal via OperationClaimView s'en charge deja).
        operation.user = request.user
        operation.save(update_fields=['user'])

    return None


def validate_pdf_file(file, max_size=None):
    # max_size explicite (accounts.quota.get_max_file_size, palier
    # Free/Pro de l'auteur de la requete) plutot que systematiquement le
    # reglage global : ce dernier ne reste utilise en repli que la ou
    # aucune requete authentifiable n'existe (taches internes, tests
    # appelant cette fonction directement).
    if max_size is None:
        max_size = getattr(settings, 'PDFLY_MAX_FILE_SIZE', 50 * 1024 * 1024)
    if file.size > max_size:
        max_mb = max_size // (1024 * 1024)
        raise ValueError(
            f'Le fichier depasse la taille maximale autorisee ({max_mb} Mo).'
        )

    file.seek(0)
    header = file.read(2048)
    file.seek(0)

    try:
        import magic
        mime = magic.from_buffer(header, mime=True)
    except ImportError:
        # libmagic non disponible : fallback sur la signature des octets PDF
        mime = 'application/pdf' if header.startswith(b'%PDF') else 'unknown'

    if mime != 'application/pdf':
        raise ValueError(
            f"Le fichier \"{file.name}\" n'est pas un PDF valide."
        )


def validate_upload_batch(
    files, existing_count=0, existing_size=0, max_file_size=None
):
    """Valide le lot d'uploads (nombre, taille cumulee, type MIME reel).
    `max_file_size` : voir validate_pdf_file - propage le palier
    Free/Pro de l'auteur de la requete a chaque fichier du lot."""
    if not files:
        raise ValueError('Aucun fichier fourni.')

    max_files = getattr(settings, 'PDFLY_MAX_FILES', 20)
    if existing_count + len(files) > max_files:
        raise ValueError(
            f'Le nombre de fichiers depasse la limite autorisee '
            f'({max_files} fichiers maximum).'
        )

    max_total = getattr(settings, 'PDFLY_MAX_TOTAL_SIZE', 200 * 1024 * 1024)
    if existing_size + sum(f.size for f in files) > max_total:
        max_mb = max_total // (1024 * 1024)
        raise ValueError(
            f'La taille totale des fichiers depasse {max_mb} Mo.'
        )

    for f in files:
        validate_pdf_file(f, max_size=max_file_size)


def persist_input_files(
    operation, files, start_index=0, reject_encrypted=True
):
    """
    Ecrit les fichiers dans l'espace de travail de l'operation, cree les
    InputFile correspondants et genere les vignettes.
    Leve ValueError si un fichier est protege par mot de passe et que
    reject_encrypted est vrai. Le module protection/deverrouillage est le
    seul a devoir passer reject_encrypted=False (action deverrouiller),
    puisqu'il a justement besoin d'accepter un fichier chiffre en entree.
    """
    from .models import InputFile

    work_dir = ensure_operation_dir(operation.id)
    inputs_dir = os.path.join(work_dir, 'inputs')
    thumbs_dir = os.path.join(work_dir, 'thumbnails')

    created = []
    for offset, file in enumerate(files):
        idx = start_index + offset
        file_path = os.path.join(inputs_dir, f'input_{idx}_{file.name}')

        with open(file_path, 'wb') as dest:
            for chunk in file.chunks():
                dest.write(chunk)

        if reject_encrypted and check_pdf_encrypted(file_path):
            raise ValueError(
                f'Le fichier "{file.name}" est protege par un mot de passe. '
                f'Veuillez fournir un fichier deverrouille.'
            )

        input_file = InputFile.objects.create(
            operation=operation,
            original_filename=file.name,
            storage_path=file_path,
            order_index=idx,
            page_count=get_pdf_page_count(file_path),
        )
        created.append(input_file)

        generate_thumbnail(
            file_path, os.path.join(thumbs_dir, f'thumb_{input_file.id}.jpg')
        )

    return created


def enforce_page_limit(total_pages, max_pages=None):
    """
    Leve ValueError si total_pages depasse la limite configuree
    (PDFLY_MAX_PAGES, defaut 500). Protection generique contre le
    traitement de documents ou de lots de documents pathologiquement
    volumineux (deni de service par epuisement CPU/memoire), a appeler
    par chaque tache avant d'entamer un traitement couteux (rendu,
    compression, OCR...), pas seulement pour le module fusion qui
    disposait deja de ce garde-fou.
    """
    max_pages = max_pages if max_pages is not None else getattr(
        settings, 'PDFLY_MAX_PAGES', 500
    )
    if total_pages > max_pages:
        raise ValueError(
            f'Le nombre total de pages depasse la limite autorisee '
            f'({max_pages} pages maximum).'
        )


def get_operation_dir(operation_id):
    temp_root = getattr(settings, 'PDFLY_TEMP_ROOT', '/tmp/pdfly')
    return os.path.join(temp_root, str(operation_id))


def ensure_operation_dir(operation_id):
    path = get_operation_dir(operation_id)
    os.makedirs(path, exist_ok=True)
    inputs_dir = os.path.join(path, 'inputs')
    thumbs_dir = os.path.join(path, 'thumbnails')
    os.makedirs(inputs_dir, exist_ok=True)
    os.makedirs(thumbs_dir, exist_ok=True)
    return path


def purge_operation_files(operation_id):
    path = get_operation_dir(operation_id)
    if os.path.exists(path):
        shutil.rmtree(path, ignore_errors=True)


def generate_thumbnail(pdf_path, output_path, size=(280, 396)):
    try:
        from pdf2image import convert_from_path
        pages = convert_from_path(
            pdf_path, first_page=1, last_page=1, size=size
        )
        if pages:
            pages[0].save(output_path, 'JPEG', quality=85)
            return True
    except Exception:
        pass
    return False


def get_pdf_page_count(pdf_path):
    try:
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        if reader.is_encrypted:
            return None
        return len(reader.pages)
    except Exception:
        return None


def check_pdf_encrypted(pdf_path):
    try:
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        return reader.is_encrypted
    except Exception:
        return False


# Dimensions en points PDF (1/72 pouce).
PAGE_FORMAT_SIZES = {
    'a4': (595.0, 842.0),
    'letter': (612.0, 792.0),
}


def normalize_page_to_size(page, target_width, target_height):
    """
    Retourne une nouvelle page aux dimensions cibles exactes. Le contenu
    de la page source est mis a l'echelle en preservant ses proportions
    (jamais de deformation), puis centre sur la page cible : des marges
    blanches completent l'espace restant si le ratio largeur/hauteur de
    la page source differe du ratio cible, plutot que d'etirer le
    contenu de facon disproportionnee (ce que ferait un simple
    page.scale_to(width, height)).
    """
    from pypdf import PageObject, Transformation

    source_width = float(page.mediabox.width)
    source_height = float(page.mediabox.height)

    if source_width <= 0 or source_height <= 0:
        return page

    scale = min(target_width / source_width, target_height / source_height)
    tx = (target_width - source_width * scale) / 2
    ty = (target_height - source_height * scale) / 2

    blank = PageObject.create_blank_page(
        width=target_width, height=target_height
    )
    transformation = Transformation().scale(scale, scale).translate(tx, ty)
    blank.merge_transformed_page(page, transformation)
    return blank


GHOSTSCRIPT_PROFILES = {
    'low': '/printer',
    'balanced': '/ebook',
    'maximum': '/screen',
}


def compress_with_ghostscript(input_path, output_path, level, timeout):
    """
    Compresse un PDF via Ghostscript en re-encodant/sous-echantillonnant
    les images embarquees. Leve RuntimeError si Ghostscript est absent ou
    si le sous-processus echoue.
    """
    import subprocess

    gs_bin = shutil.which('gs')
    if not gs_bin:
        raise RuntimeError(
            'Ghostscript est requis pour la compression. Installez-le avec : '
            'apt-get install ghostscript (Linux) ou brew install ghostscript '
            '(macOS).'
        )

    profile = GHOSTSCRIPT_PROFILES.get(level, '/ebook')
    cmd = [
        gs_bin,
        '-sDEVICE=pdfwrite',
        '-dCompatibilityLevel=1.4',
        f'-dPDFSETTINGS={profile}',
        '-dNOPAUSE',
        '-dQUIET',
        '-dBATCH',
        '-dSAFER',
        f'-sOutputFile={output_path}',
        input_path,
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            'La compression a depasse le delai maximal autorise.'
        )

    if result.returncode != 0 or not os.path.exists(output_path):
        stderr = result.stderr.decode('utf-8', errors='ignore')[:300]
        raise RuntimeError(f'La compression a echoue : {stderr}')


def compress_lossless(input_path, output_path):
    """Optimise la structure du PDF sans re-encoder les images (pikepdf)."""
    import pikepdf

    with pikepdf.open(input_path) as pdf:
        pdf.save(output_path)


def read_pdf_page_count(pdf_path):
    from pypdf import PdfReader
    return len(PdfReader(pdf_path).pages)
