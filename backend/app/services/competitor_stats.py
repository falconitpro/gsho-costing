"""D-330: статистика по конкурентам и их технике.

Каталог → «Оборудование конкурентов»: марки и модели из цен конкурентов и итогов торгов (D-329) — сколько раз предлагали,
в скольких сделках, у каких клиентов, сколько раз выиграли; цены (без НДС, руб. за единицу) — только КД и ЗГД (D-066).
Юридический блок → «Конкуренты»: карточка компании (ИНН, реквизиты ЕГРЮЛ/ЕГРИП), участие в торгах по клиентам,
предложения цены, победы и поражения против нас, разница в цене, марки техники, тот же ИНН среди клиентов, поставщиков
и контрагентов. Учитываются только сделки, которые пользователь видит (правило видимости сделок).
"""
from __future__ import annotations

import re
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser
from ..models import (Client, Competitor, CompetitorOffer, Counterparty, Deal, DealLostLine, EquipmentModel, Factory,
                      MachineType, OtherMachineModel, Variant)

WON = "won"


def _k(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _unit_net(o: CompetitorOffer) -> float:
    k = 1 + (o.vat_pct or 0) / 100.0
    net = o.amount / k if o.vat_included else o.amount
    return round(net * (o.fx_rate or 1) / (o.qty or 1), 2)


class _Ctx:
    """Справочники и видимые сделки — один раз на запрос."""

    def __init__(self, db: Session, user: CurrentUser):
        from ..api.common import can_see_deal
        from ..api.competitors import name_key
        self.db, self.user = db, user
        self.deals = {d.id: d for d in db.scalars(select(Deal).where(Deal.deleted_at.is_(None))).all() if can_see_deal(user, d)}
        self.clients = {c.id: c.name for c in db.scalars(select(Client)).all()}
        self.comps = {c.id: c for c in db.scalars(select(Competitor)).all()}
        self.by_key = {c.name_key: c for c in self.comps.values()}
        self.name_key = name_key
        self.offers = [o for o in db.scalars(select(CompetitorOffer).where(CompetitorOffer.deleted_at.is_(None))
                                             .order_by(CompetitorOffer.on.desc())).all() if o.deal_id in self.deals]
        self.om = {o.id: o for o in db.scalars(select(OtherMachineModel)).all()}
        self.em = {e.id: (e, f) for e, f in db.execute(select(EquipmentModel, Factory.name).join(Factory, Factory.id == EquipmentModel.factory_id)).all()}
        self.om_by_name = {(_k(o.manufacturer), _k(o.model)): o.id for o in self.om.values()}
        self.em_by_name: dict[tuple[str, str], str] = {}
        for eid, (e, fname) in self.em.items():
            for b in {e.trademark or "", fname or ""} - {""}:
                self.em_by_name.setdefault((_k(b), _k(e.model)), eid)
        self.types = {t.id: t.name for t in db.scalars(select(MachineType)).all()}
        self._wins: Optional[list[dict]] = None

    def comp_of(self, competitor_id: Optional[str], name: str = "") -> Optional[Competitor]:
        if competitor_id and competitor_id in self.comps:
            return self.comps[competitor_id]
        return self.by_key.get(self.name_key(name)) if name else None

    def model_key(self, brand: str, model: str, em_id: Optional[str] = None, om_id: Optional[str] = None) -> Optional[str]:
        if em_id and em_id in self.em:
            return f"em:{em_id}"
        if om_id and om_id in self.om:
            return f"om:{om_id}"
        b, m = _k(brand), _k(model)
        if not b or not m:
            return None
        if (x := self.em_by_name.get((b, m))):
            return f"em:{x}"
        if (x := self.om_by_name.get((b, m))):
            return f"om:{x}"
        return f"x:{b}|{m}"

    def model_info(self, key: str, brand: str = "", model: str = "") -> dict:
        if key.startswith("em:"):
            e, fname = self.em[key[3:]]
            return {"key": key, "brand": e.trademark or fname, "model": e.model, "machine_type": e.machine_type or "", "machine_type_id": e.machine_type_id,
                    "ours": True, "model_id": e.id}
        if key.startswith("om:"):
            o = self.om[key[3:]]
            return {"key": key, "brand": o.manufacturer, "model": o.model, "machine_type": self.types.get(o.machine_type_id or "", "") or o.machine_type,
                    "machine_type_id": o.machine_type_id, "ours": False, "model_id": o.id}
        return {"key": key, "brand": brand, "model": model, "machine_type": "", "machine_type_id": None, "ours": False, "model_id": None}

    def wins(self) -> list[dict]:
        """Победы конкурентов: проигранные нами сделки целиком и проигранные позиции частичных побед (с победителем или прежним названием)."""
        if self._wins is not None:
            return self._wins
        out: list[dict] = []
        for d in self.deals.values():
            if d.outcome == "lost" and ((d.winner or {}).get("mode") not in (None, "", "unknown") or d.competitor):
                w = d.winner or {}
                c = self.comp_of(w.get("competitor_id"), w.get("competitor") or d.competitor)
                out.append({"deal": d, "what": "сделка целиком", "competitor": c, "name": w.get("competitor") or d.competitor, "w": w})
        ids = list(self.deals)
        for ln in (self.db.scalars(select(DealLostLine).where(DealLostLine.deal_id.in_(ids))).all() if ids else []):
            w = ln.winner or {}
            if w.get("mode") in (None, "", "unknown") and not ln.competitor:
                continue
            c = self.comp_of(w.get("competitor_id"), w.get("competitor") or ln.competitor)
            out.append({"deal": self.deals[ln.deal_id], "what": f"{ln.name} × {ln.qty:g}", "competitor": c, "name": w.get("competitor") or ln.competitor, "w": w})
        self._wins = out
        return out


def _win_price(w: dict) -> Optional[float]:
    v = w.get("final_rub_net") or w.get("rub_net")
    return round(v / (w.get("qty") or 1), 2) if v else None


def _price_stats(vals: list[float]) -> dict:
    if not vals:
        return {"price_min": None, "price_avg": None, "price_max": None}
    return {"price_min": min(vals), "price_avg": round(sum(vals) / len(vals), 2), "price_max": max(vals)}


# ------------------------------------------------------------------ каталог: оборудование конкурентов

def equipment(db: Session, user: CurrentUser, with_price: bool, q: str = "") -> dict:
    cx = _Ctx(db, user)
    rows: dict[str, dict] = {}

    def row(key: str, brand: str, model: str) -> dict:
        if key not in rows:
            rows[key] = {**cx.model_info(key, brand, model), "offers": 0, "deals": set(), "clients": set(), "competitors": set(), "wins": 0,
                         "last_on": None, "_prices": []}
        return rows[key]

    unparsed = 0
    for o in cx.offers:
        key = cx.model_key(o.brand, o.model, o.equipment_model_id, o.other_model_id)
        if key is None:
            unparsed += 1
            continue
        r = row(key, o.brand, o.model)
        d = cx.deals[o.deal_id]
        c = cx.comps.get(o.competitor_id or "")
        r["offers"] += 1
        r["deals"].add(d.id)
        r["clients"].add(cx.clients.get(d.client_id, ""))
        if c:
            r["competitors"].add(c.name)
        on = o.on.isoformat()
        r["last_on"] = max(r["last_on"] or on, on)
        r["_prices"].append(_unit_net(o))
    for x in cx.wins():
        w = x["w"]
        key = cx.model_key(w.get("brand", ""), w.get("model", ""))
        if key is None:
            continue
        r = row(key, w.get("brand", ""), w.get("model", ""))
        r["wins"] += 1
        r["deals"].add(x["deal"].id)
        r["clients"].add(cx.clients.get(x["deal"].client_id, ""))
        if x["name"]:
            r["competitors"].add(x["competitor"].name if x["competitor"] else x["name"])
        if not w.get("offer_id") and (p := _win_price(w)):   # победа без записанной цены конкурента — цена из итога
            r["_prices"].append(p)
    ql = _k(q)
    items = []
    for r in rows.values():
        if ql and ql not in _k(f"{r['brand']} {r['model']} {r['machine_type']} {' '.join(r['competitors'])}"):
            continue
        prices = r.pop("_prices")
        r.update(deals=len(r["deals"]), clients=sorted(x for x in r["clients"] if x), competitors=sorted(r["competitors"]))
        if with_price:
            r.update(_price_stats(prices))
        items.append(r)
    items.sort(key=lambda r: (-(r["offers"] + r["wins"]), r["brand"].lower(), r["model"].lower()))
    return {"items": items, "unparsed": unparsed, "can_price": with_price,
            "types": sorted(({"id": k, "name": v} for k, v in cx.types.items()), key=lambda t: t["name"].lower())}


def equipment_item(db: Session, user: CurrentUser, key: str, with_price: bool) -> Optional[dict]:
    cx = _Ctx(db, user)
    info: Optional[dict] = None
    offers, wins = [], []
    for o in cx.offers:
        if cx.model_key(o.brand, o.model, o.equipment_model_id, o.other_model_id) != key:
            continue
        info = info or cx.model_info(key, o.brand, o.model)
        d = cx.deals[o.deal_id]
        c = cx.comps.get(o.competitor_id or "")
        x = {"deal_id": d.id, "deal_number": d.number, "client": cx.clients.get(d.client_id, ""), "competitor": c.name if c else "",
             "competitor_id": c.id if c else None, "on": o.on.isoformat(), "qty": o.qty, "source": o.source, "outcome": d.outcome or ""}
        if with_price:
            x.update(amount=o.amount, currency=o.currency, vat_included=o.vat_included, unit_rub_net=_unit_net(o))
        offers.append(x)
    for x in cx.wins():
        w = x["w"]
        if cx.model_key(w.get("brand", ""), w.get("model", "")) != key:
            continue
        info = info or cx.model_info(key, w.get("brand", ""), w.get("model", ""))
        d = x["deal"]
        y = {"deal_id": d.id, "deal_number": d.number, "client": cx.clients.get(d.client_id, ""), "what": x["what"],
             "competitor": x["competitor"].name if x["competitor"] else x["name"], "at": d.outcome_at.isoformat() if d.outcome_at else None}
        if with_price:
            y["unit_rub_net"] = _win_price(w)
        wins.append(y)
    if info is None:
        if key.startswith(("em:", "om:")) and key[3:] in (cx.em if key.startswith("em:") else cx.om):
            info = cx.model_info(key)
        else:
            return None
    out = {**info, "offers": offers, "wins": wins, "can_price": with_price}
    if with_price:
        out.update(_price_stats([o["unit_rub_net"] for o in offers]))
    return out


# ------------------------------------------------------------------ юридический блок: конкуренты

def _participation(cx: _Ctx, c: Competitor) -> tuple[dict[str, dict], list[dict], list[dict]]:
    """Сделки, где конкурент предлагал цену или выиграл: по каждой — его предложения, итог и разница с нашей ценой."""
    deals: dict[str, dict] = {}
    offers = []
    for o in cx.offers:
        if o.competitor_id != c.id:
            continue
        d = cx.deals[o.deal_id]
        v = cx.db.get(Variant, o.variant_id) if o.variant_id else next((x for x in d.variants if x.price_rub is not None), None)
        net = _unit_net(o) * (o.qty or 1)
        diff = round((v.price_rub - net) / net * 100, 1) if v and v.price_rub and net else None
        offers.append({"deal_id": d.id, "deal_number": d.number, "client": cx.clients.get(d.client_id, ""), "on": o.on.isoformat(),
                       "brand": o.brand or "", "model": o.model or "", "equipment": o.equipment, "qty": o.qty, "source": o.source,
                       "amount": o.amount, "currency": o.currency, "vat_included": o.vat_included, "rub_net": round(net, 2),
                       "our_rub_net": v.price_rub if v else None, "diff_pct": diff})
        p = deals.setdefault(d.id, {"deal": d, "offers": 0, "diffs": [], "won": False})
        p["offers"] += 1
        if diff is not None:
            p["diffs"].append(diff)
    wins = []
    for x in cx.wins():
        if x["competitor"] is None or x["competitor"].id != c.id:
            continue
        d, w = x["deal"], x["w"]
        deals.setdefault(d.id, {"deal": d, "offers": 0, "diffs": [], "won": False})["won"] = True
        wins.append({"deal_id": d.id, "deal_number": d.number, "client": cx.clients.get(d.client_id, ""), "what": x["what"],
                     "brand": w.get("brand", ""), "model": w.get("model", ""), "at": d.outcome_at.isoformat() if d.outcome_at else None,
                     "amount": w.get("final_amount") or w.get("amount"), "currency": w.get("currency", ""), "vat_included": w.get("vat_included")})
    return deals, offers, wins


def _result(p: dict) -> str:
    d = p["deal"]
    if p["won"]:
        return "конкурент выиграл"
    if d.outcome == WON:
        return "выиграли мы"
    if d.outcome == "lost":
        return "выиграл другой"
    if d.outcome == "cancelled":
        return "закупка отменена"
    return "в работе"


def _summary(deals: dict[str, dict], offers: list[dict], wins: list[dict]) -> dict:
    res = [_result(p) for p in deals.values()]
    diffs = [x for p in deals.values() for x in p["diffs"]]
    brands = sorted({" ".join(x for x in (o["brand"], o["model"]) if x) for o in offers + wins} - {""})
    return {"deals": len(deals), "clients": len({p["deal"].client_id for p in deals.values()}), "offers": len(offers),
            "wins": len(wins), "our_wins": res.count("выиграли мы"), "open": res.count("в работе"),
            "avg_diff_pct": round(sum(diffs) / len(diffs), 1) if diffs else None, "equipment": brands,
            "last_on": max([o["on"] for o in offers] + [(w["at"] or "")[:10] for w in wins if w["at"]], default=None)}


PRICE_FIELDS = ("amount", "currency", "vat_included", "rub_net", "our_rub_net", "diff_pct")


def competitors_list(db: Session, user: CurrentUser, with_price: bool, q: str = "") -> list[dict]:
    cx = _Ctx(db, user)
    ql = _k(q)
    out = []
    for c in cx.comps.values():
        if ql and ql not in _k(f"{c.name} {c.full_name}") and ql not in c.inn:
            continue
        s = _summary(*_participation(cx, c))
        if not with_price:
            s.pop("avg_diff_pct")
        out.append({"id": c.id, "name": c.name, "inn": c.inn, "status": (c.registry_data or {}).get("status", ""),
                    "registry_checked_at": c.registry_checked_at.isoformat() if c.registry_checked_at else None, **s})
    out.sort(key=lambda x: (-(x["deals"]), x["name"].lower()))
    return out


def competitor_card(db: Session, user: CurrentUser, c: Competitor, with_price: bool) -> dict:
    from ..api.competitors import _comp_dict
    cx = _Ctx(db, user)
    deals, offers, wins = _participation(cx, c)
    s = _summary(deals, offers, wins)
    by_client: dict[str, dict] = {}
    tenders = []
    for p in sorted(deals.values(), key=lambda p: p["deal"].created_at or 0, reverse=True):
        d, r = p["deal"], _result(p)
        b = by_client.setdefault(d.client_id, {"client_id": d.client_id, "client": cx.clients.get(d.client_id, ""), "deals": 0, "offers": 0, "wins": 0, "our_wins": 0})
        b["deals"] += 1
        b["offers"] += p["offers"]
        b["wins"] += r == "конкурент выиграл"
        b["our_wins"] += r == "выиграли мы"
        t = {"deal_id": d.id, "deal_number": d.number, "client": b["client"], "tender_number": d.tender_number or "", "offers": p["offers"], "result": r}
        if with_price:
            t["diff_pct"] = round(sum(p["diffs"]) / len(p["diffs"]), 1) if p["diffs"] else None
        tenders.append(t)
    if not with_price:
        s.pop("avg_diff_pct")
        offers = [{k: v for k, v in o.items() if k not in PRICE_FIELDS} for o in offers]
        wins = [{k: v for k, v in w.items() if k not in ("amount", "currency", "vat_included")} for w in wins]
    related = []
    if c.inn:
        for x in db.scalars(select(Client).where(Client.inn == c.inn)).all():
            related.append({"kind": "клиент", "id": x.id, "name": x.name, "to": f"/clients?client={x.id}"})
        for x in db.scalars(select(Factory).where(Factory.inn == c.inn)).all():
            related.append({"kind": "поставщик", "id": x.id, "name": x.name, "to": "/legal?tab=counterparties&type=suppliers"})
        for x in db.scalars(select(Counterparty).where(Counterparty.inn == c.inn)).all():
            related.append({"kind": "контрагент", "id": x.id, "name": x.name, "to": "/legal?tab=counterparties&type=other"})
    return {"competitor": _comp_dict(c), "summary": s, "by_client": sorted(by_client.values(), key=lambda b: -b["deals"]),
            "tenders": tenders, "offers": offers, "wins": wins, "related": related, "can_price": with_price}
