"""Клиентские КП на фирменном бланке. Внутренние показатели запрещены."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
import os

ASSETS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")
DEFAULT_LOGO = os.path.join(ASSETS, "logo_main.png")
DEFAULT_LOGO_MONO = os.path.join(ASSETS, "logo_mono.png")
DEFAULT_LOGO_DARK_BG = os.path.join(ASSETS, "logo_dark_bg.png")   # версия «на тёмный фон» — для тёмных блоков титула

ACCENT = RGBColor(0xFF, 0x31, 0x31)
ACCENT_HEX = "FF3131"
BLACK = RGBColor(0, 0, 0)
FONT = "Intro"
FONT_FALLBACK = "Arial"

STOP_WORDS = ("себестоимост", "маржа", "маржин", "наценк", "сценари", "пессимист", "оптимист", "кассовый разрыв",
              "cost_total", "margin", "markup", "profit", "прибыль")


@dataclass
class KpVariant:
    name: str
    model_factory: str
    qty: int
    configuration: str
    basis: str
    delivery_days: int
    unit_price_rub: float
    total_rub: float
    vat_pct: float
    payment_terms: str
    warranty: str
    service_line: Optional[str] = None     # «включено в цену» или сумма
    delivery_term_text: str = ""           # задача 3: «105 календарных дней с даты открытия аккредитива» по позициям
    extra_lines: list = field(default_factory=list)    # редакция КП: [(наименование, сумма RUB или None — «включено»)]
    adjustments: list = field(default_factory=list)    # редакция КП: [(подпись «Скидка 5 %», сумма RUB со знаком)]
    base_total_rub: Optional[float] = None             # стоимость оборудования до услуг и скидок / надбавок
    qty_text: str = ""                                 # D-119: разные модели — «A — 3 шт.; B — 1 шт.» вместо суммы штук
    per_set: bool = False                              # D-119: разные модели — цена за комплект, а не средняя «за единицу»
    model_lines: list = field(default_factory=list)


@dataclass
class KpData:
    kp_no: str
    kp_date: str
    valid_until: str
    client: str
    site: str
    manager: str
    manager_contact: str
    intro_text: str
    variants: list[KpVariant]
    tech_specs: dict[str, list[tuple[str, str, str]]]     # позиция → [(параметр RU, значение, ед.)]
    service_block: Optional[dict] = None                  # {regulations: [...], spare_parts: str, visits: str, price: str}
    delivery_terms: list[tuple[str, str]] = field(default_factory=list)   # 14.7–14.21
    payment_and_warranty: str = ""
    fx_clause_pct: float = 5.0
    signatures: str = ""
    requisites: str = ""
    logo_path: Optional[str] = None
    single_offer: bool = True                                  # задача 5: одно предложение — без слова «Вариант»
    images: dict[str, list[tuple[str, str]]] = field(default_factory=dict)   # задача 10: позиция → [(путь, подпись)]
    brand_company: bool = False                                # задача 9: подача под брендом компании (без названия завода)
    forbidden_words: list[str] = field(default_factory=list)   # названия заводов, которых не должно быть в КП под брендом компании
    currency: str = "RUB"
    machine_types: list[str] = field(default_factory=list)
    seller: str = ""


def _set_cell_bg(cell, hex_color: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tcPr.append(shd)


def _run(p, text: str, bold=False, color=BLACK, size=10):
    r = p.add_run(text)
    r.bold = bold
    r.font.color.rgb = color
    r.font.size = Pt(size)
    r.font.name = FONT
    r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    return r


def _heading(doc, text: str, size=14):
    p = doc.add_paragraph()
    _run(p, text, bold=True, color=ACCENT, size=size)
    return p


def _table(doc, header: list[str], rows: list[list[str]], accent_last_row=False):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        _run(c.paragraphs[0], h, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))
        _set_cell_bg(c, ACCENT_HEX)
    for ri, row in enumerate(rows):
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            bold = accent_last_row and ri == len(rows) - 1
            _run(cells[i].paragraphs[0], str(v), bold=bold, color=ACCENT if bold else BLACK)
    return t


def supply_title(types: list[str]) -> str:
    """Склоняем типовые названия техники, сохраняем сокращения и индексы."""
    import re
    nouns = {"машина": "машины", "установка": "установки", "платформа": "платформы",
             "техника": "техники", "тележка": "тележки", "станция": "станции",
             "самосвал": "самосвала", "погрузчик": "погрузчика", "автомобиль": "автомобиля",
             "тягач": "тягача", "автобус": "автобуса", "транспортёр": "транспортёра",
             "экскаватор": "экскаватора", "комплекс": "комплекса", "оборудование": "оборудования",
             "транспорт": "транспорта", "подъёмник": "подъёмника"}
    labels = []
    for raw in types:
        words = (raw or "").strip().split()
        if not words:
            continue
        for i, word in enumerate(words):
            if word.lower() not in nouns:
                continue
            words[i] = nouns[word.lower()]
            for j in range(i):
                if not words[j].isupper():
                    words[j] = re.sub(r"(ая|ый|ой|ое)$", lambda m: "ой" if m[0] == "ая" else "ого", words[j].lower())
            break
        label = " ".join(words)
        if label not in labels:
            labels.append(label)
    if not labels:
        return "На поставку оборудования"
    return "На поставку " + (", ".join(labels[:-1]) + " и " if len(labels) > 1 else "") + labels[-1]


def build_kp(data: KpData, path: str) -> str:
    from .kp_layout import Layout
    cur = data.currency
    if not data.variants:
        raise RuntimeError("В КП нет предложений с ценой")
    first = data.variants[0]
    multi = len(data.variants) > 1
    places = 2 if any(v.model_lines or any(round(n, 2) != round(n) for n in
                      (v.total_rub, v.unit_price_rub, *[a for _, a in v.extra_lines + v.adjustments if a is not None])) for v in data.variants) else 0

    def money(value):
        return f"{value:,.{places}f}".replace(",", " ")

    def term(v):
        return v.delivery_term_text or f"{v.delivery_days} дн."

    cards = [
        ("ИТОГО БЕЗ НДС", f"{money(first.total_rub)} {cur}", first.basis),
        ("СОСТАВ КОМПЛЕКТА", f"{first.qty} шт.", "См. раздел 01"),
        ("СРОК ПОСТАВКИ", term(first) if len(term(first)) <= 28 else "По позициям", "См. раздел 03"),
        ("ГАРАНТИЯ И СЕРВИС", (first.warranty or "См. раздел 03") if len(first.warranty or "") <= 28 else "По позициям", first.service_line or "См. раздел 03"),
    ] if not multi else [
        ("АЛЬТЕРНАТИВЫ", str(len(data.variants)), "Выберите одну"),
        ("ЦЕНЫ БЕЗ НДС", cur, "По предложениям"),
        ("СРОК ПОСТАВКИ", "По вариантам", "См. раздел 03"),
        ("СРОК ДЕЙСТВИЯ", data.valid_until, ""),
    ]
    layout = Layout(data.kp_no, data.kp_date, data.valid_until, data.client,
                    supply_title(data.machine_types),
                    cards, data.intro_text, data.seller)
    doc = layout.doc
    layout.section(3)
    for v in data.variants:
        if multi:
            layout.note(v.name, True)
        base = v.base_total_rub if v.base_total_rub is not None else v.total_rub
        lines = v.model_lines or [(v.model_factory, "1 компл." if v.per_set else v.qty,
                                  base if v.per_set else v.unit_price_rub, base)]
        layout.grid(["№", "Наименование и модель", "Кол-во", f"Цена за единицу, {cur} без НДС", f"Сумма, {cur} без НДС"],
                    [[i, name, qty, money(unit), money(amount)] for i, (name, qty, unit, amount) in enumerate(lines, 1)],
                    [9, 67, 18, 38, 38])
        rows = []
        if v.qty_text:
            rows.append(["Количество", v.qty_text])
        if v.per_set and not v.model_lines:
            rows.append([f"Цена за единицу, {cur} без НДС", "за комплект: " + money(base)])
        if v.extra_lines or v.adjustments:
            rows.append([f"Стоимость оборудования, {cur} без НДС", money(base)])
            rows.extend([name, "включено в цену" if amount is None else money(amount)] for name, amount in v.extra_lines)
            rows.extend([name, ("−" if amount < 0 else "+") + money(abs(amount))] for name, amount in v.adjustments)
        rows.append([f"Итого, {cur} без НДС", money(v.total_rub)])
        layout.grid(None, rows, [100, 70], totals=1)
    layout.section(6)
    layout.grid(["Вариант" if multi else "Модель и состав", "Комплектация и опции"],
                [[v.name + ": " + v.model_factory if multi else v.model_factory, v.configuration or "—"]
                 for v in data.variants], [60, 110])
    layout.section(8)
    for v in data.variants:
        if multi:
            layout.note(v.name, True)
        layout.conditions([("БАЗИС ПОСТАВКИ", v.basis), ("УСЛОВИЯ ОПЛАТЫ", v.payment_terms),
                           ("СРОК ПОСТАВКИ", term(v)), ("ГАРАНТИЯ", v.warranty),
                           ("СЕРВИС И ОБУЧЕНИЕ", v.service_line), ("СРОК ДЕЙСТВИЯ КП", "до " + data.valid_until)])
    if data.delivery_terms:
        layout.grid(["Условие", "Значение"], data.delivery_terms, [75, 95])
    if data.service_block:
        sb = data.service_block
        layout.note("Сервис до наработки", True)
        layout.note("Регламенты: " + ", ".join(map(str, sb.get("regulations", []))) +
                    ". Объём ЗИП: " + sb.get("spare_parts", "") + ". Выезды: " + sb.get("visits", "") +
                    ". Стоимость: " + sb.get("price", "включено в цену"))
    layout.note(data.payment_and_warranty)
    if cur == "RUB":
        layout.note(f"При изменении курса ЦБ РФ более чем на ±{data.fx_clause_pct:g} % "
                    "относительно курса на дату предложения цена подлежит пересмотру.")
    else:
        layout.note(f"Цены указаны в {cur} без НДС.")
    layout.contact(data.manager, data.manager_contact, data.signatures)
    layout.note(data.requisites)
    technical = [pos for pos in dict.fromkeys([*data.tech_specs, *data.images])
                 if data.tech_specs.get(pos) or data.images.get(pos)]
    if technical:
        layout.section(11)
    for pos in technical:
        layout.note(pos, True)
        if data.tech_specs.get(pos):
            layout.grid(["Параметр", "Значение", "Ед."], data.tech_specs[pos], [72, 78, 20])
        for img_path, caption in data.images.get(pos, []):
            _add_image(doc, img_path, caption)

    doc.save(path)
    assert_no_cost_leak(path, data.forbidden_words if data.brand_company else None, data.brand_company)
    return path


def pdf_thumbnail(path: str, max_px: int = 1600) -> Optional[str]:
    """Миниатюра первой страницы PDF-чертежа (PyMuPDF); без библиотеки или при ошибке — None."""
    try:
        import fitz   # PyMuPDF
        with fitz.open(path) as pdf:
            if pdf.page_count == 0:
                return None
            page = pdf.load_page(0)
            zoom = max(0.2, min(4.0, max_px / max(page.rect.width, page.rect.height)))
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            out = os.path.splitext(path)[0] + "_p1.png"
            pix.save(out)
            return out
    except Exception:
        return None


def _add_image(doc, path: str, caption: str) -> None:
    """Вставка изображения с уменьшением до разумного размера. PDF-чертёж — миниатюрой первой страницы;
    DWG/DXF в документ не вставляются (только вложением к письму)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        thumb = pdf_thumbnail(path)
        if not thumb:
            return
        path, caption = thumb, (caption + " (стр. 1)") if caption else "Чертёж, стр. 1"
        ext = ".png"
    if ext not in (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"):
        return
    src = path
    try:
        from PIL import Image
        im = Image.open(path)
        im.thumbnail((1600, 1600))
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        src = os.path.splitext(path)[0] + "_kp.jpg"
        im.save(src, "JPEG", quality=85)
    except Exception:   # без PIL или неподдерживаемый формат — как есть
        src = path
    try:
        doc.add_picture(src, width=Mm(140))
        if caption:
            p = doc.add_paragraph()
            _run(p, caption, size=9, color=BLACK)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    except Exception:   # pragma: no cover
        pass


CJK_RE = __import__("re").compile(r"[\u4e00-\u9fff]")


def assert_no_cost_leak(path: str, forbidden: Optional[list[str]] = None, brand_company: bool = False) -> None:
    """Отдельная проверка генератора: в КП нет себестоимости, маржи и сценариев; под брендом компании — нет названий завода и китайского текста."""
    doc = Document(path)
    texts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for row in t.rows:
            texts.extend(c.text for c in row.cells)
    blob = "\n".join(texts).lower()
    leaked = [w for w in STOP_WORDS if w in blob]
    if leaked:
        raise RuntimeError(f"КП содержит закрытые данные: {leaked}")
    if forbidden:
        found = [w for w in forbidden if w and w.lower() in blob]
        if found:
            raise RuntimeError(f"КП под брендом компании содержит название завода: {found}")
    if brand_company and CJK_RE.search(blob):
        raise RuntimeError("КП под брендом компании содержит китайский текст — проверьте значения и подписи")
