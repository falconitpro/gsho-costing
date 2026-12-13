"""Фирменный бланк КП: шапка, карточки, разделы и строки исходного Word."""
from copy import deepcopy
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Mm
from docx.table import Table

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "kp_berg_haus.docx"


def put(p, text):
    run = p.runs[0] if p.runs else p.add_run()
    for other in p.runs[1:]:
        other._r.getparent().remove(other._r)
    run.text = str(text or "")
    return run


def fill(cell, *lines):
    for i, p in enumerate(cell.paragraphs):
        if i < len(lines) and lines[i]:
            put(p, lines[i])
        elif len(cell.paragraphs) > 1:
            p._p.getparent().remove(p._p)
        else:
            put(p, "")


class Layout:
    def __init__(self, number, date, valid, client, subject, cards, intro, seller=""):
        doc = self.doc = Document(TEMPLATE)
        doc.core_properties.identifier = "bh-kp-v2"
        doc.core_properties.title = f"Коммерческое предложение № {number}"
        self.tables = doc.tables
        head, title, summary = self.tables[:3]
        section = doc.sections[0]
        header = section.header.tables[0].cell(0, 0)
        if seller:
            for i in (0, 2):
                head.cell(0, i).text = ""
            fill(head.cell(0, 1), seller)
            for footer in (section.footer, section.first_page_footer):
                footer.tables[0].cell(0, 0).text = seller
        fill(header, f"{seller or 'ООО «Берг-Хаус»'}   ·   КП № {number} от {date}")
        fill(title.cell(0, 0), "КОММЕРЧЕСКОЕ ПРЕДЛОЖЕНИЕ", subject,
             f"№ {number} от {date}   ·   Действительно до {valid}")
        fill(title.cell(0, 2), "АДРЕСАТ", "", client)
        for i, card in enumerate(cards):
            cell = summary.cell(0, 2*i)
            fill(cell, *card)
            if len(card[1]) > 15:
                cell.paragraphs[1].runs[0].font.size = Pt(9)
        body = doc._element.body
        for node in list(body)[list(body).index(summary._tbl)+1:]:
            if node.tag != qn("w:sectPr"):
                body.remove(node)
        self.note(intro)

    def note(self, text, bold=False):
        if text:
            p = self.doc.add_paragraph()
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.keep_with_next = bold
            run = put(p, text)
            run.font.name = "Arial"
            run.font.size = Pt(9)
            run.bold = bold

    def copy(self, index):
        element = deepcopy(self.tables[index]._tbl)
        self.doc._element.body.insert_element_before(element, "w:sectPr")
        return Table(element, self.doc)

    def section(self, index, title=None):
        p = self.doc.add_paragraph()
        p.paragraph_format.line_spacing = Pt(6)
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.keep_with_next = True
        if index == 11:
            p.paragraph_format.page_break_before = True
        h = self.copy(index).cell(0, 0).paragraphs[0]
        if title:
            h.runs[-1].text = title
        h.paragraph_format.keep_with_next = True

    def grid(self, headings, rows, widths, totals=0):
        t = self.copy(4)
        for row in list(t.rows):
            t._tbl.remove(row._tr)
        while len(t.columns) < len(widths):
            t.add_column(Mm(1))
        for col in list(t.columns)[len(widths):]:
            t._tbl.tblGrid.remove(col._gridCol)
        for col, width in zip(t.columns, widths):
            col.width = Mm(width)
        values_list = [headings, *rows] if headings else rows
        for i, values in enumerate(values_list):
            row = t.add_row()
            props = row._tr.get_or_add_trPr()
            if i == 0 and headings:
                props.append(OxmlElement("w:tblHeader"))
            if sum(len(str(x)) for x in values) < 750:
                props.append(OxmlElement("w:cantSplit"))
            total = i >= len(values_list) - totals
            sample = self.tables[4].rows[-1 if total else 0 if not i and headings else 1+(i-int(bool(headings)))%2]
            for j, (cell, value) in enumerate(zip(row.cells, values, strict=True)):
                src = sample.cells[-1 if j == len(widths)-1 else 0 if total else 1]
                tc = cell._tc
                tc.remove(tc.tcPr)
                tc.insert(0, deepcopy(src._tc.tcPr))
                for span in tc.xpath("./w:tcPr/w:gridSpan"):
                    span.getparent().remove(span)
                cell.width = Mm(widths[j])
                tc.remove(cell.paragraphs[0]._p)
                tc.append(deepcopy(src.paragraphs[0]._p))
                p = cell.paragraphs[0]
                put(p, str(value) if value is not None else "")
                p.paragraph_format.keep_with_next = (not i and bool(headings)) or (total and i+1 < len(values_list))

    def conditions(self, values):
        t = self.copy(9)
        for i, (label, value) in enumerate(values):
            fill(t.cell(i//2, 2*(i%2)), label, value or "—")

    def contact(self, manager, contacts, signature):
        self.note("Контактное лицо: " + manager if manager else "", True)
        t = self.copy(10)
        fill(t.cell(0, 0), "Контакты по проекту", contacts or "Отдел продаж")
        fill(t.cell(0, 1), signature or "Подпись", "" if "_" in signature else "_________________")
