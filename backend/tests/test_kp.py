import pytest
from docx import Document

from app.services.kp_generator import KpData, KpVariant, build_kp


def _data():
    return KpData(
        kp_no="КП-2026-0042", kp_date="01.11.2026", valid_until="01.12.2026", client="ООО «Рудник»", site="Месторождение Северное",
        manager="Иванов И.И.", manager_contact="+7 900 000-00-00",
        intro_text="Уважаемые коллеги! Направляем предложение на поставку горношахтного оборудования.",
        variants=[KpVariant(name="Вариант 1", model_factory="XDR80T / XCMG", qty=2, configuration="кондиционер, пожаротушение",
                            basis="DDP объект", delivery_days=159, unit_price_rub=60_000_000, total_rub=120_000_000, vat_pct=20,
                            payment_terms="30 % аванс, 70 % по поставке", warranty="12 мес. / 2000 м·ч", service_line="включено в цену")],
        tech_specs={"XDR80T": [("Грузоподъёмность", "80", "т"), ("Мощность двигателя", "405", "кВт")]},
        service_block={"regulations": ["ТО-1", "ТО-2"], "spare_parts": "по листу ЗИП", "visits": "20 выездов", "price": "включено в цену"},
        delivery_terms=[("Документация на русском", "да"), ("ТР ТС 010/2011", "включено")],
        payment_and_warranty="Оплата по графику. Гарантия 12 месяцев.", signatures="Генеральный директор", requisites="ИНН 0000000000",
    )


def test_kp_builds_and_has_no_cost_leak(tmp_path):
    p = build_kp(_data(), str(tmp_path / "kp.docx"))
    doc = Document(p)
    text = "\n".join(x.text for x in doc.paragraphs) + "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    assert "КОММЕРЧЕСКОЕ ПРЕДЛОЖЕНИЕ" in text and "±5 %" in text
    assert any("120 000 000" in c.text for t in doc.tables for r in t.rows for c in r.cells)


def test_leak_detector(tmp_path):
    d = _data()
    d.intro_text = "Себестоимость сделки составляет 100 млн"
    with pytest.raises(RuntimeError):
        build_kp(d, str(tmp_path / "leak.docx"))


def test_pdf_drawing_thumbnail_in_kp(tmp_path):
    """Задача 10: PDF-чертёж вставляется в документ КП миниатюрой первой страницы."""
    fitz = pytest.importorskip("fitz")
    pdf = tmp_path / "drawing.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=420)
    page.draw_rect(fitz.Rect(40, 40, 555, 380), color=(0, 0, 0), width=2)
    page.insert_text((60, 80), "General arrangement", fontsize=18)
    doc.save(str(pdf))
    doc.close()
    from app.services.kp_generator import pdf_thumbnail
    thumb = pdf_thumbnail(str(pdf), max_px=600)
    assert thumb and thumb.endswith(".png")
    baseline = len(Document(build_kp(_data(), str(tmp_path / "kp_base.docx"))).inline_shapes)   # логотип в шапке
    d = _data()
    d.images = {"XDR80T": [(str(pdf), "Габаритный чертёж")]}
    kp_path = build_kp(d, str(tmp_path / "kp_pdf.docx"))
    assert kp_path.endswith("kp_pdf.docx") and pdf.read_bytes().startswith(b"%PDF")   # КП не перезаписал файл чертежа
    out = Document(kp_path)
    assert len(out.inline_shapes) == baseline + 1
    assert any("Габаритный чертёж (стр. 1)" in p.text for p in out.paragraphs)


def test_pdf_thumbnail_without_file_is_none(tmp_path):
    from app.services.kp_generator import pdf_thumbnail
    assert pdf_thumbnail(str(tmp_path / "missing.pdf")) is None


def test_kp_with_png_keeps_its_own_path(tmp_path):
    """Регрессия: при изображениях в документе КП сохранялся под именем картинки."""
    Image = pytest.importorskip("PIL.Image")
    png = tmp_path / "scheme.png"
    Image.new("RGB", (320, 200), (200, 30, 30)).save(png)
    d = _data()
    d.images = {"XDR80T": [(str(png), "Схема")]}
    out = build_kp(d, str(tmp_path / "kp.docx"))
    assert out.endswith("kp.docx")
    assert png.read_bytes()[:4] == b"\x89PNG"


def test_kp_in_currency(tmp_path):
    d = _data()
    d.currency = "CNY"
    doc = Document(build_kp(d, str(tmp_path / "kp_cny.docx")))
    cells = [c.text for t in doc.tables for r in t.rows for c in r.cells]
    text = "\n".join(x.text for x in doc.paragraphs)
    assert "Итого, CNY без НДС" in cells and "Цена за единицу, CNY без НДС" in cells and not any("RUB" in c for c in cells)
    assert "Цены указаны в CNY" in text and "±5 %" not in text


def test_kp_mixed_models_price_per_set_and_contact(tmp_path):
    """D-119: разные модели в одном предложении — количество по моделям и цена за комплект (не средняя «за единицу»);
    контактное лицо — имя менеджера и контакты, без пустой запятой."""
    d = _data()
    v = d.variants[0]
    v.qty, v.qty_text, v.per_set, v.unit_price_rub, v.total_rub = 4, "XDR80T — 3 шт.; XDE90 — 1 шт.", True, 30_000_000, 120_000_000
    d.manager_contact = ""
    doc = Document(build_kp(d, str(tmp_path / "kp_set.docx")))
    rows = {r.cells[0].text: r.cells[1].text for t in doc.tables for r in t.rows if len(r.cells) > 1}
    assert rows["Количество"] == "XDR80T — 3 шт.; XDE90 — 1 шт."
    assert rows["Цена за единицу, RUB без НДС"] == "за комплект: 120 000 000"
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "Контактное лицо: Иванов И.И.\n" in text + "\n" and "Иванов И.И.," not in text


def test_project_template_alternatives_and_pagination(tmp_path):
    from copy import deepcopy
    from zipfile import ZipFile
    data = _data()
    alt = deepcopy(data.variants[0])
    alt.name = "Вариант 2"
    alt.total_rub = 150000000
    alt.unit_price_rub = 75000000
    data.variants.append(alt)
    path = build_kp(data, str(tmp_path / "two.docx"))
    doc = Document(path)
    assert doc.core_properties.identifier == "bh-kp-v2"
    with ZipFile(path) as z:
        xml = z.read("word/document.xml").decode()
        assert all(x in xml for x in ("Вариант 2", "120 000 000", "150 000 000", "E7ECF3", "EEF2F7", "w:tblHeader"))
        assert "270 000 000" not in xml and "[" not in xml
        assert "w:pageBreakBefore" in xml.split("ТЕХНИЧЕСКИЕ ХАРАКТЕРИСТИКИ")[0]
        assert "[номер]" not in z.read("word/header1.xml").decode()
        assert "www.berg-haus.com" in xml
    data.seller = "Другое юрлицо"
    with ZipFile(build_kp(data, str(tmp_path / "other.docx"))) as z:
        for key in z.namelist():
            if key.startswith("word/") and key.endswith(".xml"):
                assert "berg-haus.com" not in z.read(key).decode()

def test_supply_title_and_net_prices(tmp_path):
    from app.services.kp_generator import supply_title
    data = _data()
    data.machine_types = ["Погрузочно-доставочная машина на АКБ", "Шахтный самосвал", "Шахтный самосвал"]
    title = "На поставку погрузочно-доставочной машины на АКБ и шахтного самосвала"
    assert supply_title(data.machine_types) == title
    assert supply_title(["ПДМ", "ПДМ"]) == "На поставку ПДМ"
    doc = Document(build_kp(data, str(tmp_path / "net.docx")))
    assert title in doc.tables[1].cell(0, 0).text
    assert all("с НДС" not in c.text for t in doc.tables for r in t.rows for c in r.cells)


def test_deal_currency_is_not_supplier_currency():
    from types import SimpleNamespace as Row
    from app.api.pricing import _issue_rate, _kp_currency
    from fastapi import HTTPException
    deal = Row(deal_currency="EUR", positions=[Row(currency="CNY")])
    variant = Row(price_currency="CNY", price_fx_rate=12)
    version = Row(calc_input={"fx": {"rates": {"EUR": 102.5}}})
    assert _kp_currency(deal) == "EUR"
    assert _issue_rate(deal, version, variant) == 102.5
    deal.deal_currency = "RUB"
    assert _issue_rate(deal, version, variant) == 1
    deal.deal_currency = "USD"
    with pytest.raises(HTTPException) as err:
        _issue_rate(deal, version, variant)
    assert err.value.status_code == 409
