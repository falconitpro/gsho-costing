"""Локальная сверка старых ответов. Только чтение, без создания фиктивных загрузок."""

import re
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook
from sqlalchemy import select

from .. import adapters
from ..models import Attachment
from . import tech_sources
from .file_scanner import zip_guard

CELL = re.compile(
    r"(?:(?P<label>[A-Z]{1,3})(?P<n>[1-9]\d{0,5}) → )?(?P<cell>[A-Z]{1,3}(?P<row>[1-9]\d{0,5}))"
)


def location(source):
    parts = (source or "").split(" · ")
    if len(parts) < 3 or not parts[0].lower().endswith(".xlsx") or not parts[1].strip():
        return None
    m = CELL.fullmatch(parts[2])
    if not m or (
        m["label"] and (m["n"] != m["row"] or m["cell"] == m["label"] + m["n"])
    ):
        return None
    return parts[0], parts[1], m["cell"]


def norm(s):
    return " ".join((s or "").split())


def workbook(path, name, digest):
    with open(path, "rb") as fh:
        if zip_guard(fh, name):
            raise ValueError("Неподходящий архив")
    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    formulas = set()
    try:
        if len(book.worksheets) > 30:
            raise ValueError("Слишком много листов")
        budget = 500_000
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            if (
                not sheet.max_row
                or not sheet.max_column
                or sheet.max_column > 256
                or sheet.max_row > 10000
            ):
                raise ValueError("Проверьте размер листа")
            budget -= sheet.max_row * sheet.max_column
            if budget < 0:
                raise ValueError("Слишком много ячеек")
            for index, cells in enumerate(sheet.iter_rows(), 1):
                if any(c.data_type in ("f", "e") for c in cells):
                    formulas.add((sheet.title, str(index)))
    finally:
        book.close()
    details = {}
    lines, _ = tech_sources.office(str(path), name, False, details)
    result = defaultdict(list)
    for origin, line in lines:
        loc = location(origin)
        if not loc:
            continue
        info = details.get(origin, {})
        row = CELL.fullmatch(loc[2])["row"]
        caution = bool(
            info.get("note") or info.get("chineseOnly") or (loc[1], row) in formulas
        )
        result[loc].append((origin, line, info.get("original") or "", caution))
    return digest, result


def collect(db, p, rows):
    wanted = {
        loc[0]
        for r in rows.values()
        if (a := r.get("answer"))
        and not a.get("upload")
        and a.get("origin") == "draft"
        and (loc := location(a.get("file")))
    }
    if not wanted:
        return {}
    found = defaultdict(list)
    for att in db.scalars(
        select(Attachment).where(
            Attachment.deal_id == p.deal_id,
            Attachment.entity == "position",
            Attachment.entity_id == p.id,
            Attachment.category == "tech_incoming",
            Attachment.file_name.in_(sorted(wanted)),
        )
    ):
        found[att.file_name].append(att)
    results = {}
    for i, (name, files) in enumerate(sorted(found.items())):
        if len({f.sha256 for f in files}) != 1:
            results[name] = "Различаются версии одноимённого файла"
            continue
        if any(f.scan_status != "clean" for f in files):
            results[name] = "Нет успешной проверки файла"
            continue
        att = files[0]
        if i >= 6 or not 0 < att.size <= 8_000_000:
            results[name] = "Превышен лимит сверки архивных файлов"
            continue
        try:
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "answer.xlsx"
                adapters.storage().download(att.storage_path, str(path))
                if (
                    path.stat().st_size != att.size
                    or sha256(path.read_bytes()).hexdigest() != att.sha256
                ):
                    results[name] = "Контрольная сумма файла изменилась"
                    continue
                results[name] = workbook(path, name, att.sha256)
        except Exception:  # noqa: BLE001 - отказ хранилища или парсера исключает файл из подборки
            results[name] = "Не удалось прочитать файл из архива позиции"
    return results


def addresses(rows):
    result = defaultdict(list)
    for r in rows.values():
        result[location((r.get("answer") or {}).get("file"))].append(r)
    return result


def compatible(group, value, risks):
    from .tech_evidence import issue
    from .tech_matching import preview
    from .tech_quality import diagnose

    if len({norm(o.get("unit")).casefold() for o in group if o.get("unit")}) > 1:
        return False
    for other in group:
        ans = other["answer"]
        if (
            norm(ans.get("value")) != norm(value)
            or issue(other)
            or other.get("key") in risks
            or ans.get("confirmation") == "Нет / 否"
            or other.get("derived")
            or any(n["field"] != "hint" for n in diagnose(other))
            or any(
                other.get(k)
                for k in (
                    "critical",
                    "decision",
                    "blocked",
                    "internal",
                    "follow_call",
                    "dependency_review",
                    "proposal_draft",
                )
            )
            or (
                other.get("requirement")
                and (preview(other) or {}).get("result") not in ("match", "fact")
            )
        ):
            return False
    return True


def recover(r, archive, counts, risks):
    """Возвращает копию для проверки, происхождение и объяснение. Не редактирует карту."""
    a = r.get("answer") or {}
    loc = location(a.get("file"))
    if not loc or a.get("origin") != "draft":
        return r, None, "Нет точной ссылки на лист и ячейку XLSX"
    shared = len(counts[loc]) > 1
    if shared and not compatible(counts[loc], a["value"], risks):
        return r, None, "Проверить связанные требования по одной ячейке"
    return verify_cell(r, archive, loc, len(counts[loc]))


def verify_cell(r, archive, loc, links=1):
    """Check the original cell independently of semantic compatibility of the target rows."""
    a = r["answer"]
    if location(a.get("file")) != loc or a.get("origin") != "draft":
        return r, None, "Проверьте источник ответа"
    shared = links > 1
    record = archive.get(loc[0])
    if isinstance(record, str):
        return r, None, record
    evidence = (a.get("evidence") or "").strip()
    quote = evidence.split("\n", 1)[0]
    label, sep, value = quote.partition(" | ")
    if evidence and (
        not sep or not label.strip() or norm(value) != norm(a.get("value"))
    ):
        return r, None, "Цитата не совпадает со значением карты"
    if record is None:
        if (
            shared
            or not evidence
            or " → " not in a["file"].split(" · ")[2]
            or norm(label).casefold() != norm(r.get("name")).casefold()
        ):
            return r, None, "Нет оригинала и однозначной цитаты с названием поля"
        return r, {"kind": "quote", "location": list(loc), "text": evidence}, ""
    digest, table = record
    hits = table.get(loc, [])
    if len(hits) != 1:
        return r, None, "Ячейка не найдена однозначно в архиве"
    origin, line, original, caution = hits[0]
    title, sep, raw = line.partition(" | ")
    if caution:
        return r, None, "Проверить формулу, примечание или язык оригинала"
    if (
        not sep
        or norm(raw) != norm(a.get("value"))
        or (quote and norm(quote) != norm(line))
    ):
        return r, None, "Архив и карта расходятся по названию или значению"
    if (
        " → " in a["file"].split(" · ")[2]
        and a["file"].split(" · ")[2] != origin.split(" · ")[2]
    ):
        return r, None, "Изменился адрес названия характеристики"
    if (not quote or shared) and norm(title).casefold() != norm(
        r.get("name")
    ).casefold():
        return r, None, "Проверить название восстановленной строки"
    if "\nОригинал:" in evidence and norm(evidence.split("\nОригинал:", 1)[1]) != norm(
        original
    ):
        return r, None, "Изменился исходный текст ответа"
    return (
        {**r, "answer": {**a, "evidence": evidence or line}},
        {
            "kind": "archive",
            "location": list(loc),
            "sha": digest,
            "links": links,
        },
        "",
    )
