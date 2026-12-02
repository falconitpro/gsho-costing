"""D-240: заявка клиента на запчасти из любого файла — Word, PDF, скан или фото, письмо .eml, Excel без явных колонок.

ИИ выписывает строки (каталожный номер, наименование, количество, единица) и шапку (машина, срочность, гарантия, контакт, клиент).
Проверка без ИИ: номер строки должен встречаться в тексте файла (без учёта пробелов, дефисов и точек), количество — тоже;
иначе строка помечается «не подтверждено». Ничего не сохраняется: строки попадают в форму заявки, заявку создаёт человек.
"""
from __future__ import annotations

import re
from typing import Optional

MAX_CHARS = 60000


def _alnum(s: str) -> str:
    return re.sub(r"[^0-9a-zа-яё]", "", (s or "").lower())


def extract(db, user_id: Optional[str], text: str) -> dict:
    from . import ai_gateway as gw
    llm = gw.llm_for(db, user_id, "parts_request")
    raw = llm.complete_json(
        "Ты менеджер по запасным частям к горной технике. Переписываешь заявку клиента в строки заказа строго по тексту. Отвечай только JSON.",
        f"Заявка клиента (письмо, файл или скан):\n<<<\n{text[:MAX_CHARS]}\n>>>\n\n"
        "Верни JSON: {\"lines\": [{\"article\": каталожный/OEM номер как в заявке или \"\", \"name\": наименование, \"qty\": количество числом, "
        "\"unit\": \"шт\"|\"компл\"|\"л\"|\"кг\"|\"м\" и т.п.}], \"machine\": модель и заводской номер машины, если указаны, или \"\", "
        "\"urgent\": true, если машина стоит/аварийная заявка, иначе false, \"warranty\": true, если клиент просит гарантийную замену, иначе false, "
        "\"client_name\": организация-заказчик или \"\", \"contact\": контактное лицо и телефон заказчика или \"\", "
        "\"comment\": особые условия одной фразой (сроки, доставка) или \"\"}. "
        "Номера не исправляй и не придумывай; позицию без количества — с qty 1. Заголовки, итоги и подписи — не строки.",
        max_tokens=8000)
    if not isinstance(raw, dict):
        raise ValueError("Модель вернула не JSON — повторите")
    flat = _alnum(text)
    nums = set(re.findall(r"\d+(?:[.,]\d+)?", text.replace(" ", " ")))
    lines = []
    for it in raw.get("lines") or []:
        if not isinstance(it, dict):
            continue
        art, name = str(it.get("article") or "").strip()[:120], str(it.get("name") or "").strip()[:300]
        if not art and not name:
            continue
        try:
            qty = float(str(it.get("qty") or 1).replace(",", "."))
        except ValueError:
            qty = 1.0
        qty = qty if 0 < qty < 100000 else 1.0
        notes = []
        if art and _alnum(art) not in flat:
            notes.append("номера нет в файле")
        q = f"{qty:g}"
        if qty != 1 and q not in nums and q.replace(".", ",") not in nums:
            notes.append("количества нет в файле")
        lines.append({"raw_article": art, "raw_name": name, "qty": qty, "unit": str(it.get("unit") or "шт")[:12] or "шт",
                      "ai_verified": not notes, "ai_note": "; ".join(notes)})
    head = {"machine": str(raw.get("machine") or "")[:200], "urgent": bool(raw.get("urgent")), "warranty": bool(raw.get("warranty")),
            "client_name": str(raw.get("client_name") or "")[:200], "contact": str(raw.get("contact") or "")[:200],
            "comment": str(raw.get("comment") or "")[:500]}
    return {"lines": lines[:500], "head": head, "model": getattr(llm, "model", "")}
