"""Связи внутренних документов. Доступ к договору и к документу независим."""

from sqlalchemy import select, delete
from fastapi import HTTPException
from ..models import Contract, ContractClaim, Client, Deal, Factory, OfficeDocLink
from . import legal_contracts, office

MODELS = {
    "client": Client,
    "factory": Factory,
    "contract": Contract,
    "claim": ContractClaim,
    "deal": Deal,
}


def item(db, user, kind, obj):
    from ..api.common import can_see_deal

    if obj is None:
        return None
    data = dict(kind=kind, id=obj.id)
    if kind == "contract":
        if not legal_contracts.can_see(db, user, obj):
            return None
        data.update(
            label=" · ".join(
                filter(
                    None,
                    [obj.number or obj.cp_number or "проект", obj.cp_name, obj.title],
                )
            ),
            entity=obj.own_entity_id,
            party=obj.cp_name,
        )
    elif kind == "claim":
        c = db.get(Contract, obj.contract_id)
        if not c or not legal_contracts.can_see(db, user, c):
            return None
        data.update(
            label=(obj.number or "претензия") + " · " + c.cp_name,
            entity=c.own_entity_id,
        )
    elif kind == "deal":
        if not can_see_deal(user, obj):
            return None
        data.update(label=obj.number + " · " + obj.site, entity=obj.seller_entity_id)
    else:
        data.update(label=obj.name)
    return data


def resolve(db, user, kind, oid):
    obj = db.get(MODELS[kind], oid) if kind in MODELS and oid else None
    data = item(db, user, kind, obj)
    if not data:
        raise HTTPException(404, "Связанный объект не найден или недоступен")
    return data


def suggest(db, user, kind, oid):
    root = resolve(db, user, kind, oid)
    obj = db.get(MODELS[kind], oid)
    links, choices = [root], []
    if kind == "claim":
        links.append(resolve(db, user, "contract", obj.contract_id))
        obj = db.get(Contract, obj.contract_id)
    if isinstance(obj, Contract):
        if obj.cp_kind in ("client", "factory") and obj.cp_id:
            party = item(db, user, obj.cp_kind, db.get(MODELS[obj.cp_kind], obj.cp_id))
            if party:
                links.append(party)
        deals = list(
            dict.fromkeys(x for x in [obj.deal_id, *(obj.deal_ids or [])] if x)
        )
        for did in deals:
            deal = item(db, user, "deal", db.get(Deal, did))
            if deal:
                (links if len(deals) == 1 else choices).append(deal)
        for child in db.scalars(select(Contract).where(Contract.parent_id == obj.id)):
            option = item(db, user, "contract", child)
            if option:
                choices.append(option)
    if isinstance(obj, Deal):
        links.append(resolve(db, user, "client", obj.client_id))
    return dict(links=links, choices=choices)


def read(db, doc):
    return db.scalars(
        select(OfficeDocLink)
        .where(OfficeDocLink.doc_id == doc.id)
        .order_by(
            OfficeDocLink.is_primary.desc(), OfficeDocLink.created_at, OfficeDocLink.id
        )
    ).all()


def replace(db, doc, refs, user):
    pairs = list(dict.fromkeys((x.kind, x.id) for x in refs))
    resolved = [resolve(db, user, *p) for p in pairs]
    primary = {}
    for r in resolved:
        primary.setdefault(r["kind"], r)
    c = primary.get("contract", {})
    if c.get("entity") and c["entity"] != doc.entity_id:
        raise HTTPException(422, "Основной договор относится к другому юрлицу")
    for kind in ("claim", "contract", "client"):
        setattr(doc, kind + "_id", primary.get(kind, {}).get("id"))
    doc.deal_ids = [i for k, i in pairs if k == "deal"]
    if (
        doc.financial_details.get("deal")
        and doc.financial_details["deal"] not in doc.deal_ids
    ):
        raise HTTPException(422, "Выберите связанную сделку для расходов")
    doc.counterparty = (
        c.get("party")
        or next(
            (r["label"] for r in resolved if r["kind"] in ("client", "factory")), ""
        )
    )[:255]
    old = read(db, doc)
    before = {(r.object_type, r.object_id, r.is_primary) for r in old}
    after = {(k, i, primary[k]["id"] == i) for k, i in pairs}
    if before == after:
        return
    db.execute(delete(OfficeDocLink).where(OfficeDocLink.doc_id == doc.id))
    for k, i in pairs:
        db.add(
            OfficeDocLink(
                doc_id=doc.id,
                object_type=k,
                object_id=i,
                is_primary=primary[k]["id"] == i,
                created_by=user.id,
            )
        )
    office.hist(
        doc,
        user.id,
        "links_changed",
        "; ".join(
            [f"− {k} {i}" for k, i, _ in sorted(before - after)]
            + [f"+ {k} {i}" for k, i, _ in sorted(after - before)]
        ),
    )
    db.flush()
