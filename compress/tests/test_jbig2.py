import os
from unittest.mock import patch

import pytest
from pypdf import PdfReader

from compress import jbig2
from conftest import (
    make_jbig2_pdf_bytes,
    make_pdf_bytes,
    make_multi_page_pdf_bytes,
    make_png_bytes,
)

pytestmark = pytest.mark.skipif(
    not jbig2.is_jbig2enc_available(),
    reason='jbig2enc (binaire jbig2) non installe sur cette machine',
)


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


# --- Detection ---

def test_get_dominant_image_filter_returns_jbig2(tmp_path):
    path = _write(tmp_path, 'in.pdf', make_jbig2_pdf_bytes(['Text']))
    reader = PdfReader(path)

    assert jbig2.get_dominant_image_filter(reader.pages[0]) == '/JBIG2Decode'


def test_get_dominant_image_filter_none_without_image(tmp_path):
    path = _write(tmp_path, 'in.pdf', make_pdf_bytes('Just text, no image'))
    reader = PdfReader(path)

    assert jbig2.get_dominant_image_filter(reader.pages[0]) is None


def test_get_dominant_image_filter_picks_largest_by_area(tmp_path):
    """Reproduit le cas de la page de couverture du document reel : une
    petite image JBIG2 (logo) cotoyant une image JPEG bien plus grande
    (photo) ne doit pas faire classer la page comme 'page JBIG2'."""
    from pikepdf import Pdf, Stream, Dictionary, Name, Page

    pdf = Pdf.new()
    small_jbig2 = _write(tmp_path, 'small.pdf', make_jbig2_pdf_bytes(['x']))
    small_pdf = Pdf.open(small_jbig2)
    small_img = list(small_pdf.pages[0].get_images().values())[0]
    small_jbig2_data = small_img.read_raw_bytes()
    small_pdf.close()

    small_stream = Stream(
        pdf, small_jbig2_data,
        Type=Name.XObject, Subtype=Name.Image,
        Width=20, Height=20, ColorSpace=Name.DeviceGray, BitsPerComponent=1,
        Filter=Name.JBIG2Decode,
    )
    large_jpeg_data = make_png_bytes(size=(500, 500))
    large_stream = Stream(
        pdf, large_jpeg_data,
        Type=Name.XObject, Subtype=Name.Image,
        Width=500, Height=500, ColorSpace=Name.DeviceRGB, BitsPerComponent=8,
        Filter=Name.FlateDecode,
    )
    content = b'q 200 0 0 300 0 0 cm /Big Do Q'
    content_stream = Stream(pdf, content)
    page_dict = Dictionary(
        Type=Name.Page,
        MediaBox=[0, 0, 200, 300],
        Resources=Dictionary(
            XObject=Dictionary(Small=small_stream, Big=large_stream)
        ),
        Contents=content_stream,
    )
    pdf.pages.append(Page(pdf.make_indirect(page_dict)))
    mixed_path = str(tmp_path / 'mixed.pdf')
    pdf.save(mixed_path)
    pdf.close()

    reader = PdfReader(mixed_path)
    assert jbig2.get_dominant_image_filter(reader.pages[0]) != '/JBIG2Decode'


def test_detect_jbig2_pages_all_pages(tmp_path):
    path = _write(
        tmp_path, 'in.pdf', make_jbig2_pdf_bytes(['A', 'B', 'C'])
    )
    assert jbig2.detect_jbig2_pages(path) == [0, 1, 2]


def test_detect_jbig2_pages_none_for_text_only_doc(tmp_path):
    path = _write(
        tmp_path, 'in.pdf',
        make_multi_page_pdf_bytes(['A', 'B']),
    )
    assert jbig2.detect_jbig2_pages(path) == []


# --- Threshold ---

def test_should_attempt_above_threshold():
    assert jbig2.should_attempt_jbig2_reencoding([0, 1, 2], 4) is True


def test_should_attempt_below_threshold():
    assert jbig2.should_attempt_jbig2_reencoding([0], 4) is False


def test_should_attempt_exactly_at_threshold():
    assert jbig2.should_attempt_jbig2_reencoding([0, 1], 4) is True


def test_should_attempt_zero_pages():
    assert jbig2.should_attempt_jbig2_reencoding([], 0) is False


def test_should_attempt_custom_threshold():
    assert jbig2.should_attempt_jbig2_reencoding(
        [0], 4, threshold=0.1
    ) is True


def test_should_attempt_disabled_beyond_max_pages():
    """Regression : un document tres long (ex. un livre de 677 pages)
    ne doit pas declencher le sous-module, l'encodeur JBIG2 en mode
    symboles scalant nettement moins bien que lineairement avec le
    nombre de pages traitees ensemble."""
    many_pages = list(range(300))
    assert jbig2.should_attempt_jbig2_reencoding(
        many_pages, 300, max_pages=200
    ) is False


def test_should_attempt_within_max_pages():
    pages = list(range(150))
    assert jbig2.should_attempt_jbig2_reencoding(
        pages, 150, max_pages=200
    ) is True


# --- Availability ---

def test_is_jbig2enc_available_true_on_this_machine():
    assert jbig2.is_jbig2enc_available() is True


def test_is_jbig2enc_available_false_when_binary_missing():
    with patch('shutil.which', return_value=None):
        assert jbig2.is_jbig2enc_available() is False


# --- Reencoding ---

def test_reencode_jbig2_pages_produces_valid_pdf_same_page_count(tmp_path):
    input_path = _write(
        tmp_path, 'in.pdf', make_jbig2_pdf_bytes(['Alpha', 'Beta', 'Gamma'])
    )
    output_path = str(tmp_path / 'out.pdf')

    jbig2.reencode_jbig2_pages(input_path, output_path, [0, 1, 2])

    reader = PdfReader(output_path)
    assert len(reader.pages) == 3
    for page in reader.pages:
        assert jbig2.get_dominant_image_filter(page) == '/JBIG2Decode'


def test_reencode_jbig2_pages_leaves_untouched_pages_alone(tmp_path):
    input_path = _write(
        tmp_path, 'in.pdf', make_jbig2_pdf_bytes(['Alpha', 'Beta', 'Gamma'])
    )
    output_path = str(tmp_path / 'out.pdf')
    original_size = os.path.getsize(input_path)

    jbig2.reencode_jbig2_pages(input_path, output_path, [1])

    reader = PdfReader(output_path)
    assert len(reader.pages) == 3
    # Page 1 (index) a ete reencodee ; les pages 0 et 2 restent des
    # images JBIG2 valides (recopiees depuis l'original par pikepdf).
    for page in reader.pages:
        assert jbig2.get_dominant_image_filter(page) == '/JBIG2Decode'
    assert original_size > 0


def test_reencode_jbig2_pages_raises_without_jbig2enc(tmp_path):
    input_path = _write(tmp_path, 'in.pdf', make_jbig2_pdf_bytes(['A']))
    output_path = str(tmp_path / 'out.pdf')

    with patch('shutil.which', return_value=None):
        with pytest.raises(RuntimeError):
            jbig2.reencode_jbig2_pages(input_path, output_path, [0])


def test_reencode_jbig2_pages_raises_without_page_indices(tmp_path):
    input_path = _write(tmp_path, 'in.pdf', make_jbig2_pdf_bytes(['A']))
    output_path = str(tmp_path / 'out.pdf')

    with pytest.raises(ValueError):
        jbig2.reencode_jbig2_pages(input_path, output_path, [])


# --- Orchestration complete (jbig2 + pipeline standard sur les autres) ---

def test_compress_with_jbig2_submodule_mixed_document(tmp_path):
    from pypdf import PdfWriter

    jbig2_bytes = make_jbig2_pdf_bytes(['Alpha', 'Beta'])
    jbig2_reader = PdfReader.__new__(PdfReader)
    import io
    jbig2_reader = PdfReader(io.BytesIO(jbig2_bytes))

    text_bytes = make_pdf_bytes('Not a scan')
    text_reader = PdfReader(io.BytesIO(text_bytes))

    writer = PdfWriter()
    writer.add_page(text_reader.pages[0])
    writer.add_page(jbig2_reader.pages[0])
    writer.add_page(jbig2_reader.pages[1])
    input_path = str(tmp_path / 'mixed.pdf')
    with open(input_path, 'wb') as f:
        writer.write(f)

    output_path = str(tmp_path / 'out.pdf')
    calls = []

    def fake_standard_pipeline(src, dst):
        calls.append((src, dst))
        import shutil as _shutil
        _shutil.copyfile(src, dst)

    jbig2.compress_with_jbig2_submodule(
        input_path, output_path, [1, 2], 3, fake_standard_pipeline
    )

    assert len(calls) == 1  # le pipeline standard n'est appele qu'une fois,
    # sur le sous-document regroupant les pages non-JBIG2

    reader = PdfReader(output_path)
    assert len(reader.pages) == 3
    assert jbig2.get_dominant_image_filter(reader.pages[0]) is None
    assert jbig2.get_dominant_image_filter(reader.pages[1]) == '/JBIG2Decode'
    assert jbig2.get_dominant_image_filter(reader.pages[2]) == '/JBIG2Decode'


def test_compress_with_jbig2_submodule_all_jbig2_skips_standard(tmp_path):
    input_path = _write(
        tmp_path, 'in.pdf', make_jbig2_pdf_bytes(['Alpha', 'Beta'])
    )
    output_path = str(tmp_path / 'out.pdf')
    calls = []

    def fake_standard_pipeline(src, dst):
        calls.append((src, dst))

    jbig2.compress_with_jbig2_submodule(
        input_path, output_path, [0, 1], 2, fake_standard_pipeline
    )

    assert calls == []
    reader = PdfReader(output_path)
    assert len(reader.pages) == 2
