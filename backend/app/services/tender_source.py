"""Только открытые карточки B2B-Center. Никаких сессий сотрудника и произвольных URL."""
import re
from datetime import datetime
from urllib.parse import urlsplit, quote

import httpx
from lxml import html

from ..core.clock import MSK

ROOT = "https://www.b2b-center.ru"
TERMS = ["ПДМ", "погрузочно-доставочная машина", "подземный самосвал", "шахтная машина",
         "PAUS", "торкрет установка", "анкероустановщик", "буровая установка подземная"]


def canonical(url):
    u = urlsplit(url.strip())
    match = re.fullmatch(r"/(?:app/market-next|market)/([a-zA-Z0-9_-]+)/tender-([0-9]{4,12})(?:/positions)?/?", u.path)
    if not match or u.scheme != "https" or u.netloc not in ("www.b2b-center.ru", "b2b-center.ru"):
        raise ValueError("Укажите ссылку на извещение B2B-Center с номером процедуры")
    slug, number = match.groups()
    return f"{ROOT}/app/market-next/{slug}/tender-{number}/", number


def page(path):
    with httpx.stream("GET", ROOT + path, timeout=12, follow_redirects=False) as r:
        r.raise_for_status()
        data = bytearray()
        for block in r.iter_bytes():
            data.extend(block)
            if len(data) > 6_000_000:
                raise ValueError("Слишком большая страница площадки")
        return html.fromstring(data.decode("utf-8", "replace"))


def clean(node):
    return " ".join(" ".join(node.itertext()).split())


def discover(term):
    doc = page("/app/next/market-search/?q=" + quote(term, safe=""))
    cards = doc.xpath('//a[contains(@class,"panel-procedure__card-link")]')
    if not cards and not re.search("нет актуальных процедур|ничего не найдено|процедур не найдено|нет результатов|не нашли", clean(doc).lower()):
        raise ValueError("Поиск не подтверждён: проверьте разметку или доступ")
    found = {}
    for a in cards:
        href = a.get("href", "")
        if href.startswith("/"):
            href = ROOT + href
        try:
            url, number = canonical(href)
        except ValueError:
            continue
        found[number] = url
    if cards and not found:
        raise ValueError("Неподдерживаемый формат ссылок")
    return found


def read_positions(doc):
    rows = []
    columns = None
    for tr in doc.xpath("//tr"):
        headers = [clean(td).lower() for td in tr.xpath("./th|./td")]
        if "количество" in headers:
            def col(*labels):
                return next((i for i, k in enumerate(headers) if k in labels), -1)
            columns = (col("позиция", "лоты/позиции", "наименование", "наименование позиции"), col("количество"),
                       col("единица измерения", "единицы измерения", "ед. изм.", "ед. изм"))
            continue
        cells = [clean(td) for td in tr.xpath("./td")]
        if not columns or min(columns) < 0 or len(cells) <= max(columns) or not cells[0].isdigit():
            continue
        name, amount, unit = columns
        qty = cells[amount].replace(" ", "").replace(",", ".")
        rows.append({"no": cells[0], "name": cells[name][:1000], "unit": cells[unit][:16],
                     "qty": float(qty) if re.fullmatch(r"\d{1,10}(\.\d+)?", qty) else None})
    return rows


def legacy(path, number):
    path = path.replace("/app/market-next/", "/market/")
    doc = page(path)
    title = doc.xpath('//h1//div[@class="s2"]')
    if not title or not re.search(r"№\s*" + number + r"\b", clean(doc)):
        raise ValueError("Площадка не подтвердила номер закупки")
    fields = {}
    for tr in doc.xpath("//tr"):
        cells = tr.xpath("./td|./th")
        if len(cells) == 2:
            fields[clean(cells[0]).rstrip(":")] = clean(cells[1])[:1200]
    if not fields.get("Организатор"):
        raise ValueError("Не установлен организатор")
    def timestamp(key):
        raw = fields.get(key, "").split(" (", 1)[0]
        return datetime.strptime(raw, "%d.%m.%Y %H:%M").replace(tzinfo=MSK).isoformat() if raw else ""
    count = re.search(r"Закупочные позиции\s*[-–—]\s*(\d+)", clean(doc))
    total = int(count[1]) if count else 0
    rows = read_positions(page(path + "?action=positions")) if total else []
    if not count and (qty := re.fullmatch(r"(\d+)\s+(шт\.?|штук[аи]?|ед\.?)", fields.get("Количество", ""), re.I)):
        total = 1
        rows = [{"no": "1", "name": clean(title[0])[:600], "qty": int(qty[1]), "unit": qty[2]}]
    complete = bool(rows) and len(rows) == total and len({x["no"] for x in rows}) == total
    partial = any(k.startswith("Возможность подачи предложений по части позиций") and v == "Предусмотрена"
                  for k, v in fields.items())
    return {"url": ROOT + path, "number": number, "title": clean(title[0])[:600], "buyer": fields["Организатор"][:255],
            "published": timestamp("Дата публикации"), "due": timestamp("Дата окончания подачи заявок"),
            "selective": complete and partial, "total": total, "complete": complete, "rows": rows,
            "fields": {k: v for k, v in fields.items() if k.startswith(("Количество", "Условия", "Адрес места", "Общая стоимость",
                       "Вид валюты", "Закупочная документация", "Подгрузка документации"))},
            "cancelled": bool(re.search("процедура отменена|закупка отменена", clean(doc), re.I))}


def read(url):
    url, number = canonical(url)
    path = urlsplit(url).path
    try:
        doc = page(path)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return legacy(path, number)
        raise
    title = doc.xpath("//h1")
    if not title or not re.search(r"№\s*" + number + r"\b", clean(doc)):
        return legacy(path, number)
    fields = {}
    for header in doc.xpath("//h5"):
        siblings = header.xpath("following-sibling::*[1]")
        if siblings:
            org = siblings[0].xpath(".//a") if clean(header) == "Организатор" else []
            fields.setdefault(clean(header), clean(org[0] if org else siblings[0])[:1200])
    body = " ".join(doc.xpath("//body//text()[not(ancestor::script or ancestor::style or ancestor::table)]"))
    body = " ".join(body.split())
    def date_after(label):
        m = re.search(label + r"\s+(\d{2}\.\d{2}\.\d{4} \d\d:\d\d), по МСК", body)
        return datetime.strptime(m[1], "%d.%m.%Y %H:%M").replace(tzinfo=MSK).isoformat() if m else ""
    if not fields.get("Организатор"):
        raise ValueError("В извещении не прочитан организатор")
    count = re.search(r"Количество позиций\s*[—:–-]\s*(\d+)", body)
    rows = []
    if count or "Позиции" in body:
        try:
            table = page(path + "positions/")
            if re.search(r"№\s*" + number + r"\b", clean(table)):
                rows = read_positions(table)
        except (httpx.HTTPError, ValueError):
            pass
    total = int(count[1]) if count else 0
    complete = bool(rows) and len(rows) == total and len({x["no"] for x in rows}) == total
    return {"url": url, "number": number, "title": clean(title[0])[:600], "buyer": fields["Организатор"][:255],
            "published": date_after("Опубликована"), "due": date_after("Окончание при[её]ма заявок"),
            "selective": complete and "выборочно по позициям" in body.lower(),
            "total": total, "complete": complete, "rows": rows,
            "fields": {k: v for k, v in fields.items() if k in (
                "Общая сумма закупки", "Условия оплаты", "Способ проведения", "Условия поставки / оказания услуг",
                "Адрес поставки / оказания услуг", "Документация от организатора", "Тип процедуры", "Комментарий")},
            "cancelled": bool(re.search("процедура отменена|закупка отменена", body, re.I))}
