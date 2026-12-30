"""СД-10/11. Только открытые страницы; без сессий и переходов на другие адреса."""

import re
from datetime import date
from hashlib import sha256
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import UUID

import httpx
from lxml import etree, html

SUD = "https://sudact.ru"
GROUPS = {
    "arbitral": "Арбитражные суды",
    "vsrf": "Верховный суд",
    "regular": "Общая юрисдикция",
    "magistrate": "Мировые судьи",
}
TOPICS = {
    "po-dogovoru-postavki": "Поставка",
    "umenshenie-neustojki": "Снижение неустойки",
    "vzyskanie-ubytkov": "Взыскание убытков",
    "upushennaya-vygoda": "Упущенная выгода",
    "priznanie-sdelki-nedejstvitelnoj": "Недействительность сделок",
    "iskovaya-davnost-po-srokam-davnosti": "Исковая давность",
    "poruchitelstvo": "Поручительство",
    "po-dogovoru-podryada": "Подряд",
    "neosnovatelnoe-obogashenie-vzyskanie-neosnovatelno": "Неосновательное обогащение",
    "mnimye-sdelki": "Мнимые сделки",
    "pritvornaya-sdelka": "Притворные сделки",
    "zloupotreblenie-pravom": "Злоупотребление правом",
    "po-doverennosti": "Доверенности",
    "po-dogovoru-arendy": "Аренда",
}
NUMBER = re.compile(
    r"(?<![А-ЯA-Z0-9/])(?:[АA]\s?\d{1,3}|[0-9]{1,3}(?:-[А-ЯA-Z]{1,4})?)\s*[-–]\s*\d{1,10}/\d{4}(?![\d/])",
    re.IGNORECASE,
)


def norm(number):
    return re.sub(r"\s", "", number.upper().replace("–", "-").replace("A", "А"))


def canonical(raw):
    u = urlsplit(raw.strip())
    if u.scheme != "https" or u.fragment and len(u.fragment) > 128:
        raise ValueError("Нужна открытая ссылка HTTPS")
    if u.netloc == "sudact.ru" and re.fullmatch(
        r"/(?:arbitral|vsrf|regular|magistrate)/doc/[a-zA-Z0-9_-]{4,64}/?", u.path
    ):
        return SUD + u.path.rstrip("/") + "/"
    if u.netloc == "kad.arbitr.ru" and re.fullmatch(
        r"/card/[0-9a-f-]{36}/?", u.path, re.IGNORECASE
    ):
        return "https://kad.arbitr.ru/Card/" + str(UUID(u.path.split("/")[2]))
    if (
        re.fullmatch(r"[a-z0-9-]{1,70}\.sudrf\.ru", u.netloc)
        and u.path == "/modules.php"
    ):
        q = dict(parse_qsl(u.query, keep_blank_values=True, max_num_fields=20))
        allowed = {
            "case_id",
            "case_uid",
            "delo_id",
            "srv_num",
            "new",
            "_uid",
            "_deloId",
            "_caseType",
            "_new",
            "_hideJudge",
        }
        if (
            q.pop("name", "") == "sud_delo"
            and q.pop("name_op", "") == "case"
            and (q.get("case_id") or q.get("_uid"))
            and all(
                k in allowed and re.fullmatch("[0-9a-fA-F-]{0,40}", v)
                for k, v in q.items()
            )
        ):
            return (
                "https://"
                + u.netloc
                + "/modules.php?name=sud_delo&name_op=case&"
                + urlencode(q)
            )
    raise ValueError("Нужна карточка КАД, суда sudrf.ru или текст акта СудАкт")


def page(url):
    try:
        with httpx.stream("GET", url, follow_redirects=False, timeout=8) as r:
            r.raise_for_status()
            data = bytearray()
            for b in r.iter_bytes():
                data.extend(b)
                if len(data) > 3500000:
                    raise ValueError("Слишком большая страница")
            encoding = (
                "cp1251"
                if b"1251" in bytes(data[:2048]).lower()
                or "1251" in r.headers.get("content-type", "")
                else "utf-8"
            )
            doc = html.fromstring(bytes(data).decode(encoding, "replace"))
            for node in doc.xpath("//script|//style|//noscript|//iframe"):
                node.drop_tree()
            return doc
    except (httpx.HTTPError, etree.ParserError, UnicodeError):
        raise ValueError("Источник не отдал страницу. Проверьте её вручную")


def clean(node):
    return " ".join(" ".join(node.itertext()).split())


def index(topic, page_no):
    if topic not in TOPICS or not 1 <= page_no <= 50:
        raise ValueError("Проверьте тему и страницу")
    url = (
        SUD
        + "/practice/"
        + topic
        + "/"
        + ("?page=" + str(page_no) if page_no > 1 else "")
    )
    doc = page(url)
    found = {}
    for a in doc.xpath("//a[contains(@href,'/doc/')]"):
        try:
            href = canonical(SUD + a.get("href", ""))
        except ValueError:
            continue
        li = a.xpath("ancestor::li[1]")
        found[href] = {
            "title": clean(a)[:350],
            "url": href,
            "group": GROUPS[href.split("/")[3]],
            "excerpt": clean(li[0])[:650] if li else "",
        }
    if not found:
        raise ValueError("Подборка не распознана. Откройте источник вручную")
    return {"url": url, "items": list(found.values())[:20]}


def published_day(title):
    months = [
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    ]
    found = re.search(r"\bот\s+(\d{1,2})\s+([а-я]+)\s+(\d{4})\b", title.lower())
    if found:
        try:
            return date(
                int(found[3]), months.index(found[2]) + 1, int(found[1])
            ).isoformat()
        except ValueError:
            pass
    return ""


def decision(raw):
    url = canonical(raw)
    if not url.startswith(SUD + "/"):
        raise ValueError("Для импорта нужен текст решения на СудАкт")
    doc = page(url)
    headers = doc.xpath("//h1")
    rules = doc.xpath("//hr[contains(@class,'hr-h1')]")
    if not headers or not rules:
        raise ValueError(
            "Текст не распознан. Сверьте источник и внесите фрагмент вручную"
        )
    rule = rules[0]
    parts = [rule.tail or ""]
    for n in rule.itersiblings():
        if "h-col1-spacer" in (n.get("class") or "") or "footer_adv" in (
            n.get("class") or ""
        ):
            break
        if n.tag == "h3" and clean(n).startswith(
            ("Суд:", "Истцы:", "Ответчики:", "Судьи дела:", "Судебная практика по")
        ):
            break
        if n.tag == "div" and clean(n).startswith("Судебная практика по"):
            break
        if isinstance(n.tag, str):
            parts.extend([clean(n), n.tail or ""])
    body = " ".join(" ".join(parts).split())
    if len(body) < 120:
        raise ValueError("Текст акта недоступен")
    title = clean(headers[0])
    courts = doc.xpath("//div[@class='b-justice']/a")
    num = NUMBER.search(title + " " + body[:1200])
    return {
        "url": url,
        "title": title[:400],
        "court": clean(courts[0])[:400] if courts else "",
        "day": published_day(title),
        "number": norm(num.group()) if num else "",
        "group": GROUPS[url.split("/")[3]],
        "text": body[:120000],
        "partial": len(body) > 120000,
    }


def events(raw, number):
    url = canonical(raw)
    if url.startswith(SUD + "/"):
        act = decision(url)
        if not act["number"] or norm(number) != act["number"]:
            raise ValueError("Номер акта не совпадает с номером дела")
        fingerprint = sha256(act["text"].encode()).hexdigest()[:16]
        return [act["title"] + " · версия " + fingerprint + " · " + act["text"][-350:]]
    doc = page(url)
    if norm(number) not in {
        norm(m.group()) for m in NUMBER.finditer(clean(doc)[:15000])
    }:
        raise ValueError("Не удалось подтвердить номер дела. Проверьте источник")
    rows = []
    for node in doc.xpath(
        "//tr[td]|//*[contains(@class,'b-chrono-item') or contains(@class,'b-case-instance')]"
    ):
        value = clean(node)
        if re.search(r"\d\d[.]\d\d[.]\d{4}", value) and re.search(
            r"заседан|определени|рассмотр|решени|поступ|назнач|передач|приговор|отлож|направл|жалоб|объявл|приостанов|регистрац|заявлен|принят|постановлен|производств",
            value,
            re.IGNORECASE,
        ):
            rows.append(value[:700])
    if not rows:
        raise ValueError("Хронология недоступна без браузера. Сверьте вручную")
    return list(dict.fromkeys(rows))[-100:]
