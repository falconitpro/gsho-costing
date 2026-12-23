"""D-320 (этап 6а): итог сделки — полная или частичная победа, проигрыш, отмена; причины по справочнику, конкурент,
проигранные позиции внутри сделки и сводка причин проигрышей."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ClientRequest, Deal, DealLostLine

REASONS: dict[str, dict[str, str]] = {
    "won": {"price": "лучшая цена", "term": "лучшие сроки поставки", "tech": "технические характеристики", "payment": "условия оплаты",
            "service": "сервис и гарантия", "relations": "отношения с клиентом"},
    "lost": {"price": "цена выше конкурентов", "term": "сроки поставки", "tech": "технические характеристики", "payment": "условия оплаты",
             "competitor": "клиент выбрал другого поставщика", "budget": "клиент отказался от закупки", "no_answer": "нет ответа клиента",
             "other": "другое"},
    "cancelled": {"budget": "клиент отказался от закупки", "postponed": "перенос закупки", "changed": "изменились требования",
                  "mistake": "ошибочная заявка", "duplicate": "дубль заявки"},
}


def reason_text(outcome: str, codes: list[str], comment: str) -> str:
    titles = [REASONS.get(outcome, {}).get(c, "") for c in codes]
    return "; ".join([t for t in titles if t] + ([comment.strip()] if comment.strip() else []))


def scope(db: Session, deal: Deal, variant_id: Optional[str] = None) -> dict[str, Any]:
    """Сравнение подтверждённого запроса клиента (этап 5а) с позициями сделки: чего нет в КП — кандидаты в проигранные строки."""
    req = db.scalar(select(ClientRequest).where(ClientRequest.deal_id == deal.id, ClientRequest.status == "confirmed")
                    .order_by(ClientRequest.version.desc()))
    variant = next((v for v in deal.variants if v.id == variant_id and v.in_kp), None) if variant_id else None
    if variant_id and variant is None:
        raise ValueError("Выберите предложение из КП этой сделки")
    positions = [p for p in deal.positions if not variant or not variant.position_ids or p.id in variant.position_ids]
    qty_by_pos = {p.id: int(p.qty or 0) for p in positions}
    gaps = []
    if req is not None:
        for it in req.items:
            if it.removed or not it.qty:
                continue
            have = qty_by_pos.get(it.position_id or "", 0)
            qty_by_pos[it.position_id or ""] = max(0, have - it.qty)  # одна машина не покрывает несколько строк запроса
            if have < it.qty:
                gaps.append({"request_item_id": it.id, "position_id": it.position_id, "qty": it.qty - have, "requested": it.qty, "in_kp": have,
                             "name": it.machine_type or it.client_text or it.proposed_model})
    return {"request_version": req.version if req else None, "gaps": gaps,
            "positions": [{"id": p.id, "name": p.designation or p.model, "qty": p.qty} for p in deal.positions]}


def check_lost_scope(data: dict[str, Any], lines: list[dict]) -> None:
    """Привязать проигранное к подтверждённому запросу и исключить двойной учёт."""
    gaps = {g["request_item_id"]: g for g in data["gaps"]}
    if data["request_version"] is None:
        positions = {p["id"]: p["qty"] for p in data["positions"]}
        remaining = dict(positions)
        for x in lines:
            if x["request_item_id"]:
                raise ValueError("Нет подтверждённого запроса для проигранной строки")
            pid = x["position_id"]
            if pid:
                if pid not in remaining or x["qty"] > remaining[pid]:
                    raise ValueError("Проигранная строка не соответствует позиции и количеству сделки")
                remaining[pid] -= x["qty"]
        return
    remaining = {key: g["qty"] for key, g in gaps.items()}
    for x in lines:
        key, pid = x["request_item_id"], x["position_id"]
        if not key:
            candidates = [k for k, g in gaps.items() if
                          (pid and g["position_id"] == pid) or
                          (not pid and str(g["name"]).strip().casefold() == x["name"].casefold())]
            key = candidates[0] if len(candidates) == 1 else None
        g = gaps.get(key)
        if not g or (pid and pid != g["position_id"]):
            raise ValueError("Проигранная строка не соответствует подтверждённому запросу и составу КП")
        if x["qty"] > remaining[key]:
            raise ValueError("Количество проигранной строки превышает невыигранный остаток")
        remaining[key] -= x["qty"]
        x.update(request_item_id=key, position_id=g["position_id"], name=g["name"])
    if any(remaining.values()):
        raise ValueError("Укажите причины для всего невыигранного количества запроса")


def lost_lines(db: Session, deal: Deal) -> list[dict]:
    rows = db.scalars(select(DealLostLine).where(DealLostLine.deal_id == deal.id).order_by(DealLostLine.created_at)).all()
    return [{"id": r.id, "name": r.name, "qty": r.qty, "reason_code": r.reason_code, "reason_title": REASONS["lost"].get(r.reason_code, r.reason_code),
             "reason": r.reason, "competitor": r.competitor, "competitor_price": r.competitor_price, "currency": r.currency,
             "request_item_id": r.request_item_id, "position_id": r.position_id, "winner": r.winner or {}} for r in rows]


def check_lines(lines: list[dict]) -> list[dict]:
    out = []
    for i, x in enumerate(lines or [], 1):
        name = str(x.get("name") or "").strip()[:512]
        try:
            qty = int(x.get("qty") or 0)
        except (TypeError, ValueError):
            qty = 0
        code = str(x.get("reason_code") or "")
        if not name or qty <= 0:
            raise ValueError(f"Строка {i}: укажите, что не выиграно, и количество")
        if code not in REASONS["lost"]:
            raise ValueError(f"Строка {i}: выберите причину из справочника")
        price = x.get("competitor_price")
        try:
            price = float(str(price).replace(",", ".").replace(" ", "")) if price not in (None, "") else None
        except ValueError:
            raise ValueError(f"Строка {i}: цена конкурента — число")
        out.append({"name": name, "qty": qty, "reason_code": code, "reason": str(x.get("reason") or "")[:2000],
                    "competitor": str(x.get("competitor") or "")[:255], "competitor_price": price,
                    "currency": str(x.get("currency") or "")[:3].upper(), "request_item_id": x.get("request_item_id"), "position_id": x.get("position_id"),
                    "winner_in": x.get("winner") if isinstance(x.get("winner"), dict) else None})
    return out


def save_lines(db: Session, deal: Deal, lines: list[dict], user_id: Optional[str]) -> None:
    for r in db.scalars(select(DealLostLine).where(DealLostLine.deal_id == deal.id)).all():
        db.delete(r)
    for x in lines:
        db.add(DealLostLine(deal_id=deal.id, created_by=user_id, **x))


def report(db: Session, date_from: Optional[datetime], date_to: Optional[datetime]) -> dict[str, Any]:
    """Причины проигрышей и отмен за период: сделки целиком и проигранные позиции частичных побед; конкуренты."""
    q = select(Deal).where(Deal.outcome.in_(("won", "lost", "cancelled")))
    if date_from:
        q = q.where(Deal.outcome_at >= date_from)
    if date_to:
        q = q.where(Deal.outcome_at < date_to)
    deals = db.scalars(q).all()
    by: dict[str, dict[str, Any]] = {}
    comp: dict[str, int] = {}
    totals = {"won": 0, "partial": 0, "lost": 0, "cancelled": 0}

    def bump(outcome: str, code: str, n: int = 1):
        k = f"{outcome}:{code}"
        b = by.setdefault(k, {"outcome": outcome, "code": code, "title": REASONS.get(outcome, {}).get(code, code), "deals": 0, "lines": 0})
        b["deals" if n == 1 else "lines"] += 1

    eq: dict[str, set[str]] = {}

    def win(name: str, w: dict):   # D-329: кому проиграли и на какой технике
        comp[name] = comp.get(name, 0) + 1
        if m := " ".join(x for x in (w.get("brand"), w.get("model")) if x):
            eq.setdefault(name, set()).add(m)

    ids = [d.id for d in deals]
    lines = db.scalars(select(DealLostLine).where(DealLostLine.deal_id.in_(ids))).all() if ids else []
    for d in deals:
        if d.outcome == "won":
            totals["partial" if d.outcome_partial else "won"] += 1
            continue
        totals[d.outcome] += 1
        for c in d.outcome_codes or ["other"]:
            bump(d.outcome, c)
        if d.competitor:
            win(d.competitor, d.winner or {})
    for ln in lines:
        bump("lost", ln.reason_code, 0)
        if ln.competitor:
            win(ln.competitor, ln.winner or {})
    return {"totals": totals, "reasons": sorted(by.values(), key=lambda b: -(b["deals"] + b["lines"])),
            "competitors": sorted(({"name": k, "count": v, "equipment": sorted(eq.get(k, set()))} for k, v in comp.items()), key=lambda x: -x["count"])}


def register_competitors(db: Session, names: list[str], user_id: Optional[str]) -> None:
    """Названный конкурент попадает в справочник конкурентов (D-066), как при вводе его цены КД/ЗГД."""
    from ..api.competitors import name_key
    from ..models import Competitor
    for n in dict.fromkeys(x.strip() for x in names if x and x.strip()):
        k = name_key(n)
        if k and db.scalar(select(Competitor).where(Competitor.name_key == k)) is None:
            db.add(Competitor(name=n[:255], name_key=k, created_by=user_id))
            db.flush()
