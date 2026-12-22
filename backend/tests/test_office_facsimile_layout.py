"""The facsimile image and both text blocks share a vertical centerline."""
from pathlib import Path
import shutil

import pytest
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from PIL import Image, ImageDraw

from app.services.office_letter import FAX_HEIGHT, FAX_MAX_W, _put_facsimile, _set_para, docx_to_pdf

TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "templates"


def _sample(tmp_path, template, title, size):
    doc = Document(TEMPLATES / template)
    cells = doc.tables[1].rows[0].cells
    _set_para(cells[0].paragraphs[0], title)
    _set_para(cells[2].paragraphs[0], "И.И. Иванов")
    # Synthetic mark, not a real person's signature. Match the entire image extent.
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    w, h = size
    ImageDraw.Draw(image).line([(0, h - 1), (w // 3, 0), (w - 1, h - 1)], fill=(25, 70, 153, 255), width=7)
    path = tmp_path / "sample.png"
    image.save(path)
    _put_facsimile(doc.tables[1], str(path))
    return doc


@pytest.mark.parametrize("template", ["letter_template.docx", "letter_backup.docx"])
@pytest.mark.parametrize("size", [(480, 220), (800, 140), (150, 200)])
def test_signature_row_ooxml(tmp_path, template, size):
    doc = _sample(tmp_path, template, "Заместитель генерального директора", size)
    out = tmp_path / "letter.docx"
    doc.save(out)
    saved = Document(out)
    cells = saved.tables[1].rows[0].cells
    assert all(c.vertical_alignment == WD_CELL_VERTICAL_ALIGNMENT.CENTER for c in cells)
    assert all(p.paragraph_format.space_before == p.paragraph_format.space_after == 0
               for c in cells for p in c.paragraphs)
    assert cells[1].paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert cells[1].paragraphs[0].paragraph_format.line_spacing == 1
    assert cells[0].text == "Заместитель генерального директора"
    assert cells[2].text == "И.И. Иванов"
    picture = cells[1]._tc.xpath(".//wp:inline/wp:extent")[0]
    width, height = int(picture.get("cx")), int(picture.get("cy"))
    assert width <= FAX_MAX_W and height <= FAX_HEIGHT
    assert abs(width / height - size[0] / size[1]) < 0.0001


@pytest.mark.skipif(not (shutil.which("soffice") or shutil.which("libreoffice")), reason="LibreOffice is not installed")
@pytest.mark.parametrize("template", ["letter_template.docx", "letter_backup.docx"])
@pytest.mark.parametrize("title,size", [("Директор", (480, 220)),
                                        ("Заместитель генерального директора", (800, 140)),
                                        ("Заместитель генерального директора", (150, 200))])
def test_signature_row_rendered_pdf(tmp_path, template, title, size):
    import pymupdf

    doc = _sample(tmp_path, template, title, size)
    out = tmp_path / "letter.docx"
    doc.save(out)
    pdf = docx_to_pdf(str(out), str(tmp_path))
    scale = min(FAX_MAX_W / size[0], FAX_HEIGHT / size[1]) / 12700  # EMU -> pt
    expected_width, expected_height = size[0] * scale, size[1] * scale
    with pymupdf.open(pdf) as rendered:
        for page in rendered:
            # LibreOffice may downsample the embedded raster. Use its rendered
            # size in points rather than expecting the original pixel dimensions.
            marks = [i for i in page.get_image_info()
                     if abs(i["bbox"][2] - i["bbox"][0] - expected_width) < 1
                     and abs(i["bbox"][3] - i["bbox"][1] - expected_height) < 1]
            if not marks:
                continue
            assert len(marks) == 1
            x0, y0, x1, y1 = marks[0]["bbox"]
            lines = [line for block in page.get_text("dict")["blocks"] if block["type"] == 0
                     for line in block["lines"]]
            relevant = [("".join(span["text"] for span in line["spans"]), line["bbox"]) for line in lines]
            position = [box for text, box in relevant if text.strip() and text.strip() in title and box[2] < x0]
            surname = [box for text, box in relevant if text.strip() == "И.И. Иванов" and box[0] > x1]
            assert position and len(surname) == 1
            image_center = (y0 + y1) / 2
            title_center = (min(b[1] for b in position) + max(b[3] for b in position)) / 2
            surname_center = (surname[0][1] + surname[0][3]) / 2
            # Tolerance 1 mm for text font metrics / small renderer differences.
            assert abs(image_center - title_center) <= 72 / 25.4
            assert abs(image_center - surname_center) <= 72 / 25.4
            break
        else:
            pytest.fail("Synthetic facsimile not found in rendered PDF")
