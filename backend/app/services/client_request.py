"""D-316 (этап 5а): запрос клиента → проверяемый список машин → позиции сделки.

Файлы ТЗ (PDF, Word, Excel, скан, письмо) читаются по страницам и листам. ИИ предлагает строки: как написал клиент,
вид техники по каталогу, предложенная модель, количество, требования — каждое с дословной цитатой. Источник (файл, страница,
лист) определяется не со слов модели, а поиском цитаты в прочитанном тексте; не найдено — «не подтверждено».
Непрочитанная страница или лист → «проверка неполная», а не «требований нет».

ИИ ничего не подтверждает: черновик правит менеджер, позиции создаются только подтверждением (при включённой настройке
«Список позиций из ТЗ подтверждает КД или ЗГД» — после их визы). Новая версия ТЗ начинается с подтверждённых значений
прежней; каждое отличие применяется или отклоняется построчно, с отметкой кто и когда.
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ClientRequest, ClientRequestItem, Deal, MachineType, Position, PositionTechParam
from .contract_recognize import OCR_MAX_PAGES, _norm, file_text
from .deal_spec import MAX_CHARS, SCAN_PAGE_CHARS, _eml_text, _num_tokens, _nums_ok, _ocr, read_text

STATUSES = {"draft": "черновик", "approval": "на подтверждении", "confirmed": "подтверждён", "superseded": "заменён новой версией"}
SETTING = "client_request_cd_approval"
FLAG_TYPE = "вид техники не найден в каталоге — выберите"
FLAG_QTY = "количество не подтверждено текстом ТЗ"
FLAG_QUOTE = "цитата не найдена в файлах — проверьте источник"
FLAG_REQ = "есть требования без подтверждения в тексте"


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ чтение файлов по страницам и листам

def _page_text(page) -> str:
    """Текст страницы PDF. Таблица в PDF читается «ячейка на строку» и теряет связь параметра со значением —
    такую страницу собираем обратно в строки «параметр | единица | требование» по координатам слов. Обычный текст не трогаем."""
    plain = page.get_text() or ""
    lines = [x for x in plain.splitlines() if x.strip()]
    if len(lines) < 6 or sum(1 for x in lines if len(x.strip()) < 25) < 0.3 * len(lines):
        return plain
    rows: list[dict] = []
    bands: list[dict] = []
    for w in sorted(page.get_text("words"), key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        mid = (w[1] + w[3]) / 2
        band = next((b for b in reversed(bands[-3:]) if b["top"] <= mid <= b["bottom"]), None)
        if band is None:
            bands.append({"top": w[1], "bottom": w[3], "words": [w]})
        else:
            band["words"].append(w)
    for b in bands:
        h = b["bottom"] - b["top"]
        cells: list[dict] = []
        for w in sorted(b["words"], key=lambda w: w[0]):
            gap = w[0] - cells[-1]["x1"] if cells else 0
            if cells and gap <= 1.1 * h:
                cells[-1]["text"] += ("" if gap < 0.08 * h else " ") + w[4]
                cells[-1]["x1"] = max(cells[-1]["x1"], w[2])
            else:
                cells.append({"x0": w[0], "x1": w[2], "text": w[4]})
        prev = rows[-1] if rows else None
        if prev and len(prev["cells"]) >= 2 and len(cells) < len(prev["cells"]) and b["top"] - prev["bottom"] < 0.35 * h:
            hits = [[c for c in prev["cells"] if x["x0"] < c["x1"] + h and c["x0"] - h < x["x1"]] for x in cells]
            if all(len(x) == 1 for x in hits):   # перенос строки внутри ячейки
                for x, hit in zip(cells, hits):
                    hit[0]["text"] += " " + x["text"]
                    hit[0]["x1"] = max(hit[0]["x1"], x["x1"])
                prev["bottom"] = b["bottom"]
                continue
        rows.append({"bottom": b["bottom"], "cells": cells})
    if sum(1 for r in rows if len(r["cells"]) >= 2) < 3:
        return plain
    return "\n".join(" | ".join(c["text"] for c in r["cells"]) for r in rows)


def read_segments(db, user_id: Optional[str], path: str, name: str) -> tuple[list[dict], list[dict], dict]:
    """→ (сегменты [{file, page, sheet, text}], непрочитанное [{file, page, sheet, reason}], сведения о файле {name, pages, sheets})."""
    ext = os.path.splitext(name or path)[1].lower()
    segs: list[dict] = []
    unread: list[dict] = []
    info: dict = {"name": name}
    if ext == ".pdf":
        try:
            import pymupdf
        except ImportError:   # pragma: no cover
            pymupdf = None
        if pymupdf is not None:
            try:
                pdf = pymupdf.open(path)
            except Exception:   # noqa: BLE001
                pdf = None
            if pdf is not None:
                with pdf:
                    info["pages"] = len(pdf)
                    ocr_left = OCR_MAX_PAGES
                    for i, page in enumerate(pdf):
                        t = _page_text(page)
                        if len(t.strip()) >= SCAN_PAGE_CHARS:
                            segs.append({"file": name, "page": i + 1, "sheet": "", "text": t})
                            continue
                        if not page.get_images():
                            continue   # пустая страница
                        if ocr_left <= 0:
                            unread.append({"file": name, "page": i + 1, "sheet": "", "reason": f"скан не распознан — превышен предел {OCR_MAX_PAGES} страниц"})
                            continue
                        ocr_left -= 1
                        txt = _ocr(db, user_id, [("image/jpeg", page.get_pixmap(dpi=150).tobytes("jpeg"))])
                        if len((txt or "").strip()) < SCAN_PAGE_CHARS:
                            unread.append({"file": name, "page": i + 1, "sheet": "", "reason": "скан не прочитан"})
                        else:
                            segs.append({"file": name, "page": i + 1, "sheet": "", "text": txt, "ocr": True})
                            if "[неразборчиво]" in txt:
                                unread.append({"file": name, "page": i + 1, "sheet": "", "reason": "на скане есть неразборчивые места"})
                return segs, unread, info
    if ext in (".xlsx", ".xlsm", ".xls", ".csv"):
        from .tech_params_service import read_table
        try:
            sheets = read_table(path, name)
        except Exception:   # noqa: BLE001
            sheets = []
        info["sheets"] = len(sheets)
        for sh in sheets:
            lines = [" | ".join(str(c).strip() for c in r if c not in (None, "")) for r in sh.get("rows") or []]
            lines = [x for x in lines if x.strip()]
            if lines:
                segs.append({"file": name, "page": None, "sheet": sh.get("name") or "", "text": "\n".join(lines)})
        if not segs:
            unread.append({"file": name, "page": None, "sheet": "", "reason": "таблица не прочитана"})
        return segs, unread, info
    if ext == ".eml":
        t = _eml_text(path)
    elif ext in (".doc", ".docx", ".txt"):
        t = file_text(path)
    else:   # фото и прочее — распознаванием
        t, _ = read_text(db, user_id, path)
    if len((t or "").strip()) < 40:
        unread.append({"file": name, "page": None, "sheet": "", "reason": "текст файла не прочитан"})
    else:
        segs.append({"file": name, "page": None, "sheet": "", "text": t})
    return segs, unread, info


def _label(s: dict) -> str:
    out = f"Файл: {s['file']}"
    if s.get("page"):
        out += f" | Страница {s['page']}"
    if s.get("sheet"):
        out += f" | Лист {s['sheet']}"
    return out


def pack(segs: list[dict], unread: list[dict]) -> str:
    """Текст для модели с метками источника; сегменты сверх предела — в непрочитанное (честно, а не молча)."""
    parts, size = [], 0
    for s in segs:
        block = f"[[{_label(s)}]]\n{s['text']}\n"
        if size + len(block) > MAX_CHARS:
            unread.append({"file": s["file"], "page": s.get("page"), "sheet": s.get("sheet") or "", "reason": "не поместилось в разбор — проверьте вручную"})
            s["skipped"] = True
            continue
        parts.append(block)
        size += len(block)
    return "\n".join(parts)


def locate(quote: str, segs: list[dict]) -> Optional[dict]:
    """Источник цитаты: первый сегмент, где она встречается дословно (без учёта пробелов и регистра);
    цитата из нескольких кусков через «…» — все куски в одном сегменте."""
    pieces = [_norm(x).strip(" .;,") for x in re.split(r"…|\.\.\.", str(quote or ""))]
    pieces = [x for x in pieces if x]
    if not pieces or sum(len(x) for x in pieces) < 4:
        return None
    for s in segs:
        if s.get("skipped"):
            continue
        tn = s.setdefault("_n", _norm(s["text"]))
        if all(p in tn for p in pieces):
            return {"file": s["file"], "page": s.get("page"), "sheet": s.get("sheet") or ""}
    return None


# ------------------------------------------------------------------ разбор ИИ

PROMPT_RULES = (
    "Ты инженер по продажам горной техники. Читаешь запрос или техническое задание клиента и составляешь список машин, "
    "которые клиент хочет купить. Каждая отдельная модель или вид техники — отдельная строка; одинаковые машины — одна строка с количеством. "
    "Только то, что написано в файлах, без догадок. Каждое значение подтверждай дословной цитатой из текста (quote) — копией символов, "
    "без перевода и исправлений. Если в разных местах ТЗ одно и то же указано по-разному (количество, грузоподъёмность, срок), "
    "не выбирай сам — опиши это в conflicts. Отвечай только JSON."
)


def ai_parse(db, user_id: Optional[str], text: str, machine_types: list[str]) -> dict:
    from . import ai_gateway as gw
    from .tech_profiles import PROFILES
    profiles = "; ".join(f"{k} — {v[0]}" for k, v in PROFILES.items())
    llm = gw.llm_for(db, user_id, "deal_spec")
    raw = llm.complete_json(
        PROMPT_RULES,
        f"Виды техники в каталоге CRM: {'; '.join(machine_types[:300]) or '—'}\n\nФайлы клиента (метки [[Файл | Страница | Лист]] — источник):\n<<<\n{text}\n>>>\n\n"
        "Верни JSON {\"items\": [{\"client_text\": как машина названа в ТЗ, \"machine_type\": точное название вида из каталога CRM или \"\", "
        "\"model\": модель, если клиент её назвал, иначе \"\", \"qty\": количество (число) или null, \"qty_quote\": фраза ТЗ с количеством, "
        "\"site\": объект или рудник, если указан для этой машины, \"quote\": фраза ТЗ, где названа машина, "
        f"\"profile\": код исполнения из списка ({profiles}) или \"\", если по тексту его определить нельзя, "
        "\"requirements\": [{\"name\": параметр, \"unit\": единица, \"requirement\": требование кратко как в ТЗ (например «не менее 14 т»), "
        "\"quote\": дословная фраза ТЗ, \"required\": true если требование обязательное (не допускаются отклонения)}]}], "
        "\"total_qty\": общее количество машин, если оно прямо названо в ТЗ, иначе null, \"total_quote\": фраза с общим количеством, "
        "\"conflicts\": [{\"text\": в чём противоречие, \"quotes\": [дословные фразы]}], "
        "\"common\": [{\"name\", \"unit\", \"requirement\", \"quote\"}] — технические условия объекта, которые клиент назвал один раз для всех машин "
        "(температура, высота над уровнем моря, сечение выработок, напряжение сети) и которые ты не отнёс к конкретной машине; если таких нет — [], "
        "\"summary\": 1–2 предложения — что нужно клиенту}. "
        "В requirements — только технические требования к машине (не сроки, не оплата, не документы).",
        max_tokens=8000)
    if not isinstance(raw, dict):
        raise ValueError("Модель вернула не JSON — повторите")
    return {**raw, "_model": getattr(llm, "model", "")}


def _int(v: Any) -> Optional[int]:
    try:
        n = int(float(str(v).replace(",", ".").strip()))
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 500 else None


def _key(name: str) -> str:
    return re.sub(r"[^\wа-яё]+", " ", (name or "").lower()).strip()


def build_items(raw: dict, segs: list[dict], machine_types: list[str]) -> tuple[list[dict], list[dict], Optional[int], str]:
    """Ответ модели → строки с проверенными источниками и пометками. → (items, conflicts, total_qty, total_quote)."""
    full = "\n".join(s["text"] for s in segs if not s.get("skipped"))
    low = {t.lower(): t for t in machine_types}
    items: list[dict] = []
    for it in raw.get("items") or []:
        if not isinstance(it, dict):
            continue
        client_text = str(it.get("client_text") or "").strip()[:500]
        if not client_text:
            continue
        flags: list[str] = [str(f)[:120] for f in it.get("_flags") or []] if raw.get("_local") else []
        mt = low.get(str(it.get("machine_type") or "").strip().lower(), "")
        if not mt:   # модель назвала вид не по списку — подбираем по названию клиента, если совпадение одно
            from .client_intake import machine_type as by_name
            mt = by_name(client_text, machine_types)
        if not mt:
            flags.append(FLAG_TYPE)
        quote = str(it.get("quote") or "")[:500]
        src = locate(quote, segs)
        if src is None:
            flags.append(FLAG_QUOTE)
        qty = _int(it.get("qty"))
        qq = str(it.get("qty_quote") or "")[:300]
        if qty is not None and not (locate(qq, segs) and str(qty) in re.findall(r"\d+", qq)):
            flags.append(FLAG_QTY)
        reqs, seen = [], {}
        for r in it.get("requirements") or []:
            if not isinstance(r, dict):
                continue
            requirement = r.get("requirement")
            name, val = str(r.get("name") or "").strip()[:200], str("" if requirement is None else requirement).strip()[:500]
            k = _key(name)
            if not name or not val:
                continue
            if k in seen:
                if _norm(val) in seen[k]:
                    continue   # то же требование повторено дословно
                seen[k].add(_norm(val))
                k = f"{k} ·{len(seen[k])}"   # то же поле с другим значением — оставляем обе строки, противоречие покажет сверка
            else:
                seen[k] = {_norm(val)}
            rq = str(r.get("quote") or "")[:500]
            rs = locate(rq, segs)
            ok = rs is not None and _nums_ok(val, full)
            reqs.append({"key": k, "name": name, "unit": str(r.get("unit") or "")[:40], "value": val, "quote": rq,
                         "file": (rs or {}).get("file", ""), "page": (rs or {}).get("page"), "sheet": (rs or {}).get("sheet", ""),
                         "required": bool(r.get("required")), "disputed": False, "verified": ok,
                         "note": "" if ok else ("цитата не найдена в файлах" if rs is None else "числа требования не найдены в ТЗ")})
        if any(not r["verified"] for r in reqs):
            flags.append(FLAG_REQ)
        items.append({"client_text": client_text, "machine_type": mt, "proposed_model": str(it.get("model") or "").strip()[:255], "qty": qty,
                      "site": str(it.get("site") or "").strip()[:255], "profile": str(it.get("profile") or "").strip()[:32],
                      "source": {**(src or {}), "quote": quote, "qty_quote": qq, "verified": src is not None},
                      "flags": flags, "requirements": reqs})
    conflicts = []
    for c in raw.get("conflicts") or []:
        if isinstance(c, dict) and str(c.get("text") or "").strip():
            qs = [str(q)[:400] for q in (c.get("quotes") or []) if str(q).strip()][:6]
            conflicts.append({"id": uuid.uuid4().hex[:12], "text": str(c["text"])[:500],
                              "quotes": [{"quote": q, **(locate(q, segs) or {}), "verified": locate(q, segs) is not None} for q in qs],
                              "resolved": False, "comment": "", "by": None, "at": None})
    total = _int(raw.get("total_qty"))
    tq = str(raw.get("total_quote") or "")[:300]
    if total is not None and not locate(tq, segs):
        total = None   # общее количество не из файла — не используем
    s = sum(i["qty"] or 0 for i in items)
    if total is not None and items and s != total:
        conflicts.append({"id": uuid.uuid4().hex[:12], "text": f"Сумма количеств по строкам — {s}, а в ТЗ названо {total} машин", "quotes": [{"quote": tq}],
                          "resolved": False, "comment": "", "by": None, "at": None, "auto": "total"})
    return items, conflicts, total, tq


# ------------------------------------------------------------------ сравнение версий

def _similar(a: str, b: str) -> bool:
    """Тексты клиента об одной машине: не меньше половины значимых слов общие («ПДМ 14 т» ↔ «ПДМ 14 т, электрическая»)."""
    wa, wb = ({w for w in _key(x).split() if len(w) > 2} for x in (a, b))
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.5


def _match(new: list[dict], old: list[ClientRequestItem]) -> dict[int, ClientRequestItem]:
    """Строка новой версии → строка прежней: по тексту клиента, затем по виду техники (если вид однозначный)."""
    out: dict[int, ClientRequestItem] = {}
    used: set[str] = set()
    for i, n in enumerate(new):
        for o in old:
            if o.id not in used and _key(o.client_text) == _key(n["client_text"]):
                out[i] = o
                used.add(o.id)
                break
    for i, n in enumerate(new):
        if i in out or not n["machine_type"]:
            continue
        cands = [o for o in old if o.id not in used and o.machine_type == n["machine_type"] and _similar(o.client_text, n["client_text"])]
        same_new = [x for j, x in enumerate(new) if j not in out and x["machine_type"] == n["machine_type"]]
        if len(cands) == 1 and len(same_new) == 1:
            out[i] = cands[0]
            used.add(cands[0].id)
    return out


def _chg(kind: str, **kw) -> dict:
    return {"id": uuid.uuid4().hex[:12], "kind": kind, "decision": "pending", "by": None, "at": None, **kw}


def diff(new: list[dict], old: list[ClientRequestItem]) -> tuple[list[dict], list[dict]]:
    """→ (строки новой версии из подтверждённых значений прежней, список отличий).
    Подтверждённое не затирается: новые значения лежат в отличиях, пока их не применят."""
    m = _match(new, old)
    items: list[dict] = []
    changes: list[dict] = []
    matched = set()
    for o in old:
        if o.removed:
            continue
        items.append({"client_text": o.client_text, "machine_type": o.machine_type, "proposed_model": o.proposed_model, "qty": o.qty, "site": o.site,
                      "profile": o.profile or "", "source": dict(o.source or {}), "flags": [], "requirements": [dict(r) for r in (o.requirements or [])],
                      "position_id": o.position_id, "origin_item_id": o.id})
    by_origin = {x["origin_item_id"]: x for x in items}
    for i, n in enumerate(new):
        o = m.get(i)
        if o is None or o.removed:
            changes.append(_chg("add", item=n, title=n["client_text"], quote=n["source"].get("quote", ""), source=n["source"]))
            continue
        matched.add(o.id)
        for f, title in (("qty", "количество"), ("proposed_model", "модель"), ("site", "объект")):
            if n.get(f) not in (None, "") and n.get(f) != getattr(o, f):
                changes.append(_chg("field", origin_item_id=o.id, title=o.client_text, field=f, field_title=title, old=getattr(o, f), new=n.get(f),
                                    quote=n["source"].get("qty_quote" if f == "qty" else "quote", ""), source=n["source"]))
        if n.get("flags"):
            by_origin[o.id]["flags"] = [x for x in n["flags"] if x in (FLAG_QTY,)]
        old_r = {r["key"]: r for r in (o.requirements or [])}
        new_r = {r["key"]: r for r in n["requirements"]}
        for k, r in new_r.items():
            if k not in old_r:
                changes.append(_chg("req_add", origin_item_id=o.id, title=o.client_text, key=k, field_title=r["name"], old=None, new=r, quote=r["quote"],
                                    source={"file": r["file"], "page": r["page"], "sheet": r["sheet"]}))
            elif _norm(old_r[k]["value"]) != _norm(r["value"]) or bool(old_r[k].get("required")) != bool(r.get("required")):
                changes.append(_chg("req_change", origin_item_id=o.id, title=o.client_text, key=k, field_title=r["name"], old=old_r[k]["value"], new=r,
                                    quote=r["quote"], source={"file": r["file"], "page": r["page"], "sheet": r["sheet"]}))
        for k, r in old_r.items():
            if k not in new_r:
                changes.append(_chg("req_remove", origin_item_id=o.id, title=o.client_text, key=k, field_title=r["name"], old=r["value"], new=None))
    for o in old:
        if not o.removed and o.id not in matched:
            changes.append(_chg("remove", origin_item_id=o.id, title=o.client_text, old=o.qty, new=None))
    return items, changes


def apply_change(req: ClientRequest, ch: dict) -> None:
    """Применить отличие к строкам черновика новой версии."""
    items = {i.origin_item_id: i for i in req.items if i.origin_item_id}
    k = ch["kind"]
    if k == "add":
        n = ch["item"]
        req.items.append(ClientRequestItem(no=max([i.no for i in req.items] or [0]) + 1, client_text=n["client_text"], machine_type=n["machine_type"],
                                           proposed_model=n["proposed_model"], qty=n["qty"], site=n["site"], source=n["source"], flags=n["flags"],
                                           requirements=n["requirements"], profile=n.get("profile") or ""))
        return
    it = items.get(ch.get("origin_item_id"))
    if it is None:
        return
    if k == "remove":
        it.removed = True
    elif k == "field":
        setattr(it, ch["field"], ch["new"])
        if ch["field"] == "qty":
            it.flags = [x for x in (it.flags or []) if x != FLAG_QTY]
    elif k in ("req_add", "req_change"):
        reqs = [r for r in (it.requirements or []) if r["key"] != ch["key"]]
        reqs.append(dict(ch["new"]))
        it.requirements = reqs
    elif k == "req_remove":
        it.requirements = [r for r in (it.requirements or []) if r["key"] != ch["key"]]


# ------------------------------------------------------------------ проверка перед подтверждением

def blockers(req: ClientRequest) -> list[str]:
    out = []
    live = [i for i in req.items if not i.removed]
    if not live:
        out.append("в запросе нет ни одной машины")
    for i in live:
        if not i.machine_type:
            out.append(f"строка {i.no}: не выбран вид техники по каталогу")
        if not i.qty:
            out.append(f"строка {i.no}: не указано количество")
    if any(c.get("decision") == "pending" for c in req.changes or []):
        out.append("есть отличия от прежней версии без решения — примите или оставьте прежнее")
    if req.unread and not req.incomplete_ack_by:
        out.append("проверка неполная: часть файлов не прочитана — подтвердите, что проверили их вручную")
    if any(not c.get("resolved") for c in req.conflicts or []):
        out.append("есть противоречия в ТЗ без решения")
    shared = (req.analysis or {}).get("common") or {}
    if shared.get("rows") and not shared.get("state"):
        out.append("общие условия объекта не разнесены — добавьте их в машины или оставьте без переноса")
    return out


def warnings(req: ClientRequest) -> list[str]:
    out = []
    live = [i for i in req.items if not i.removed]
    if req.total_qty is not None and sum(i.qty or 0 for i in live) != req.total_qty:
        out.append(f"сумма количеств ({sum(i.qty or 0 for i in live)}) не совпадает с названной в ТЗ ({req.total_qty})")
    for i in live:
        if i.flags:
            out.append(f"строка {i.no}: " + "; ".join(i.flags))
    return out


# ------------------------------------------------------------------ подтверждение → позиции

def _template_index(rows: list[PositionTechParam]) -> dict[str, PositionTechParam]:
    return {_key(r.name_ru): r for r in rows if r.name_ru}


def _find_row(rows: list[PositionTechParam], req: dict) -> Optional[PositionTechParam]:
    for r in rows:
        if (r.source_ref or {}).get("key") == req["key"]:
            return r
    idx = _template_index(rows)
    if req["key"] in idx:
        return idx[req["key"]]
    for k, r in idx.items():   # «Грузоподъёмность» ↔ «Грузоподъёмность номинальная»
        if len(req["key"]) >= 6 and len(k) >= 6 and (k.startswith(req["key"]) or req["key"].startswith(k)):
            tail = (k[len(req["key"]):] if k.startswith(req["key"]) else req["key"][len(k):]).split()
            # Хвост — только уточняющее прилагательное. «Высота выработки» — не «Высота» машины.
            if tail and all(re.search(r"(ая|яя|ый|ий|ой|ое|ее|ые|ие)$", w) for w in tail):
                return r
    return None


def _put_requirement(db: Session, pos: Position, req: dict, ref: dict, user_id: Optional[str]) -> None:
    rows = list(pos.tech_param_rows or [])
    row = _find_row(rows, req)
    if row is None:
        row = PositionTechParam(position_id=pos.id, no=max([r.no for r in rows] or [0]) + 1, name_ru=req["name"], unit=req.get("unit") or "",
                                section="Дополнительные параметры", source="client_import", filled_by=user_id)
        db.add(row)
        pos.tech_param_rows.append(row)
    row.customer_requirement_ru = req["value"]
    row.required = bool(req.get("required")) or row.required
    row.source = "client_import"
    row.filled_by = user_id
    row.source_ref = {**ref, "key": req["key"], "file": req.get("file", ""), "page": req.get("page"), "sheet": req.get("sheet", ""), "quote": req.get("quote", ""),
                      **({"field": req["field"]} if req.get("field") else {})}


def apply_to_positions(db: Session, deal: Deal, req: ClientRequest, user_id: Optional[str]) -> dict:
    """Подтверждённая версия → позиции: новые строки создают позиции (без завода и цены — это ещё запрос клиента),
    связанные — получают применённые изменения количества и требований. Исключённые позиции не удаляются — задача менеджеру."""
    from .tech_params_service import init_position_rows
    created, updated, removed = [], [], []
    for it in req.items:
        ref = {"request_id": req.id, "item_id": it.id, "version": req.version}
        pos = db.get(Position, it.position_id) if it.position_id else None
        if it.removed:
            if pos is not None:
                removed.append(pos)
            continue
        if pos is None:
            pos = Position(deal_id=deal.id, machine_type=it.machine_type, client_type_text=it.client_text or "", model=it.proposed_model or "", qty=it.qty or 1, unit_price=0.0,
                           tech_params={"_source_file": f"запрос клиента v{req.version}", **({"_profile": it.profile} if it.profile else {})})
            db.add(pos)
            db.flush()
            init_position_rows(db, pos, user_id)
            it.position_id = pos.id
            created.append(pos)
        else:      # D-352: тип созданной позиции новая версия ТЗ не меняет; слова клиента сохраняются рядом
            pos.client_type_text = it.client_text or pos.client_type_text
            it.machine_type = pos.machine_type or it.machine_type
            if it.qty and pos.qty != it.qty:
                pos.qty = it.qty
            if it.proposed_model and not pos.model:
                pos.model = it.proposed_model
            if it.profile and (pos.tech_params or {}).get("_profile") != it.profile:
                pos.tech_params = {**(pos.tech_params or {}), "_profile": it.profile}
            updated.append(pos)
        for r in it.requirements or []:
            _put_requirement(db, pos, r, ref, user_id)
        chosen = (it.source or {}).get("pick")
        if chosen and pos in created:   # известные значения выбранной модели — подсказка заводу, не ответ
            from . import client_intake as ci
            db.flush()
            db.refresh(pos)
            n = ci.prefill(db, pos, chosen, user_id)
            pos.tech_params = {**(pos.tech_params or {}), "_pick": {**chosen, "carried": n}}
        # требования, которые клиент убрал в этой версии, — снимаем только те, что пришли из запроса
        keys = {r["key"] for r in it.requirements or []}
        for row in list(pos.tech_param_rows or []):
            sr = row.source_ref or {}
            if sr.get("request_id") and sr.get("key") and sr["key"] not in keys:
                row.customer_requirement_ru = ""
                row.source_ref = {**sr, "removed_in": req.version}
    db.flush()
    return {"created": [p.id for p in created], "updated": [p.id for p in updated], "removed": [p.id for p in removed]}


def machine_types(db: Session) -> list[str]:
    """Утверждённые типы классификатора: их выбирает менеджер, из них же предлагает ИИ (D-352)."""
    from .machine_binding import names
    return names(db)
