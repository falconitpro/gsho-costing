"""D-246: область «китайского направления» для роли «Руководитель международных проектов (Китай)» (intl_cn).

Сделка китайского направления — в ней есть завод из КНР (в позиции или среди ответов заводов, в том числе конечный
поставщик зеркального запроса) или поставщиком выступает наша китайская компания группы.
Договор китайского направления — наша сторона китайская компания группы, контрагент — завод из КНР, или его сделка
китайского направления. В «Финансах» — счета и операции китайской компании и всё по сделкам китайского направления
(в том числе поступления от российских клиентов, от которых зависят оплаты заводам).

Результаты кэшируются в session.info на время запроса — без лишних запросов на каждую строку списка.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, object_session

from ..core.roles import Role

CN = {"CN", "CHN", "CHINA", "КИТАЙ", "КНР"}


def is_cn(country: Optional[str]) -> bool:
    return (country or "").strip().upper() in CN


def china_only(user) -> bool:
    """Область ограничена китайским направлением: роль intl_cn без ролей, которые и так видят всё (КД, ФД, ЗГД)."""
    return user.has(Role.INTL_CN) and not user.has(Role.CD, Role.FD, Role.GD)


def _cache(db: Session) -> dict:
    return db.info.setdefault("china_scope", {})


def cn_entities(db: Session) -> set[str]:
    """Наши компании группы в Китае."""
    c = _cache(db)
    if "entities" not in c:
        from ..models import LegalEntity
        c["entities"] = {e.id for e in db.scalars(select(LegalEntity)).all() if is_cn(e.country)}
    return c["entities"]


def cn_factories(db: Session) -> set[str]:
    """Заводы и поставщики из КНР, а также наша китайская компания группы в роли поставщика."""
    c = _cache(db)
    if "factories" not in c:
        from ..models import Factory
        ents = cn_entities(db)
        c["factories"] = {f.id for f in db.scalars(select(Factory)).all()
                          if is_cn(f.country) or (f.supplier_status == "group_company" and f.legal_entity_id in ents)}
    return c["factories"]


def china_deal(deal, db: Optional[Session] = None) -> bool:
    db = db or object_session(deal)
    if db is None:
        return False
    c = _cache(db).setdefault("deals", {})
    if deal.id in c:
        return c[deal.id]
    facs = cn_factories(db)
    ok = any(p.factory_id in facs for p in (deal.positions or []))
    if not ok and facs:
        from ..models import FactoryOffer
        ok = db.scalar(select(FactoryOffer.id).where(FactoryOffer.deal_id == deal.id, or_(FactoryOffer.factory_id.in_(facs),
                                                                                          FactoryOffer.end_supplier_id.in_(facs))).limit(1)) is not None
    c[deal.id] = ok
    return ok


def china_contract(db: Session, c) -> bool:
    if c.own_entity_id and c.own_entity_id in cn_entities(db):
        return True
    if c.cp_kind == "factory" and c.cp_id and c.cp_id in cn_factories(db):
        return True
    if c.deal_id:
        from ..models import Deal
        d = db.get(Deal, c.deal_id)
        return bool(d and china_deal(d, db))
    return False


def finance_entities(db: Session, user) -> Optional[set[str]]:
    """Компании, чьи счета и операции видны в «Финансах»: None — все; для intl_cn — китайские компании группы."""
    return cn_entities(db) if china_only(user) else None


def china_side_contract(c, db: Optional[Session] = None) -> bool:
    """Договор китайской стороны (для правки): наша сторона — китайская компания группы или контрагент — завод из КНР.
    Договоры российской компании с российскими клиентами сюда не входят (их видно, но правит юрист/КД/ФД/ЗГД)."""
    db = db or object_session(c)
    if db is None:
        return False
    return bool((c.own_entity_id and c.own_entity_id in cn_entities(db)) or (c.cp_kind == "factory" and c.cp_id and c.cp_id in cn_factories(db)))
