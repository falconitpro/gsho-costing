"""Fail closed on anything outside the numbered, single-line pilot format."""
import re


class NeedsReview(ValueError):
    pass


ROW = re.compile(
    r"(?P<id>L[1-9]\d*)\. [^\n]+?\. Количество: "
    r"(?:(?P<qty>[1-9]\d*) шт\.|объём сообщим позже); "
    r"(?:сервис до (?P<hours>\d+) м·ч|(?P<none>сервис не требуется)|условия сервиса уточняются)\. "
    r"(?P<req>\S.*)\."
)
ANSWER = re.compile(r"(L[1-9]\d*)(?: / [^:\n]+)?:\s*(\S.*)")
STATUSES = {"ok", "deviation", "unknown", "conflict", "local"}


def numbered(text, pattern):
    rows = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = pattern.fullmatch(line)
        if not m:
            if rows or re.search(r"\bL\d+", line):
                raise NeedsReview("Неоднозначная граница строки или неподдерживаемый формат")
            continue
        key = m.group(1)
        if key in rows:
            raise NeedsReview("Повтор идентификатора " + key)
        rows[key] = (line, m)
    if not rows:
        raise NeedsReview("Нет распознанных позиций")
    if set(rows) != {f"L{i}" for i in range(1, len(rows) + 1)}:
        raise NeedsReview("Разрыв в нумерации позиций")
    return rows


def questionnaire(text):
    rows = []
    for key, (line, m) in numbered(text, ROW).items():
        req = m["req"].strip()
        if not req or re.fullmatch(r"(?:Машина модели\s+)?[\w-]+", req, re.I):
            raise NeedsReview("Техническое требование отсутствует: " + key)
        rows.append(dict(id=key, qty=int(m["qty"]) if m["qty"] else None,
                         hours=int(m["hours"]) if m["hours"] else 0 if m["none"] else None,
                         requirement=req, source_line=line))
    return rows


def factory_lines(text, rows):
    lines = {k: line for k, (line, _) in numbered(text, ANSWER).items()}
    if set(lines) != {r["id"] for r in rows}:
        raise NeedsReview("Идентификаторы ТЗ и ответа не совпадают")
    return lines


def check_review(review, lines):
    if not isinstance(review, list) or len(review) != len(lines):
        raise NeedsReview("Неполная оценка")
    seen = set()
    for item in review:
        if not isinstance(item, dict):
            raise NeedsReview("Некорректная оценка")
        key, quote = item.get("id"), item.get("quote")
        if (not isinstance(key, str) or key not in lines or key in seen
                or not isinstance(item.get("disposition"), str)
                or item["disposition"] not in STATUSES or quote != lines[key]):
            raise NeedsReview("Статус или цитата не привязаны к своей полной строке")
        seen.add(key)
    return review
