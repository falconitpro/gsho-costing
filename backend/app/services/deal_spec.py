"""D-239: ИИ читает файлы клиента (ТЗ, тендерная документация, письмо-запрос) и предлагает:
- при заведении сделки — тип техники, количество, объект, регион, срок КП (`prefill`);
- в позиции — «Требования заказчика» по строкам шаблона типа техники и недостающие параметры (`requirements`).

Правила те же, что для договоров (D-232): ИИ ничего не сохраняет — форма заполняет только пустые поля, таблицу человек
проверяет и сохраняет обычной кнопкой. Числа предложенного требования должны быть в тексте файла, иначе — «не подтверждено».
Сканы и фото — задача «Распознавание сканов ТЗ клиента» (Vision OCR или российская модель), разбор — «Распознавание ТЗ клиента».
"""
from __future__ import annotations

import os
import re
from datetime import date
from typing import Any, Optional

from .contract_recognize import OCR_MAX_PAGES, _nums, _quote_ok, file_text, page_images

MAX_CHARS = 60000
SPEC_EXT = (".docx", ".pdf", ".xlsx", ".xlsm", ".xls", ".csv", ".txt", ".eml", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")


def is_spec(name: str) -> bool:
    return (name or "").lower().endswith(SPEC_EXT)


def _table_text(path: str) -> str:
    try:
        from .tech_params_service import read_table
        rows = read_table(path, os.path.basename(path))
    except Exception:   # noqa: BLE001
        return ""
    out = []
    for sh in rows if isinstance(rows, list) else []:
        for r in (sh.get("rows") if isinstance(sh, dict) else sh) or []:
            cells = [str(c).strip() for c in (r or []) if c not in (None, "")]
            if cells:
                out.append(" | ".join(cells))
    return "\n".join(out)


def _eml_text(path: str) -> str:
    """Письмо .eml: тема и текст (HTML — без разметки). Вложения не читаются — их загружают отдельными файлами."""
    from email import policy
    from email.parser import BytesParser
    try:
        with open(path, "rb") as f:
            msg = BytesParser(policy=policy.default).parse(f)
    except Exception:   # noqa: BLE001
        return ""
    parts = [f"Тема: {msg.get('subject', '')}", f"От: {msg.get('from', '')}"]
    body = msg.get_body(preferencelist=("plain", "html"))
    if body is not None:
        t = body.get_content()
        if body.get_content_subtype() == "html":
            t = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", t))
            t = re.sub(r"[ \t]+", " ", re.sub(r"&nbsp;", " ", t))
        parts.append(t)
    return "\n".join(parts)


def read_text(db, user_id: Optional[str], path: str) -> tuple[str, int]:
    """Текст файла клиента: DOCX/PDF/таблица/письмо напрямую, скан или фото — распознаванием. → (текст, страниц распознано)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".doc":
        raise ValueError("Старый формат Word (.doc) — сохраните файл как .docx или PDF")
    text = (_table_text(path) if ext in (".xlsx", ".xlsm", ".xls", ".csv") else _eml_text(path) if ext == ".eml" else file_text(path))
    if len(text.strip()) >= 200:
        if ext != ".pdf":
            return text, 0
        return _mixed_pdf_text(db, user_id, path, text)
    imgs = page_images(path, OCR_MAX_PAGES)
    if not imgs:
        return text, 0
    parts = [_ocr(db, user_id, imgs[i:i + 3]) for i in range(0, len(imgs), 3)]
    return "\n".join(parts), len(imgs)


OCR_PROMPT = ("Это страницы технического задания или запроса клиента на горную технику. Перепиши текст дословно, "
              "сохраняя таблицы построчно (параметр | значение), числа и единицы измерения. Нечитаемое — [неразборчиво]. Только текст.")
SCAN_PAGE_CHARS = 40   # страница PDF с меньшим текстовым слоем, но с изображением, считается сканом


def _ocr(db, user_id: Optional[str], imgs: list[tuple[str, bytes]]) -> str:
    from . import ai_gateway as gw
    return gw.llm_for(db, user_id, "deal_ocr").vision(OCR_PROMPT, imgs).text or ""


def scan_pages(path: str) -> list[int]:
    """Номера страниц PDF (с 0), где почти нет текстового слоя, но есть изображение, — вставленные сканы."""
    try:
        import pymupdf
        with pymupdf.open(path) as pdf:
            return [i for i, page in enumerate(pdf) if len(page.get_text().strip()) < SCAN_PAGE_CHARS and page.get_images()]
    except Exception:   # noqa: BLE001 — повреждённый файл читается как есть
        return []


def _mixed_pdf_text(db, user_id: Optional[str], path: str, text: str) -> tuple[str, int]:
    """PDF, где часть страниц — текст, часть — скан: сканы распознаются и встают на своё место.
    Раньше при ≥200 символах текста сканы молча пропадали, и требования со скан-страниц не попадали в опросник."""
    scans = scan_pages(path)
    if not scans:
        return text, 0
    import pymupdf
    with pymupdf.open(path) as pdf:
        pages = [page.get_text() for page in pdf]
        todo = scans[:OCR_MAX_PAGES]
        for i in todo:
            img = ("image/jpeg", pdf[i].get_pixmap(dpi=150).tobytes("jpeg"))
            pages[i] = f"[Страница {i + 1}, распознано со скана]\n" + _ocr(db, user_id, [img])
        for i in scans[OCR_MAX_PAGES:]:
            pages[i] = f"[Страница {i + 1}: скан не распознан — превышен предел {OCR_MAX_PAGES} страниц, проверьте вручную]"
    return "\n".join(pages), len(todo)


def _num_tokens(s: Any) -> list[str]:
    return [d for d in re.findall(r"\d+(?:[.,]\d+)?", str(s or "")) if d not in ("0",)]


def _nums_ok(value: Any, text: str) -> bool:
    """Все числа значения встречаются в тексте файла (с учётом «1 350» и «2,5»/«2.5»)."""
    have = _nums(text) | {m.replace(",", ".") for m in re.findall(r"\d+[.,]\d+", text)} | {m.replace(".", ",") for m in re.findall(r"\d+[.,]\d+", text)}
    for d in _num_tokens(value):
        if d not in have and d.replace(",", ".") not in have and d.replace(".", ",") not in have:
            return False
    return True


# ------------------------------------------------------------------ заведение сделки

def prefill(db, user_id: Optional[str], text: str, machine_types: list[str]) -> dict:
    from . import ai_gateway as gw
    llm = gw.llm_for(db, user_id, "deal_spec")
    types = "; ".join(machine_types[:200]) or "—"
    raw = llm.complete_json(
        "Ты инженер по продажам горной техники. Читаешь запрос или техническое задание клиента и выписываешь только то, что в нём есть. Отвечай только JSON.",
        f"Типы техники в CRM: {types}\n\nФайл клиента:\n<<<\n{text[:MAX_CHARS]}\n>>>\n\n"
        "Верни JSON: {\"machine_type\": точное название из списка типов CRM или \"\" если не подходит ни один, "
        "\"machine_type_text\": как техника названа в файле, \"qty\": количество единиц (число) или null, "
        "\"site\": объект/месторождение/рудник поставки или \"\", \"region\": регион или \"\", "
        "\"kp_due\": срок подачи предложения ГГГГ-ММ-ДД или \"\", \"summary\": 1–2 предложения — что нужно клиенту, "
        "\"quotes\": {поле: дословная фраза файла}}. Ничего не придумывай.", max_tokens=1500)
    if not isinstance(raw, dict):
        raise ValueError("Модель вернула не JSON — повторите")
    mt = str(raw.get("machine_type") or "").strip()
    if mt and mt not in machine_types:
        low = {t.lower(): t for t in machine_types}
        mt = low.get(mt.lower(), "")
    qty = raw.get("qty")
    try:
        qty = int(float(str(qty).replace(",", "."))) if qty not in (None, "") else None
    except ValueError:
        qty = None
    if qty is not None and (qty < 1 or qty > 500 or not re.search(
            rf"(количеств\w*[^.\n\d]{{0,30}}\b{qty}\b)|(\b{qty}\s*(\(|ед\.|единиц|шт|машин|комплект))", text, re.I)):
        qty = None                                        # количество не из файла (рядом нет «количество»/«шт»/«ед.») — не предлагаем
    due = str(raw.get("kp_due") or "")[:10]
    try:
        due = date.fromisoformat(due).isoformat() if due else ""
    except ValueError:
        due = ""
    if due:
        d = date.fromisoformat(due)
        if not any(f in text for f in (d.strftime("%d.%m.%Y"), d.strftime("%d.%m.%y"), d.isoformat())):
            due = ""
    return {"machine_type": mt, "machine_type_text": str(raw.get("machine_type_text") or "")[:120], "qty": qty,
            "site": str(raw.get("site") or "")[:200], "region": str(raw.get("region") or "")[:120], "kp_due": due,
            "summary": str(raw.get("summary") or "")[:600], "model": getattr(llm, "model", "")}


# ------------------------------------------------------------------ требования позиции

def requirements(db, user_id: Optional[str], text: str, rows: list[dict]) -> dict:
    """rows — строки таблицы позиции [{no, name_ru, unit, customer_requirement_ru, section}].
    → {proposals: [{no, name, unit, current, value, quote, verified, note}], extra: [{name, unit, value, quote, verified, section}]}"""
    from . import ai_gateway as gw
    llm = gw.llm_for(db, user_id, "deal_spec")
    lst = "\n".join(f"{r['no']}. {r['name_ru']}" + (f" ({r['unit']})" if r.get("unit") else "") for r in rows if (r.get("name_ru") or "").strip())
    raw = llm.complete_json(
        "Ты инженер по горной технике. Переносишь требования заказчика из технического задания в таблицу параметров. "
        "Только то, что написано в ТЗ, без догадок и пересчётов. Отвечай только JSON.",
        f"Таблица параметров позиции (номер. параметр (единица)):\n{lst}\n\nТехническое задание клиента:\n<<<\n{text[:MAX_CHARS]}\n>>>\n\n"
        "Верни JSON {\"rows\": [{\"no\": номер строки таблицы, \"requirement\": требование заказчика кратко, как в ТЗ (например «не менее 14 т», "
        "«Cummins или эквивалент»), \"quote\": дословная фраза ТЗ}], "
        "\"extra\": [{\"name\": параметр, которого нет в таблице, \"unit\": единица, \"requirement\": требование, \"quote\": фраза ТЗ}]}. "
        "Строки без требования в ТЗ не включай. В extra — только технические требования к машине (не сроки, не оплата, не документы).",
        max_tokens=6000)
    if not isinstance(raw, dict):
        raise ValueError("Модель вернула не JSON — повторите")
    tn = re.sub(r"\s+", " ", text).lower()
    by_no = {int(r["no"]): r for r in rows if str(r.get("no", "")).isdigit() or isinstance(r.get("no"), int)}
    props, seen = [], set()
    for it in raw.get("rows") or []:
        if not isinstance(it, dict):
            continue
        try:
            no = int(it.get("no"))
        except (TypeError, ValueError):
            continue
        r = by_no.get(no)
        val = str(it.get("requirement") or "").strip()[:500]
        if r is None or not val or no in seen:
            continue
        seen.add(no)
        quote = str(it.get("quote") or "")[:500]
        ok = _nums_ok(val, text) and (_quote_ok(quote, tn) or not _num_tokens(val))
        cur = (r.get("customer_requirement_ru") or "").strip()
        if cur == val:
            continue
        props.append({"no": no, "name": r.get("name_ru", ""), "unit": r.get("unit", ""), "current": cur, "value": val, "quote": quote,
                      "verified": bool(ok), "note": "" if ok else "числа требования не найдены в ТЗ — проверьте"})
    extra = []
    names = {(r.get("name_ru") or "").strip().lower() for r in rows}
    for it in raw.get("extra") or []:
        if not isinstance(it, dict):
            continue
        name, val = str(it.get("name") or "").strip()[:200], str(it.get("requirement") or "").strip()[:500]
        if not name or not val or name.lower() in names:
            continue
        names.add(name.lower())
        quote = str(it.get("quote") or "")[:500]
        ok = _nums_ok(val, text) and (_quote_ok(quote, tn) or not _num_tokens(val))
        extra.append({"name": name, "unit": str(it.get("unit") or "")[:40], "value": val, "quote": quote, "verified": bool(ok),
                      "section": "Дополнительные параметры", "note": "" if ok else "числа требования не найдены в ТЗ — проверьте"})
    return {"proposals": props, "extra": extra[:40], "model": getattr(llm, "model", "")}
