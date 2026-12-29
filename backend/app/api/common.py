from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser
from ..core.roles import Role, filter_payload
from ..core.workflow import LOGISTICS_VISIBLE_FROM, DealStatus
from ..models import Deal
from ..core.clock import today as msk_today


def payment_terms_set(deal: Deal) -> bool:
    """Задача 1: условия оплаты клиента заданы КД явно. Без альтернатив — на сделке; с альтернативами — у каждого предложения."""
    if deal.has_alternatives:
        offers = [v for v in deal.variants if not v.is_default]
        return bool(offers) and all(v.client_payments for v in offers)
    return bool(deal.client_payments)


def serialize(obj, exclude: set[str] | None = None) -> dict[str, Any]:
    """ORM → dict (столбцы таблицы)."""
    out = {}
    for c in obj.__table__.columns:
        if c.name in {"accepted_kp","client_offer","machine_group_plan","competitor_price"} or (exclude and c.name in exclude):
            continue
        v = getattr(obj, c.name)
        if hasattr(v, "isoformat"):
            v = v.isoformat()
        elif hasattr(v, "value"):
            v = v.value
        out[c.name] = v
    return out


def can_fill_calculation(user: CurrentUser, deal: Deal) -> bool:
    if deal.archived_at:
        return False
    if deal.status in (DealStatus.LOGISTICS_CALC, DealStatus.SERVICE_CALC, DealStatus.REWORK):
        return True
    return user.has(Role.CD, Role.GD) and deal.status in (DealStatus.DRAFT, DealStatus.CALC_READY)


def is_deal_owner(user: CurrentUser, deal: Deal) -> bool:
    """Ответственный по сделке: менеджер сделки или КД, заведший сделку на себя."""
    return user.acts_as_manager(deal) or (user.has(Role.CD) and user.manages(deal))


def can_see_deal(user: CurrentUser, deal: Deal) -> bool:
    if getattr(deal, "deleted_at", None):   # удалённая сделка — только в корзине (КД, ЗГД)
        return False
    if user.has(Role.CD, Role.FD, Role.GD):
        return True
    if user.acts_as_manager(deal):
        return True
    if user.deal_level(deal.id):   # D-342: участник сделки (просмотр или полный доступ), срок и снятие — в access_service.deal_grants
        return True
    if user.has(Role.LOGISTICIAN) and deal.status in LOGISTICS_VISIBLE_FROM:
        return True
    if user.has(Role.SERVICE_HEAD) and deal.service_flag and deal.status not in (DealStatus.DRAFT,):
        return True
    if user.has(Role.SERVICE_HEAD) and deal.status in (DealStatus.EXECUTION, DealStatus.CLOSED):
        return True   # приёмка машин на заводе и дальнейший сервис
    if user.has(Role.SERVICE_HEAD, Role.PURCHASING) and any(p.local_option_rows for p in deal.positions) and (
            deal.status != DealStatus.DRAFT or user.has(Role.SERVICE_HEAD)):
        return True   # задача 6: опции РФ оценивает сервис, в будущем — закупки; сервису задача «оценить установку» ставится уже в черновике (D-147)
    if user.has(Role.WARRANTY) and deal.status in (DealStatus.EXECUTION, DealStatus.CLOSED):
        return True   # D-257: специалист по гарантии — поставленные сделки (поставка, приёмка, документы машин); цены закрыты матрицей
    if user.has(Role.LAWYER):   # юрист проверяет документы любой сделки (тендер, договор, протокол разногласий)
        return True
    if user.has(Role.INTL_CN):   # D-246: сделки китайского направления
        from ..services.china_scope import china_deal
        if china_deal(deal):
            return True
    if user.has(Role.OBSERVER):
        return observer_sees(user.observer_scope or {}, deal)
    return False


POST_WIN = (DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED)


def observer_sees(scope: dict, deal: Deal) -> bool:
    """Область наблюдателя: пустая область — ничего не видно. Срез по клиентам, менеджерам, сделкам, фазе (sale | contract) и сроку доступа."""
    from datetime import date
    until = scope.get("until")
    if until and str(until) < msk_today().isoformat():
        return False
    ok = False
    if scope.get("all"):
        ok = True
    if deal.id in (scope.get("deal_ids") or []):
        ok = True
    if deal.client_id in (scope.get("client_ids") or []):
        ok = True
    if deal.manager_id in (scope.get("manager_ids") or []):
        ok = True
    if not ok:
        return False
    phase = scope.get("phase")
    if phase == "sale" and deal.status in POST_WIN:
        return False
    if phase == "contract" and deal.status not in POST_WIN:
        return False
    return True


def get_deal_or_404(db: Session, deal_id: str, user: CurrentUser) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None or not can_see_deal(user, deal):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Сделка не найдена")
    user.enter_deal(deal.id)   # D-342: права участника — и для адресов без deal_id в пути (позиции, документы)
    return deal


def lock_active_deal(db: Session, deal_id: str, user: CurrentUser) -> Deal:
    """Сериализация переходов; права и архив проверяются после получения блокировки."""
    deal = db.get(Deal, deal_id, with_for_update=True, populate_existing=True)
    if deal is None or not can_see_deal(user, deal):
        raise HTTPException(404, "Сделка не найдена")
    if deal.archived_at:
        raise HTTPException(409, "Архивная сделка доступна только для просмотра")
    user.enter_deal(deal.id)
    return deal


def lock_outcome_group(db: Session, deal_id: str, user: CurrentUser) -> tuple[Deal, list[Deal]]:
    """Один порядок блокировок для связанных заявок — два одновременных итога не пересекаются."""
    before = get_deal_or_404(db, deal_id, user)
    group_id = before.request_group_id
    if not group_id:
        deal = lock_active_deal(db, deal_id, user)
        if deal.request_group_id:
            raise HTTPException(409, "Состав связанных заявок изменился. Повторите операцию")
        return deal, []
    peers = list(db.scalars(select(Deal).where(Deal.request_group_id == group_id).order_by(Deal.id)
                           .with_for_update().execution_options(populate_existing=True)))
    deal = next((p for p in peers if p.id == deal_id), None)
    if deal is None or not can_see_deal(user, deal):
        raise HTTPException(404, "Сделка не найдена")
    if deal.archived_at:
        raise HTTPException(409, "Архивная сделка доступна только для просмотра")
    return deal, [p for p in peers if p.id != deal_id]


def position_payload(p) -> dict[str, Any]:
    from ..services import machine_binding as mb
    d = serialize(p)
    d["type_block"] = mb.block(p)                                                   # D-352: почему тип не пускает дальше
    d["tech_param_rows"] = [serialize(r) for r in (p.tech_param_rows or [])]        # задача 4
    d["local_options"] = [serialize(o) for o in (p.local_option_rows or [])]        # задача 6
    if d["local_options"]:   # D-312: действующая ставка НДС — опции или договора поставщика; None — «НДС не указан»
        from sqlalchemy.orm import object_session
        from ..models import Contract
        from ..services.deal_calc import option_vat_pct
        db = object_session(p)
        for o, row in zip(p.local_option_rows, d["local_options"]):
            c = db.get(Contract, o.contract_id) if (db is not None and o.contract_id) else None
            row["vat_effective"] = option_vat_pct(o, c)
            row["vat_from_contract"] = o.vat_rate is None and row["vat_effective"] is not None
    d["images"] = [serialize(i) for i in (p.image_rows or [])]                      # задача 10
    # код ТН ВЭД из карточки оборудования каталога — подсказка логисту, пока в позиции код не введён
    if not (p.logistics or {}).get("hs_code"):
        from sqlalchemy import select
        from sqlalchemy.orm import object_session
        from ..models import EquipmentModel
        db = object_session(p)
        from ..services.catalog_service import find_model
        m = find_model(db, p.factory_id, p.model, p.machine_type) if db else None
        if m is not None and m.default_hs_code:
            d["catalog_hs"] = {**(m.hs_info or {}), "code": m.default_hs_code}
    return d


def deal_payload(deal: Deal, user: CurrentUser, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    data = serialize(deal, exclude={"accepted_kp"})
    data["client_name"] = deal.client.name if deal.client else None
    data["positions"] = [position_payload(p) for p in deal.positions]
    data["variants"] = [serialize(v) for v in deal.variants]
    data["batches"] = [serialize(b) for b in deal.batches]
    data["offer"] = next((serialize(v) for v in deal.variants if v.is_default), None)   # задача 5: одно предложение без выбора вариантов
    data["payment_terms_set"] = payment_terms_set(deal)
    from ..services.execution_service import status_detail
    data["status_detail"] = status_detail(deal)
    if extra:
        data.update(extra)
    # D-342: доступ участника — для интерфейса (кнопки менеджера при полном доступе)
    data["my_access"] = user.deal_level(deal.id)
    data["i_manage"] = user.manages(deal)
    if user.in_deal == deal.id:
        data["my_perms"] = dict(user.perms)   # уровни полей внутри сделки участника — для кнопок и вкладок интерфейса
    # менеджер видит цену только после утверждения (участник с просмотром — так же, как менеджер)
    if (user.has(Role.MANAGER) or user.deal_level(deal.id) == "view") and not user.has(Role.CD, Role.FD, Role.GD) and deal.status in (
            DealStatus.DRAFT, DealStatus.LOGISTICS_CALC, DealStatus.SERVICE_CALC, DealStatus.CALC_READY,
            DealStatus.CD_APPROVAL, DealStatus.FD_VISA, DealStatus.GD_VISA, DealStatus.REWORK):
        for v in data["variants"] + ([data["offer"]] if data["offer"] else []):
            for k in ("price_rub", "price_amount", "price_fx_rate"):
                v.pop(k, None)
    # юрист видит цену и условия оплаты только с выигрыша — когда они нужны для договора
    if user.has(Role.LAWYER) and not user.has(Role.CD, Role.FD, Role.GD, Role.MANAGER) and deal.status not in POST_WIN:
        for v in data["variants"] + ([data["offer"]] if data["offer"] else []):
            for k in ("price_rub", "price_amount", "price_fx_rate", "client_payments", "factory_payments"):
                v.pop(k, None)
        for k in ("client_payments", "client_payments_alt", "factory_payments", "bank_guarantee", "advance_guarantee"):
            data.pop(k, None)
    return filter_payload(data, user)
