"""
Sous-module de recompression optimisee des scans encodes en JBIG2 (voir
docs/spec-technique-PDFly.md, section 2.3.1).

Les documents scannes en noir et blanc (livres, formulaires, archives)
utilisent frequemment l'encodage JBIG2, qui extrait un dictionnaire de
symboles (formes de caracteres) partage entre les pages du document :
chaque page ne reference que des symboles deja connus plutot que de
reencoder ses pixels integralement. Ghostscript ne sait pas reecrire du
JBIG2 en sortie ; toute page de ce type repassant par le pipeline de
compression standard est decodee puis reencodee dans un format bien
moins efficace, ce qui peut faire grossir le fichier au lieu de le
reduire (neutralise par le garde-fou anti-inflation de compress/tasks.py,
mais revient alors a ne pas compresser le document du tout).

Ce module reencode les pages dont l'image dominante est du JBIG2 en les
regroupant dans un seul appel a l'encodeur jbig2enc, condition necessaire
pour reconstituer un dictionnaire de symboles partage et obtenir un gain
de compression reel. Les autres pages du document ne sont pas modifiees
par ce module.
"""
import os
import shutil
import subprocess
import tempfile

JBIG2_TRIGGER_THRESHOLD = 0.5
# L'encodeur jbig2enc en mode symboles (-s) scale nettement pire que
# lineairement avec le nombre de pages traitees ensemble (le dictionnaire
# de symboles partage grossit et chaque nouvelle page doit etre comparee
# a un dictionnaire de plus en plus grand) : au dela de ce nombre de
# pages, le sous-module n'est pas tente, le pipeline standard prenant le
# relais pour rester dans un temps de traitement raisonnable.
JBIG2_MAX_PAGES = 200


def is_jbig2enc_available():
    return shutil.which('jbig2') is not None


def get_dominant_image_filter(page):
    """Retourne le filtre (str, ex. '/JBIG2Decode') de l'image la plus
    grande en pixels presente sur la page, ou None si la page ne
    contient aucune image."""
    resources = page.get('/Resources', {})
    xobjects = resources.get('/XObject', {})
    dominant_filter = None
    dominant_area = 0
    for ref in xobjects.values():
        obj = ref.get_object()
        if obj.get('/Subtype') != '/Image':
            continue
        area = int(obj.get('/Width', 0)) * int(obj.get('/Height', 0))
        if area > dominant_area:
            dominant_area = area
            dominant_filter = str(obj.get('/Filter'))
    return dominant_filter


def _dominant_image_width(page):
    resources = page.get('/Resources', {})
    xobjects = resources.get('/XObject', {})
    dominant = None
    dominant_area = 0
    for ref in xobjects.values():
        obj = ref.get_object()
        if obj.get('/Subtype') != '/Image':
            continue
        area = int(obj.get('/Width', 0)) * int(obj.get('/Height', 0))
        if area > dominant_area:
            dominant_area = area
            dominant = obj
    return int(dominant.get('/Width', 0)) if dominant is not None else None


def detect_jbig2_pages(pdf_path):
    """Retourne la liste des index de page (0-based) dont l'image
    dominante est encodee en JBIG2."""
    from pypdf import PdfReader

    reader = PdfReader(pdf_path)
    return [
        i for i, page in enumerate(reader.pages)
        if get_dominant_image_filter(page) == '/JBIG2Decode'
    ]


def should_attempt_jbig2_reencoding(
    jbig2_page_indices, total_pages,
    threshold=JBIG2_TRIGGER_THRESHOLD, max_pages=JBIG2_MAX_PAGES,
):
    if total_pages == 0:
        return False
    if len(jbig2_page_indices) > max_pages:
        return False
    return (len(jbig2_page_indices) / total_pages) >= threshold


def _dpi_for_page(page):
    """Calcule la resolution effective (DPI) de l'image dominante d'une
    page, pour rasteriser au plus pres de la resolution source plutot
    qu'a une valeur arbitraire."""
    width_px = _dominant_image_width(page)
    page_width_pt = float(page.mediabox.width)
    if not width_px or page_width_pt <= 0:
        return 300
    return max(72, round(width_px / (page_width_pt / 72)))


RASTER_CHUNK_SIZE = 150


def _group_runs(page_indices, dpis):
    """Regroupe les positions (dans page_indices) de pages consecutives
    partageant le meme dpi, pour minimiser le nombre d'appels a
    convert_from_path (un appel par page individuelle est environ 6 fois
    plus lent qu'un appel groupe sur une plage de pages)."""
    runs = []
    current = [0]
    for pos in range(1, len(page_indices)):
        same_dpi = dpis[pos] == dpis[current[0]]
        consecutive = page_indices[pos] == page_indices[pos - 1] + 1
        if same_dpi and consecutive:
            current.append(pos)
        else:
            runs.append(current)
            current = [pos]
    runs.append(current)
    return runs


def _rasterize_pages_to_bilevel_pngs(input_path, page_indices, tmp_dir):
    """
    Rasterise les pages indiquees en images bilevel (PNG 1 bit), en
    regroupant les pages consecutives de meme resolution par lots d'au
    plus RASTER_CHUNK_SIZE (un appel en memoire par lot est nettement
    plus rapide qu'un appel par page, tout en bornant la memoire
    utilisee simultanement). Retourne la liste des chemins de fichiers
    generes, dans le meme ordre que page_indices, ainsi que les
    dimensions (largeur_px, hauteur_px, largeur_pt, hauteur_pt) de
    chaque page.
    """
    from pdf2image import convert_from_path
    from pypdf import PdfReader

    reader = PdfReader(input_path)
    dpis = [_dpi_for_page(reader.pages[idx]) for idx in page_indices]
    runs = _group_runs(page_indices, dpis)

    raster_paths = [None] * len(page_indices)
    page_dims = [None] * len(page_indices)

    for run in runs:
        run_dpi = dpis[run[0]]
        for chunk_start in range(0, len(run), RASTER_CHUNK_SIZE):
            chunk = run[chunk_start:chunk_start + RASTER_CHUNK_SIZE]
            first_idx = page_indices[chunk[0]]
            last_idx = page_indices[chunk[-1]]
            images = convert_from_path(
                input_path, first_page=first_idx + 1,
                last_page=last_idx + 1, dpi=run_dpi, grayscale=True,
            )
            for offset, pos in enumerate(chunk):
                idx = page_indices[pos]
                page = reader.pages[idx]
                img = images[offset].point(
                    lambda x: 0 if x < 128 else 255, mode='1'
                )
                raster_path = os.path.join(tmp_dir, f'page_{idx:05d}.png')
                img.save(raster_path)
                raster_paths[pos] = raster_path
                page_dims[pos] = (
                    img.size[0], img.size[1],
                    float(page.mediabox.width), float(page.mediabox.height),
                )

    return raster_paths, page_dims


def reencode_jbig2_pages(input_path, output_path, page_indices, timeout=120):
    """
    Reencode les pages indiquees (liste d'index 0-based) d'un document
    PDF en regroupant leur image dominante dans un seul appel jbig2enc,
    afin de partager un dictionnaire de symboles entre elles. Les autres
    pages du document sont recopiees telles quelles. Leve RuntimeError si
    jbig2enc est absent ou echoue, ValueError si aucune page n'est
    fournie.
    """
    jbig2_bin = shutil.which('jbig2')
    if not jbig2_bin:
        raise RuntimeError(
            "jbig2enc est requis pour la recompression optimisee des "
            "scans JBIG2. Installez-le avec : brew install jbig2enc "
            "(macOS) ou compilez-le depuis les sources (paquet non "
            "disponible sous Debian/Ubuntu)."
        )

    if not page_indices:
        raise ValueError('Aucune page a reencoder.')

    from pikepdf import Pdf, Stream, Dictionary, Name, Page

    with tempfile.TemporaryDirectory() as raw_tmp_dir:
        # jbig2enc (leptonica) echoue a ouvrir les fichiers dont le chemin
        # traverse un lien symbolique (le cas de /tmp sur macOS, qui
        # pointe vers /private/tmp) : resoudre le chemin reel evite ce
        # probleme plutot que de le laisser echouer silencieusement.
        tmp_dir = os.path.realpath(raw_tmp_dir)

        raster_paths, page_dims = _rasterize_pages_to_bilevel_pngs(
            input_path, page_indices, tmp_dir
        )

        basename = os.path.join(tmp_dir, 'encoded')
        cmd = [jbig2_bin, '-s', '-p', '-b', basename] + raster_paths
        try:
            result = subprocess.run(
                cmd, capture_output=True, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                'La recompression JBIG2 a depasse le delai maximal '
                'autorise.'
            )
        if result.returncode != 0:
            stderr = result.stderr.decode('utf-8', errors='ignore')[:300]
            raise RuntimeError(f'La recompression JBIG2 a echoue : {stderr}')

        globals_path = f'{basename}.sym'
        if not os.path.exists(globals_path):
            raise RuntimeError(
                "La recompression JBIG2 n'a produit aucun resultat "
                'exploitable.'
            )
        with open(globals_path, 'rb') as f:
            globals_data = f.read()

        base_name_only = os.path.basename(basename)
        page_data_files = sorted(
            p for p in os.listdir(tmp_dir)
            if p.startswith(base_name_only + '.') and not p.endswith('.sym')
        )
        if len(page_data_files) != len(page_indices):
            raise RuntimeError(
                'Nombre de pages reencodees incoherent avec la demande.'
            )

        pdf = Pdf.open(input_path)
        globals_stream = Stream(pdf, globals_data)

        for offset, idx in enumerate(page_indices):
            page_file = os.path.join(tmp_dir, page_data_files[offset])
            with open(page_file, 'rb') as f:
                img_data = f.read()

            width_px, height_px, page_w_pt, page_h_pt = page_dims[offset]

            img_stream = Stream(
                pdf, img_data,
                Type=Name.XObject, Subtype=Name.Image,
                Width=width_px, Height=height_px,
                ColorSpace=Name.DeviceGray, BitsPerComponent=1,
                Filter=Name.JBIG2Decode,
                DecodeParms=Dictionary(JBIG2Globals=globals_stream),
            )
            content = (
                f'q {page_w_pt} 0 0 {page_h_pt} 0 0 cm /Im0 Do Q'
            ).encode()
            content_stream = Stream(pdf, content)
            new_page_dict = Dictionary(
                Type=Name.Page,
                MediaBox=[0, 0, page_w_pt, page_h_pt],
                Resources=Dictionary(XObject=Dictionary(Im0=img_stream)),
                Contents=content_stream,
            )
            pdf.pages[idx] = Page(pdf.make_indirect(new_page_dict))

        pdf.save(output_path)
        pdf.close()


def compress_with_jbig2_submodule(
    src_path, dst_path, jbig2_page_indices, total_pages,
    compress_other_pages_fn, timeout=120,
):
    """
    Applique la recompression JBIG2 aux pages indiquees et le pipeline de
    compression standard (fourni par l'appelant via compress_other_pages_fn,
    qui prend (src, dst) et compresse src vers dst) aux pages restantes,
    puis reassemble le document complet dans son ordre d'origine.
    """
    from pypdf import PdfReader, PdfWriter
    import pikepdf

    jbig2_set = set(jbig2_page_indices)
    other_indices = [i for i in range(total_pages) if i not in jbig2_set]

    with tempfile.TemporaryDirectory() as tmp_dir:
        jbig2_stage_path = os.path.join(tmp_dir, 'jbig2_stage.pdf')
        reencode_jbig2_pages(
            src_path, jbig2_stage_path, jbig2_page_indices, timeout
        )

        if not other_indices:
            shutil.copyfile(jbig2_stage_path, dst_path)
            return

        reader = PdfReader(src_path)
        writer = PdfWriter()
        for i in other_indices:
            writer.add_page(reader.pages[i])
        other_pages_path = os.path.join(tmp_dir, 'other_pages.pdf')
        with open(other_pages_path, 'wb') as f:
            writer.write(f)

        other_compressed_path = os.path.join(tmp_dir, 'other_compressed.pdf')
        compress_other_pages_fn(other_pages_path, other_compressed_path)

        final_pdf = pikepdf.Pdf.open(jbig2_stage_path)
        other_pdf = pikepdf.Pdf.open(other_compressed_path)
        for offset, idx in enumerate(other_indices):
            final_pdf.pages[idx] = other_pdf.pages[offset]
        final_pdf.save(dst_path)
        final_pdf.close()
        other_pdf.close()
