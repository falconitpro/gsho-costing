"""Продавец клиенту — компания группы.

Продавать клиентам могут несколько компаний (два юрлица в РФ). Новая сделка получает продавца по умолчанию
(одна компания с is_default_seller, задаёт ЗГД); в сделке продавца меняют ФД, ЗГД или КД.
КП, договор с клиентом, покупка у завода, денежный поток и НДС берут продавца сделки — не «первую компанию с отметкой».
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Deal, LegalEntity


def sellers(db: Session) -> list[LegalEntity]:
    """Компании группы, которые могут продавать клиентам: сначала продавец по умолчанию."""
    rows = db.scalars(select(LegalEntity).where(LegalEntity.sells_to_clients.is_(True), LegalEntity.is_active.is_(True)).order_by(LegalEntity.code)).all()
    return sorted(rows, key=lambda e: not e.is_default_seller)


def default_seller(db: Session) -> Optional[LegalEntity]:
    rows = sellers(db)
    return rows[0] if rows else None


def deal_seller(db: Session, deal: Optional[Deal]) -> Optional[LegalEntity]:
    """Продавец сделки; не задан или компания отключена — продавец по умолчанию."""
    if deal is not None and getattr(deal, "seller_entity_id", None):
        e = db.get(LegalEntity, deal.seller_entity_id)
        if e is not None and e.is_active and e.sells_to_clients:
            return e
    return default_seller(db)


def deal_seller_id(db: Session, deal: Optional[Deal]) -> Optional[str]:
    e = deal_seller(db, deal)
    return e.id if e else None


def default_seller_id(db: Session) -> Optional[str]:
    e = default_seller(db)
    return e.id if e else None
