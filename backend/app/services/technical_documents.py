"""Печатные черновики строятся по тем же строкам, что и Excel."""
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .technical_case import DOCS, document, save


def word(book, issued=""):
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(1.5)
    section.top_margin = section.bottom_margin = Cm(2)
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "Arial", Pt(9)
    style.font.color.rgb = RGBColor.from_string("17334F")
    style.paragraph_format.space_after = Pt(4)
    header = section.header.paragraphs[0].add_run("БЕРГ-ХАУС     /     ТЕХНИЧЕСКАЯ ДОКУМЕНТАЦИЯ")
    header.bold = True
    footer = section.footer.paragraphs[0]
    footer.add_run((issued or "ЧЕРНОВИК   ·   НЕ ДЛЯ ОТПРАВКИ") + "                       Стр. ")
    page = OxmlElement("w:fldSimple")
    page.set(qn("w:instr"), "PAGE")
    footer._p.append(page)
    for index, sheet in enumerate(book.worksheets):
        if index:
            doc.add_page_break()
        title = doc.add_paragraph().add_run(sheet["B1"].value)
        title.bold, title.font.size = True, Pt(17)
        doc.add_paragraph("  /  ".join(str(c.value or "") for c in sheet[1][2:]))
        doc.add_paragraph(sheet["A2"].value)
        table = doc.add_table(rows=0, cols=6)
        table.autofit = False
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        widths = [1, 4.4, 1.4, 3.8, 3.8, 3.6]
        for col, width in zip(table.columns, widths):
            col.width = Cm(width)
        for i, line in enumerate(sheet.iter_rows(min_row=3)):
            row = table.add_row()
            if not i:
                row._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
            for c, src, width in zip(row.cells, line, widths):
                c.width = Cm(width)
                fill = OxmlElement("w:shd")
                fill.set(qn("w:fill"), "17334F" if not i else "EEF4FA" if i % 2 else "FFFFFF")
                c._tc.get_or_add_tcPr().append(fill)
                run = c.paragraphs[0].add_run(str(src.value or ""))
                if not i:
                    run.bold = True
                    run.font.color.rgb = RGBColor.from_string("FFFFFF")
                elif src.font.color and src.font.color.type == "rgb" and src.font.color.rgb.endswith("AF2332"):
                    run.font.color.rgb = RGBColor.from_string("AF2332")
    return save(doc)


def render(cases, kind, number, fmt):
    if fmt != "zip":
        book = document(cases, kind, number, as_book=True)
        return word(book) if fmt == "docx" else save(book)
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for key in DOCS:
            groups = [[pair] for pair in cases] if key == "factory" else [cases]
            for i, group in enumerate(groups, 1):
                book = document(group, key, number, as_book=True)
                prefix = ("Заводу/P" + str(i) + "-" + group[0][0].id[:8] + "/") if key == "factory" else "Внутренние/"
                archive.writestr(prefix + key + ".xlsx", save(book))
                archive.writestr(prefix + key + ".docx", word(book))
    return stream.getvalue()
