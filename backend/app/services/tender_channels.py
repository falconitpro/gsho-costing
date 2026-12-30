"""Публичные витрины. Для веб-приложения Металл-ИТ разбираем текст открытой карточки."""
import re
from datetime import datetime
from urllib.parse import urljoin
import httpx
from lxml import html
from ..core import clock
from . import tender_source as src

FEEDS = {
    "Bidzaar": ("УК ЮГК", "https://bidzaar.com/app/companies/tendery/ooo-uk-yugk-023-0889"),
    "Павлик": ("Павлик", "https://www.pavlik-gold.ru/suppliers/"),
    "Русолово": ("ПАО Русолово", "https://www.b2b-center.ru/companies/tendery-pao-rusolovo/"),
}


def notice(number, title, buyer, url, fields):
    if not title.strip() or not buyer.strip() or len(number) > 128:
        raise ValueError("Не удалось прочитать карточку")
    return dict(number=number, title=title[:600], buyer=buyer[:255], url=url, fields=fields,
                due="", published="", cancelled=False, complete=False, selective=False, rows=[], total=0)


def metal(url, text):
    if not re.fullmatch(r"https://etp\.metal-it\.ru/trades/\d+/?", url):
        raise ValueError("Нужна прямая ссылка Металл-ИТ /trades/…")
    lines = [" ".join(x.split()) for x in re.split(r"[\n\t]", text) if x.strip()]
    title = re.search(r"^(\d+-ТТ)\s*(.+)", "\n".join(lines), re.M)
    if not title or "Организатор" not in lines or "Окончание приема предложений" not in lines:
        raise ValueError("Скопируйте извещение целиком с номером, организатором и сроком")
    i = lines.index("Организатор")+1
    buyer = next((x for x in lines[i:i+2] if len(x) > 1), "")
    def field(label):
        pos = lines.index(label)+1 if label in lines else len(lines)
        return lines[pos][:500] if pos < len(lines) else ""
    fields = {k: field(k) for k in ("Условия оплаты", "Условия поставки", "Гарантийный срок",
                                      "Окончание приема предложений") if field(k)}
    n = notice(title[1], title[2], buyer, url, fields)
    try:
        stamp = datetime.strptime(field("Окончание приема предложений"), "%d.%m.%Y %H:%M (%z)")
    except ValueError as exc:
        raise ValueError("Проверьте дату и смещение UTC в скопированном тексте") from exc
    n["due"] = stamp.astimezone(clock.MSK).isoformat()
    if not any(x.lower().replace("ё","е") == "прием заявок" for x in lines):
        n["due"] = ""
        fields["Статус"] = "Приём не подтверждён. Сверьте на ЭТП"
    if "Дата поставки" in lines and "Условия подачи предложений" in lines:
        rows = lines[lines.index("Дата поставки")+1:lines.index("Условия подачи предложений")]
        proposed = []
        for i in range(0, len(rows), 9):
            chunk = rows[i:i+9]
            if len(chunk) != 9 or chunk[0] != str(len(proposed)+1) or not re.fullmatch(
                    r"\d{1,8}(?:[.,]\d{1,6})?", chunk[3]) or not re.fullmatch(r"\d\d\.\d\d\.\d{4}", chunk[8]):
                break
            proposed.append(dict(no=chunk[0], name=(chunk[1]+" · "+chunk[2])[:512],
                                 qty=float(chunk[3].replace(",",".")), unit=chunk[4][:16]))
        else:
            if proposed and len(proposed) <= 500:
                n["rows"] = proposed
                fields["Поставка по строкам"] = ", ".join(sorted(set(rows[8::9])))[:500]
                fields["Проверка"] = "Черновик по видимым строкам. Сверьте характеристики и полный состав."
    n["preview"] = True
    n["fields"]["Источник"] = "Текст ЭТП, внесён сотрудником"
    return n


def fetch(channel):
    with httpx.stream("GET", FEEDS[channel][1], timeout=15, follow_redirects=False) as r:
        r.raise_for_status()
        data = bytearray()
        for part in r.iter_bytes():
            data.extend(part)
            if len(data) > 6000000:
                raise ValueError("Превышен размер витрины")
    return html.fromstring(data.decode("utf-8"))


def entries(channel, doc):
    buyer, url = FEEDS[channel]
    if channel == "Bidzaar":
        for a in doc.xpath('//a[starts-with(@href,"/app/process/light/")]'):
            href = a.get("href")
            if not re.fullmatch(r"/app/process/light/[a-f0-9-]{36}", href):
                raise ValueError("Изменился адрес Bidzaar")
            names = a.xpath('.//div[@class="name"]')
            if not names:
                raise ValueError("Нет предмета закупки")
            stamp = " ".join(src.clean(x) for x in a.xpath('.//div[@class="status" or @class="date"]'))
            yield notice(href.split("/")[-1], src.clean(names[0]), buyer, urljoin(url, href),
                         {"Витрина • срок требует сверки": stamp[:300] or "Нет даты"})
    else:
        for tr in doc.xpath("//tr"):
            if channel == "Павлик":
                cells = [src.clean(td) for td in tr.xpath("./th|./td")]
                if len(cells) == 4 and cells[0].isdigit():
                    yield notice(cells[0], cells[2], buyer, src.ROOT + "/market/view.html?id=" + cells[0],
                                 {"Дата витрины • не подтверждена": cells[3]})
            else:
                links = tr.xpath('.//a[contains(@href,"/tender-")]')
                if links:
                    address, number = src.canonical(urljoin(url, links[0].get("href")))
                    yield notice(number, src.clean(tr), buyer, address, {})


def scan(channel, terms):
    items = list(entries(channel, fetch(channel)))
    if not items:
        raise ValueError("Нет распознаваемых карточек: проверьте доступ и разметку")
    return {n["number"]: n for n in items if any(t.casefold() in n["title"].casefold() for t in terms)}
