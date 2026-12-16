"""D-232: распознавание договора ИИ — текст из файла договора (DOCX, PDF, скан или фото) → предложения для полей карточки.

Правила (решение владельца 01.12.2026, документ «ИИ-помощник…», раздел «Юридический блок»):
- ИИ ничего не сохраняет: возвращаются предложения; человек отмечает поля и применяет их обычным сохранением карточки
  (с теми же правами и проверками, что при ручной правке);
- у каждого поля — цитата из договора; числа и даты, которых нет в цитате или в тексте договора, помечаются «не подтверждено»
  и по умолчанию не отмечаются;
- сканы — мультимодальной моделью (задача «Распознавание сканов договоров»), поля — задачей «Распознавание договора и заполнение карточки».
"""
from __future__ import annotations

import json
import os
import re
from datetime import date
from typing import Any, Optional

TEXT_KINDS = ("signed_scan", "for_signing", "draft", "edo", "other")   # из чего берём текст: подписанное → на подпись → проект
OCR_MAX_PAGES = 15
MAX_CHARS = 60000

FIELD_TITLES = {
    "cp_number": "Номер у контрагента", "title": "Название", "subject": "Предмет", "cp_name": "Контрагент", "cp_inn": "ИНН контрагента",
    "signed_on": "Дата подписания", "effective_from": "Действует с", "valid_to": "Действует до", "auto_renew": "Автопролонгация",
    "amount": "Сумма", "currency": "Валюта", "vat_mode": "НДС", "vat_rate": "Ставка НДС, %", "price_type": "Вид цены", "fx_clause": "Валютная оговорка",
    "payment_terms": "График оплат", "performance_terms": "Сроки исполнения", "penalties": "Неустойки", "liability_cap_pct": "Предел ответственности, % цены",
    "warranty": "Гарантия", "law": "Право и споры", "security": "Обеспечение",
}


def file_text(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".doc", ".docx"):
            from docx import Document
            from .legacy_word import document
            d = document(path) if ext == ".doc" else Document(path)
            parts = []
            for block in d.iter_inner_content():   # в порядке документа: таблица остаётся под своим заголовком
                if hasattr(block, "rows"):
                    for row in block.rows:
                        parts.append(" | ".join(c.text for c in row.cells))
                else:
                    parts.append(block.text)
            return "\n".join(x for x in parts if x.strip())
        if ext == ".pdf":
            import pymupdf
            with pymupdf.open(path) as pdf:
                return "\n".join(page.get_text() for page in pdf)
        if ext in (".txt",):
            with open(path, encoding="utf-8", errors="ignore") as f:
                return f.read()
    except Exception:   # noqa: BLE001 — повреждённый файл не мешает
        return ""
    return ""


def page_images(path: str, max_pages: int = OCR_MAX_PAGES) -> list[tuple[str, bytes]]:
    import io
    ext = os.path.splitext(path)[1].lower()
    out: list[tuple[str, bytes]] = []
    try:
        if ext == ".pdf":
            import pymupdf
            with pymupdf.open(path) as pdf:
                for page in pdf:
                    if len(out) >= max_pages:
                        break
                    out.append(("image/jpeg", page.get_pixmap(dpi=150).tobytes("jpeg")))
        elif ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".heic"):
            from PIL import Image
            img = Image.open(path)
            img.thumbnail((2000, 2000))
            b = io.BytesIO()
            img.convert("RGB").save(b, "JPEG", quality=85)
            out.append(("image/jpeg", b.getvalue()))
    except Exception:   # noqa: BLE001
        return out
    return out


def pick_file(files: list[dict], file_id: Optional[str]) -> Optional[dict]:
    if file_id:
        return next((f for f in files if f.get("id") == file_id), None)
    for kind in TEXT_KINDS:
        cand = [f for f in files if f.get("kind") == kind]
        if cand:
            return sorted(cand, key=lambda f: str(f.get("uploaded_at") or ""))[-1]
    return None


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace(" ", " ")).strip().lower()


def _digits(s: Any) -> list[str]:
    return re.findall(r"\d+", str(s or "").replace(" ", "").replace(" ", ""))


def _quote_ok(quote: str, text_n: str) -> bool:
    q = _norm(quote)
    if len(q) < 6:
        return False
    if q in text_n:
        return True
    # цитата может быть чуть переформулирована — достаточно, чтобы 3/4 её слов шли в тексте
    words = [w for w in re.findall(r"\w+", q) if len(w) > 2]
    return bool(words) and sum(1 for w in words if w in text_n) >= max(3, int(len(words) * 0.75))


def _nums(s: str) -> set[str]:
    """Числа текста как отдельные токены; «1 350 000» — одно число."""
    return {re.sub(r"[ \u00a0]", "", m) for m in re.findall(r"\d{1,3}(?:[ \u00a0]\d{3})+(?!\d)|\d+", s or "")}


def _num_in(value: Any, quote: str, text: str) -> bool:
    """Все числа значения есть среди чисел договора (цитата модели не в счёт — её можно выдумать)."""
    ds = [d for d in _digits(value) if d != "0"]
    if not ds:
        return True
    have = _nums(text)
    return all(d in have for d in ds)


def _date_in(iso: str, quote: str, text: str) -> bool:
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return False
    mon = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
    hay = _norm((quote or "") + " " + text)
    return any(f in hay for f in (d.strftime("%d.%m.%Y"), d.strftime("%d.%m.%y"), d.isoformat(), f"{d.day} {mon[d.month - 1]} {d.year}",
                                   f"{d.day:02d} {mon[d.month - 1]} {d.year}", f"«{d.day:02d}» {mon[d.month - 1]} {d.year}", f"«{d.day}» {mon[d.month - 1]} {d.year}"))


def prompt(text: str, meta: dict) -> str:
    from .legal_contracts import EVENTS, PENALTY_REASONS, RATE_KINDS, PENALTY_BASES, CAP_KINDS, PERFORMANCE_CODES
    role = {"income": "мы — продавец/исполнитель, контрагент — покупатель/заказчик", "expense": "мы — покупатель/заказчик, контрагент — продавец/поставщик"}.get(meta.get("direction"), "")
    return (f"Договор. Наша сторона: {meta.get('own') or '—'} ({role or 'роль не указана'}).\n"
            f"Текст договора:\n<<<\n{text}\n>>>\n\n"
            "Извлеки условия договора. Для каждого поля верни объект {\"value\": …, \"quote\": \"дословная фраза договора, из которой взято значение\"}. "
            "Если условия в договоре нет — не включай поле. Ничего не придумывай и не пересчитывай.\n"
            "Поля и формат value:\n"
            "cp_number — номер договора у контрагента (строка); title — краткое название (вид договора и предмет); subject — предмет (1–2 предложения);\n"
            "cp_name — наименование контрагента как в договоре; cp_inn — ИНН контрагента (10 или 12 цифр);\n"
            "signed_on, effective_from, valid_to — даты ГГГГ-ММ-ДД; auto_renew — true/false;\n"
            "amount — общая цена договора числом без пробелов; currency — RUB|USD|EUR|CNY; vat_mode — included|on_top|none; vat_rate — число (20, 22, 0);\n"
            "price_type — fixed|by_spec|framework; fx_clause — текст валютной оговорки;\n"
            f"payment_terms — список платежей: [{{\"share_pct\": число или null, \"amount\": число или null, \"event\": одно из {list(EVENTS)}, "
            "\"offset_days\": число, \"offset_kind\": \"calendar|working\", \"via\": \"\"|\"lc\" (аккредитив), \"event_on\": \"ГГГГ-ММ-ДД для fixed_date\"}}];\n"
            f"performance_terms — сроки исполнения: [{{\"code\": одно из {list(PERFORMANCE_CODES)}, \"title\": \"как в договоре\", \"offset_days\": число, "
            "\"offset_kind\": \"calendar|working\", \"event\": событие-начало из списка выше, \"due_on\": \"ГГГГ-ММ-ДД, если срок — дата\"}}];\n"
            f"penalties — неустойки: [{{\"payer\": \"seller|buyer\", \"reason\": одно из {list(PENALTY_REASONS)}, \"rate_kind\": одно из {list(RATE_KINDS)}, "
            f"\"rate\": число, \"base\": одно из {list(PENALTY_BASES)}, \"grace_days\": число, \"cap_kind\": одно из {list(CAP_KINDS)}, \"cap_value\": число или null}}];\n"
            "liability_cap_pct — общий предел ответственности в % от цены (число);\n"
            "warranty — {\"months\": число, \"hours\": число или null, \"note\": \"с какого события и условия\"};\n"
            "law — {\"law\": \"применимое право\", \"court\": \"суд или арбитраж\", \"claim_days\": число — срок ответа на претензию, \"pre_trial\": true/false};\n"
            "security — {\"kind\": \"bank_guarantee|lc|retention\", \"amount\": число, \"currency\": \"…\", \"note\": \"условия\"}.\n"
            "Для списков quote — фраза основного пункта. Ответ — только JSON-объект {поле: {value, quote}}.")


def _map_payer(p: str, direction: str) -> str:
    """seller/buyer из договора → cp/us карточки (cp — контрагент платит нам)."""
    if direction == "income":
        return "us" if p == "seller" else "cp"
    if direction == "expense":
        return "cp" if p == "seller" else "us"
    return "cp"


def check_fields(raw: dict, text: str, c: Any) -> list[dict]:
    """Нормализация ответа модели и проверка по тексту договора → предложения [{field, title, current, value, quote, verified, note}]."""
    from .legal_contracts import EVENTS, PENALTY_REASONS, RATE_KINDS, PENALTY_BASES, CAP_KINDS, PERFORMANCE_CODES
    text_n = _norm(text)
    out: list[dict] = []
    for f, title in FIELD_TITLES.items():
        item = raw.get(f)
        if item is None:
            continue
        if not isinstance(item, dict) or "value" not in item:
            item = {"value": item, "quote": ""}
        v, quote = item.get("value"), str(item.get("quote") or "")[:600]
        if v in (None, "", [], {}):
            continue
        note, ok = "", _quote_ok(quote, text_n)
        try:
            if f in ("signed_on", "effective_from", "valid_to"):
                v = date.fromisoformat(str(v)[:10]).isoformat()
                ok = _date_in(v, "", text)
            elif f in ("amount", "vat_rate", "liability_cap_pct"):
                v = float(str(v).replace(" ", "").replace(" ", "").replace(",", "."))
                ok = _num_in(f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ""), quote, text) or _num_in(int(v), quote, text)
            elif f == "currency":
                v = str(v).upper()[:3]
                if v not in ("RUB", "USD", "EUR", "CNY", "KGS", "KZT"):
                    continue
            elif f == "vat_mode":
                if v not in ("included", "on_top", "none"):
                    continue
            elif f == "price_type":
                if v not in ("fixed", "by_spec", "framework"):
                    continue
            elif f == "auto_renew":
                v = bool(v)
            elif f == "cp_inn":
                v = re.sub(r"\D", "", str(v))
                ok = len(v) in (10, 12) and v in _nums(text)
                if not ok:
                    note = "ИНН не найден в тексте"
            elif f in ("cp_number", "title", "subject", "cp_name", "fx_clause"):
                v = str(v).strip()[:255 if f != "subject" else 2000]
                if f == "cp_number":
                    ok = _norm(v) in text_n
            elif f == "payment_terms":
                rows = []
                for r in v if isinstance(v, list) else []:
                    if not isinstance(r, dict):
                        continue
                    ev = r.get("event") if r.get("event") in EVENTS else "contract"
                    rows.append({"no": len(rows) + 1, "share_pct": _f(r.get("share_pct")), "amount": _f(r.get("amount")), "event": ev,
                                 "offset_days": int(_f(r.get("offset_days")) or 0), "offset_kind": "working" if r.get("offset_kind") == "working" else "calendar",
                                 "via": "lc" if r.get("via") == "lc" else "", **({"event_on": str(r.get("event_on"))[:10]} if ev == "fixed_date" and r.get("event_on") else {})})
                v = rows
                shares = [r["share_pct"] for r in rows if r["share_pct"] is not None]
                if shares and abs(sum(shares) - 100) > 0.5:
                    note, ok = f"сумма долей {sum(shares):g} % — не 100 %", False
                ok = ok and all(_num_in(r["share_pct"] if r["share_pct"] is not None else r["amount"], "", text) for r in rows)
            elif f == "performance_terms":
                rows = []
                for r in v if isinstance(v, list) else []:
                    if not isinstance(r, dict):
                        continue
                    rows.append({"code": r.get("code") if r.get("code") in PERFORMANCE_CODES else "other", "title": str(r.get("title") or "")[:200],
                                 "offset_days": int(_f(r.get("offset_days")) or 0), "offset_kind": "working" if r.get("offset_kind") == "working" else "calendar",
                                 "event": r.get("event") if r.get("event") in EVENTS else "contract", **({"fixed_on": str(r["due_on"])[:10]} if r.get("due_on") else {})})
                v = rows
                ok = ok and all(_num_in(r["offset_days"], "", text) for r in rows if r["offset_days"])
            elif f == "penalties":
                rows = []
                for r in v if isinstance(v, list) else []:
                    if not isinstance(r, dict):
                        continue
                    rows.append({"payer": _map_payer(str(r.get("payer") or ""), getattr(c, "direction", "none")),
                                 "reason": r.get("reason") if r.get("reason") in PENALTY_REASONS else "other",
                                 "rate_kind": r.get("rate_kind") if r.get("rate_kind") in RATE_KINDS else "pct_day", "rate": _f(r.get("rate")),
                                 "base": r.get("base") if r.get("base") in PENALTY_BASES else "overdue_amount", "grace_days": int(_f(r.get("grace_days")) or 0),
                                 "cap_kind": r.get("cap_kind") if r.get("cap_kind") in CAP_KINDS else "none", "cap_value": _f(r.get("cap_value")),
                                 "term": "delivery" if r.get("reason") == "late_delivery" else "", "note": "распознано ИИ"})
                v = rows
                ok = ok and all(_num_in(str(r["rate"]).replace(".", ","), "", text) or _num_in(r["rate"], "", text) for r in rows if r["rate"])
            elif f in ("warranty", "law", "security"):
                v = {k: x for k, x in (v if isinstance(v, dict) else {}).items() if x not in (None, "")}
                if not v:
                    continue
                nums = [x for x in v.values() if isinstance(x, (int, float)) and not isinstance(x, bool)]
                ok = ok and all(_num_in(n, quote, text) for n in nums)
        except (TypeError, ValueError):
            continue
        cur = getattr(c, f, None)
        cur = cur.isoformat() if isinstance(cur, date) else cur
        if cur == v:
            continue        # уже так в карточке
        out.append({"field": f, "title": title, "current": cur, "value": v, "quote": quote, "verified": bool(ok),
                    "note": note or ("" if ok else "значение не найдено в тексте договора — проверьте")})
    return out


def _f(x: Any) -> Optional[float]:
    if x in (None, ""):
        return None
    try:
        return float(str(x).replace(" ", "").replace(" ", "").replace(",", ".").rstrip("%"))
    except ValueError:
        return None


def recognize(db, user_id: str, c: Any, files_dir: str, file_id: Optional[str] = None) -> dict:
    from . import ai_gateway as gw
    f = pick_file(c.files or [], file_id)
    if not f:
        raise ValueError("В карточке нет файла договора: загрузите проект, редакцию на подпись или подписанный скан")
    path = next((os.path.join(files_dir, n) for n in os.listdir(files_dir) if n.startswith(f["id"])), "") if os.path.isdir(files_dir) else ""
    if not path:
        raise ValueError("Файл договора не найден в хранилище")
    text, ocr_pages = file_text(path), 0
    if len(text.strip()) < 200:      # скан или фото — распознаём мультимодальной моделью
        imgs = page_images(path)
        if not imgs:
            raise ValueError("Не удалось прочитать файл: нужен DOCX, PDF или изображение")
        llm = gw.llm_for(db, user_id, "legal_ocr")
        parts = []
        for i in range(0, len(imgs), 3):           # по 3 страницы за запрос — в пределах окна модели
            r = llm.vision("Это страницы договора (скан). Перепиши текст дословно, сохраняя нумерацию пунктов, суммы, даты и реквизиты. "
                           "Нечитаемое — [неразборчиво]. Выведи только текст.", imgs[i:i + 3])
            parts.append(r.text or "")
        text, ocr_pages = "\n".join(parts), len(imgs)
    if len(text.strip()) < 200:
        raise ValueError("Текст договора не распознан")
    from ..models import LegalEntity
    own = db.get(LegalEntity, c.own_entity_id) if c.own_entity_id else None
    llm = gw.llm_for(db, user_id, "legal_extract")
    raw = llm.complete_json("Ты юрист-аналитик российской компании. Извлекаешь условия договора строго по тексту. Отвечай только JSON.",
                            prompt(text[:MAX_CHARS], {"direction": c.direction, "own": own.name if own else ""}), max_tokens=6000)
    if not isinstance(raw, dict):
        raise ValueError("Модель вернула не JSON — повторите")
    props = check_fields(raw, text, c)
    return {"file": {"id": f["id"], "name": f.get("name", ""), "kind": f.get("kind", "")}, "ocr_pages": ocr_pages, "chars": len(text),
            "truncated": len(text) > MAX_CHARS, "proposals": props, "recognized_text": text[:MAX_CHARS] if ocr_pages else ""}
