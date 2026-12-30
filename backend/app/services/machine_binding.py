"""D-352: тип машины позиции определяется только каталогом.

Источник — Position.machine_type_id. Название в Position.machine_type, строка 1.1 таблицы и поля 1.1 опросника — производные:
их приводит к каталогу событие before_flush, поэтому ТЗ, RFQ, ИИ и правка таблицы тип не меняют. Слова клиента — client_type_text.
Прежние позиции (type_from_catalog = false) не перепривязываются.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import event, func, inspect, select
from sqlalchemy.orm import Session

from ..core.roles import Role
from ..models import (ClientRequest, ClientRequestItem, Deal, DealStatus, EquipmentModel, FactoryForm, FactoryOffer, FeedEntry, MachineSection, MachineType,
                      MachineTypeRequest, Position, PositionTechParam, Task, TechnicalRelease, TechParamTemplate)

OPEN = ("pending", "returned")


def clean(text: Optional[str]) -> str:
    return " ".join(str(text or "").split())


def by_name(db: Session, name: Optional[str], pending: bool = False) -> Optional[MachineType]:
    """Тип каталога по названию без учёта регистра: утверждённый и с разделом (pending — также ждущий решения ЗГД)."""
    n = clean(name)
    if not n:
        return None
    with db.no_autoflush:
        t = db.scalars(select(MachineType).where(func.lower(MachineType.name) == n.lower())).first()
    return t if t is not None and t.section_id and (t.status == "approved" or (pending and t.status == "pending")) and not is_archived(db, t) else None


def archive_section(sec: Optional[MachineSection]) -> bool:
    """D-355: раздел «Архив» (или «Архив …») классификатора — его типы не предлагаются, даже если сами не убраны в архив."""
    return sec is not None and re.match(r"архив\b", clean(sec.name).lower()) is not None


def is_archived(db: Session, t: Optional[MachineType]) -> bool:
    if t is None:
        return False
    with db.no_autoflush:
        return t.status == "archived" or bool(t.section_id) and archive_section(db.get(MachineSection, t.section_id))


def _archive_sections(db: Session) -> list[str]:
    return [s.id for s in db.scalars(select(MachineSection)) if archive_section(s)]


def archived(db: Session, name: Optional[str]) -> bool:
    n = clean(name).lower()
    return bool(n) and any(is_archived(db, t) for t in db.scalars(select(MachineType).where(func.lower(MachineType.name) == n)).all())


def names(db: Session, pending: bool = False) -> list[str]:
    st = ("approved", "pending") if pending else ("approved",)
    return list(db.scalars(select(MachineType.name).where(MachineType.status.in_(st), MachineType.section_id.is_not(None), MachineType.section_id.not_in(_archive_sections(db))).order_by(MachineType.name)).all())


# ------------------------------------------------------------------ сквозная привязка

def _set_field(store: Optional[dict], name: str) -> Optional[dict]:
    e = (store or {}).get("1.1")
    if isinstance(e, dict) and e.get("value") != (name or None) and (name or e.get("value")):
        return {**store, "1.1": {**e, "value": name or None}}
    return None


def _follow(p: Position) -> None:
    for key in ("tech_params", "logistics_params"):
        new = _set_field(getattr(p, key), p.machine_type)
        if new is not None:
            setattr(p, key, new)
    rfq = (p.tech_params or {}).get("_rfq")        # снимок импорта ответа завода: его читает «Техника»
    new = _set_field(rfq.get("fields"), p.machine_type) if isinstance(rfq, dict) else None
    if new is not None:
        p.tech_params = {**p.tech_params, "_rfq": {**rfq, "fields": new}}


@event.listens_for(Session, "before_flush")
def _guard(db: Session, _ctx, _instances) -> None:
    with db.no_autoflush:
        for p in [x for x in (*db.new, *db.dirty) if isinstance(x, Position)]:
            fresh = p in db.new
            if fresh and p.type_from_catalog is None:
                p.type_from_catalog = True
            if not p.type_from_catalog:
                continue
            if not p.machine_type_id and clean(p.machine_type):
                t = by_name(db, p.machine_type, pending=True)
                if t is not None:
                    p.machine_type_id = t.id
                elif fresh and not p.client_type_text:
                    p.client_type_text = p.machine_type
            t = db.get(MachineType, p.machine_type_id) if p.machine_type_id else None
            if fresh and is_archived(db, t):   # D-353: копия позиции не продлевает архивный тип
                p.client_type_text = p.client_type_text or t.name
                p.machine_type_id = t = None
            want = t.name if t is not None else ""
            moved = (p.machine_type or "") != want
            if moved:
                p.machine_type = want
            _follow(p)
            if moved and not fresh:
                for r in p.tech_param_rows or []:
                    if r.code == "1.1" and r.value_ru != want:
                        r.value_ru = want
        for r in [x for x in (*db.new, *db.dirty) if isinstance(x, PositionTechParam) and x.code == "1.1"]:
            p = db.get(Position, r.position_id) if r.position_id else None
            if p is not None and p.type_from_catalog and (r.value_ru or "") != (p.machine_type or ""):
                r.value_ru = p.machine_type or ""


def block(p: Position, db: Optional[Session] = None) -> str:
    """Почему позиция не может идти дальше; пусто — тип утверждён. Прежние позиции не блокируются."""
    if p.type_from_catalog is False:
        return ""
    db = db or inspect(p).session
    t = db.get(MachineType, p.machine_type_id) if p.machine_type_id else None
    if t is None:
        return "выберите тип машины из каталога"
    return "" if t.status in ("approved", "archived") else f"тип «{t.name}» ждёт решения ЗГД"


def require(positions: Iterable[Position]) -> None:
    bad = [f"{p.designation or p.model or p.client_type_text or 'позиция'}: {b}" for p in positions if (b := block(p))]
    if bad:
        raise HTTPException(409, "Дальше нельзя — " + "; ".join(bad))


def choose(db: Session, name: Optional[str], type_id: Optional[str] = None) -> MachineType:
    """Выбор человека: тип утверждён или уже предложен ЗГД; иной текст не принимается."""
    t = db.get(MachineType, type_id) if type_id else by_name(db, name, pending=True)
    if is_archived(db, t) or t is None and archived(db, name):
        raise HTTPException(422, f"Тип «{t.name if t else clean(name)}» в архиве. Выберите действующий тип каталога")
    if t is None or not t.section_id or t.status not in ("approved", "pending"):
        raise HTTPException(422, (f"Типа «{clean(name)}» нет в каталоге. " if clean(name) else "") + "Выберите тип машины из каталога. Если нужного типа нет, предложите новый — его утвердит ЗГД")
    return t


def for_new_deal(db: Session, type_id: Optional[str]) -> tuple[MachineType, Optional[MachineTypeRequest]]:
    """D-355: сделка ГШО — с действующим типом каталога или с новым типом, заявка на который сейчас у ЗГД."""
    if not clean(type_id):
        raise HTTPException(422, "Выберите тип техники из каталога. Если нужного типа нет, предложите новый — его утвердит ЗГД")
    t = db.get(MachineType, type_id, with_for_update={"read": True}, populate_existing=True)
    if t is None:
        raise HTTPException(422, "Такого типа нет в каталоге. Выберите тип техники из списка")
    choose(db, None, t.id)
    if t.status == "approved":
        return t, None
    r = db.scalars(select(MachineTypeRequest).where(MachineTypeRequest.type_id == t.id, MachineTypeRequest.kind == "new", MachineTypeRequest.status.in_(OPEN))).first()
    if r is None or r.status != "pending":
        raise HTTPException(422, f"Тип «{t.name}» не утверждён, а заявка ЗГД " + ("на доработке у автора" if r is not None else "не оформлена") + ". Выберите действующий тип или отправьте заявку")
    return t, r


def link_deal(db: Session, r: MachineTypeRequest, deal: Deal, user) -> None:
    """Заявка, поданная до создания сделки, становится заявкой этой сделки: видна в ней, у ЗГД — задача."""
    if r.deal_id is None and r.requested_by == user.id:
        r.deal_id = deal.id
        db.flush()
        _ask(db, r)


# ------------------------------------------------------------------ смена типа

def started(db: Session, p: Position) -> str:
    """С какого события техпроработка начата (после него тип меняет только ЗГД); пусто — ещё не начата."""
    deal = db.get(Deal, p.deal_id)
    if deal.status != DealStatus.DRAFT:
        return "сделка передана на расчёт"
    if db.scalar(select(FactoryOffer.id).where(FactoryOffer.source_position_id == p.id, FactoryOffer.request_sent_at.is_not(None)).limit(1)):
        return "запрос отправлен заводу"
    if any(f.digest or f.response for f in db.scalars(select(FactoryForm).where(FactoryForm.position_id == p.id))):
        return "заводу выдана форма ответа"
    if db.scalar(select(TechnicalRelease.id).where(TechnicalRelease.deal_id == deal.id).limit(1)):
        return "выпущены технические формы"
    return ""


def _apply(db: Session, p: Position, t: MachineType, user_id: Optional[str], basis: str, asked_by: Optional[str] = None) -> None:
    from .deal_service import audit
    before = {"machine_type": p.machine_type, "machine_type_id": p.machine_type_id}
    if not p.type_from_catalog:   # человек выбрал тип по каталогу — дальше позиция ведётся по новым правилам
        p.client_type_text = p.client_type_text or p.machine_type or ""
        p.type_from_catalog = True
    p.machine_type_id, p.machine_type = t.id, t.name
    for r in p.tech_param_rows or []:
        if r.code == "1.1":
            r.value_ru = t.name
    _follow(p)
    audit(db, user_id, p.deal_id, "position", p.id, "machine_type", before, {"machine_type": t.name, "machine_type_id": t.id, "requested_by": asked_by}, basis)
    if before["machine_type"]:
        db.add(FeedEntry(deal_id=p.deal_id, kind="system", subject=f"Тип машины: {before['machine_type']} → {t.name}", body=basis, user_id=user_id))


def _open_for(db: Session, p: Position) -> Optional[MachineTypeRequest]:
    return db.scalars(select(MachineTypeRequest).where(MachineTypeRequest.position_id == p.id, MachineTypeRequest.status.in_(OPEN))).first()


def change(db: Session, p: Position, t: MachineType, user, reason: str = "") -> Optional[MachineTypeRequest]:
    """Смена типа. До начала техпроработки — сразу; после — заявка ЗГД с основанием (сам ЗГД меняет сразу, основание обязательно)."""
    if t.id == p.machine_type_id:
        return None
    why = started(db, p)
    old = _open_for(db, p)
    if not why or not p.machine_type:
        if old is not None and old.kind == "change":
            raise HTTPException(409, "По позиции уже есть заявка ЗГД на смену типа")
        _apply(db, p, t, user.id, clean(reason) or "выбор по каталогу")
        return None
    reason = clean(reason)
    if len(reason) < 5:
        raise HTTPException(409, {"message": f"Тип меняется через ЗГД: {why}. Укажите основание", "needs_reason": True, "started": why})
    if t.status != "approved":
        raise HTTPException(409, "Новый тип ещё не утверждён ЗГД")
    if old is not None:
        raise HTTPException(409, "По позиции уже есть заявка ЗГД")
    r = MachineTypeRequest(kind="change", deal_id=p.deal_id, position_id=p.id, type_id=t.id, from_type=p.machine_type, name=t.name,
                           section_id=t.section_id, justification=reason, requested_by=user.id)
    db.add(r)
    db.flush()
    if user.has(Role.GD):
        approve(db, r, user)
    else:
        _ask(db, r)
    return r


# ------------------------------------------------------------------ новый тип и решение ЗГД

def similar(db: Session, name: str, limit: int = 5) -> list[dict]:
    """Похожие типы каталога: те же слова или близкое написание — чтобы не завести дубль."""
    n = clean(name).lower()
    if len(n) < 2:
        return []
    words = {w[:5] for w in re.findall(r"[\w]+", n) if len(w) > 2}
    out = []
    for t in db.scalars(select(MachineType).where(MachineType.section_id.is_not(None), MachineType.status != "archived", MachineType.section_id.not_in(_archive_sections(db)))):
        m = t.name.lower()
        tw = {w[:5] for w in re.findall(r"[\w]+", m) if len(w) > 2}
        score = max(SequenceMatcher(None, n, m).ratio(), len(words & tw) / max(len(words | tw), 1))
        if score >= 0.6 or n in m or m in n:
            out.append((score, t))
    return [{"id": t.id, "name": t.name, "code": t.code, "status": t.status} for _, t in sorted(out, key=lambda x: (-x[0], x[1].name))[:limit]]


def _users(db: Session, *roles: str):
    from .legal_contracts import role_users
    return role_users(db, *roles)


def _ask(db: Session, r: MachineTypeRequest) -> None:
    """Задача ЗГД (по сделке) или уведомление (из каталога)."""
    from .deal_service import notify
    from ..core.clock import today
    from ..core.workflow import add_business_days
    title = f"Смена типа машины: {r.from_type} → {r.name}" if r.kind == "change" else f"Новый тип машины «{r.name}» на утверждение"
    if r.deal_id:
        db.add(Task(deal_id=r.deal_id, role=Role.GD.value, assignee_id=None, block=f"machine_type:{r.id}", title=title[:255], due=add_business_days(today(), 1)))
    else:
        for u in _users(db, "gd"):
            notify(db, None, u.id, "machine_type", None, title + ": Каталог → На подтверждение")


def _close(db: Session, r: MachineTypeRequest, user, status: str, comment: str = "", result: str = "") -> None:
    from .deal_service import audit, notify
    r.status, r.comment, r.decided_by, r.decided_at, r.result = status, clean(comment), user.id, datetime.now(timezone.utc), result
    for t in db.scalars(select(Task).where(Task.block == f"machine_type:{r.id}", Task.done_at.is_(None))):
        t.done_at = r.decided_at
    word = {"approved": "утверждён", "replaced": f"заменён на «{result}»", "returned": "возвращён на доработку", "rejected": "отклонён"}[status]
    head = f"Смена типа на «{r.name}»" if r.kind == "change" else f"Тип машины «{r.name}»"
    text = f"{head}: {word}" + (f". {r.comment}" if r.comment else "")
    deal = db.get(Deal, r.deal_id) if r.deal_id else None
    if r.requested_by and r.requested_by != user.id:
        notify(db, deal, r.requested_by, "machine_type", None, (f"{deal.number}: " if deal else "") + text)
    if deal is not None:
        db.add(FeedEntry(deal_id=deal.id, kind="system", subject=text[:512], body="", user_id=user.id))
    audit(db, user.id, r.deal_id, "machine_type_request", r.id, status, None,
          {"kind": r.kind, "from": r.from_type, "name": r.name, "result": result, "requested_by": r.requested_by, "position_id": r.position_id}, r.comment or r.justification)


def _check_name(db: Session, name: str, skip: Optional[str] = None) -> str:
    n = clean(name)
    if not n:
        raise HTTPException(422, "Укажите название типа")
    if len(n) > 255:
        raise HTTPException(422, "Название типа длиннее 255 знаков")
    t = db.scalars(select(MachineType).where(func.lower(MachineType.name) == n.lower(), MachineType.id != (skip or ""))).first()
    if t is not None:
        raise HTTPException(409, f"Такой тип уже есть: «{t.name}»" + (" — ждёт решения ЗГД" if t.status == "pending" else " — в архиве, вернуть его может ЗГД" if t.status == "archived" else "" if t.section_id else " — ЗГД может отнести его к разделу классификатора"))
    return n


def _live_section(sec: Optional[MachineSection]) -> None:
    if archive_section(sec):
        raise HTTPException(422, "Это архивный раздел. Выберите действующий раздел классификатора")


def _number(db: Session, t: MachineType, sec: MachineSection) -> None:
    from . import machine_catalog as mc
    if t.section_id != sec.id or not t.no:
        old = db.get(MachineSection, t.section_id) if t.section_id and t.section_id != sec.id else None
        t.no = mc.next_no(db, sec)
        t.section_id, t.code = sec.id, mc.type_code(sec.code, t.no)
        if old is not None:
            mc.renumber(db, old)


def propose(db: Session, user, name: str, section_id: Optional[str], *, name_zh: str = "", purpose: str = "", justification: str = "", deal: Optional[Deal] = None,
            position: Optional[Position] = None, attachment_id: Optional[str] = None) -> tuple[MachineType, MachineTypeRequest]:
    """Новый тип: заявка ЗГД. Предложенный тип сразу ставится в позицию (если техпроработка не начата), но не пускает её дальше.
    ЗГД заводит тип сразу утверждённым. Код присваивается при утверждении."""
    name = _check_name(db, name)
    sec = db.get(MachineSection, section_id) if section_id else None
    if section_id and sec is None:
        raise HTTPException(422, "Раздел не найден")
    _live_section(sec)
    if position is not None and (o := _open_for(db, position)) is not None:
        raise HTTPException(409, f"По позиции уже есть заявка ЗГД: «{o.name}»")
    t = MachineType(name=name, name_zh=clean(name_zh), section_id=sec.id if sec else None, status="pending", proposed_by=user.id)
    db.add(t)
    db.flush()
    r = MachineTypeRequest(kind="new", deal_id=deal.id if deal else None, position_id=position.id if position else None, type_id=t.id,
                           from_type=position.machine_type if position else "", name=name, section_id=t.section_id, purpose=purpose.strip(),
                           justification=justification.strip(), attachment_id=attachment_id, requested_by=user.id)
    db.add(r)
    db.flush()
    from .deal_service import audit
    audit(db, user.id, r.deal_id, "machine_type_request", r.id, "create", after={"name": name, "section": sec.code if sec else "", "purpose": purpose}, comment=r.justification)
    if position is not None and (not position.machine_type or not started(db, position)):
        _apply(db, position, t, user.id, "предложен новый тип, ждёт решения ЗГД")
    if user.has(Role.GD) and sec is not None:
        approve(db, r, user)
    else:
        _ask(db, r)
    return t, r


def ensure_type(db: Session, name: str, user_id: Optional[str]) -> Optional[MachineType]:
    """Тип для модели завода по тексту: найденный или новый на утверждении ЗГД (вне сделки)."""
    n = clean(name)
    if not n:
        return None
    t = db.scalars(select(MachineType).where(func.lower(MachineType.name) == n.lower())).first()
    if t is None:
        t = MachineType(name=n, status="pending", proposed_by=user_id)
        db.add(t)
        db.flush()
        r = MachineTypeRequest(kind="new", type_id=t.id, name=n, justification="заведён вместе с моделью завода", requested_by=user_id)
        db.add(r)
        db.flush()
        _ask(db, r)
    return t


def _pending(r: MachineTypeRequest) -> None:
    if r.status != "pending":
        raise HTTPException(409, "Заявка уже рассмотрена" if r.status != "returned" else "Заявка на доработке у автора")


def _rename(db: Session, t: MachineType, new: str) -> None:
    old, t.name = t.name, new
    for p in db.scalars(select(Position).where((Position.machine_type_id == t.id) | (Position.machine_type == old))):
        p.machine_type = new
        for x in p.tech_param_rows or []:
            if x.code == "1.1" and p.type_from_catalog:
                x.value_ru = new
    for m in db.scalars(select(EquipmentModel).where(EquipmentModel.machine_type_id == t.id)):
        m.machine_type = new
    _items(db, old, new)


def _items(db: Session, old: str, new: str) -> None:
    """Строки непринятых запросов клиента: новое название типа; пусто — тип нужно выбрать снова."""
    from .client_request import FLAG_TYPE
    for it in db.scalars(select(ClientRequestItem).join(ClientRequest, ClientRequest.id == ClientRequestItem.request_id)
                         .where(ClientRequestItem.machine_type == old, ClientRequest.status.in_(("draft", "approval")))):
        it.machine_type = new
        if not new:
            it.flags = [*[f for f in it.flags or [] if f != FLAG_TYPE], FLAG_TYPE]


def approve(db: Session, r: MachineTypeRequest, user, name: str = "", section_id: Optional[str] = None, name_zh: str = "", comment: str = "") -> None:
    _pending(r)
    t = db.get(MachineType, r.type_id) if r.type_id else None
    if t is None:
        raise HTTPException(409, "Предложенный тип удалён")
    p = db.get(Position, r.position_id) if r.position_id else None
    if r.kind == "new":
        sec = db.get(MachineSection, section_id or t.section_id or "")
        if sec is None:
            raise HTTPException(422, "Выберите раздел классификатора")
        _live_section(sec)
        new = _check_name(db, name, t.id) if clean(name) else t.name
        if new != t.name:
            _rename(db, t, new)
        if clean(name_zh):
            t.name_zh = clean(name_zh)
        _number(db, t, sec)
        t.status = "approved"
        r.section_id = sec.id
    _close(db, r, user, "approved", comment, t.name)
    if p is not None and p.machine_type_id != t.id:
        _apply(db, p, t, user.id, r.justification or r.comment or "решение ЗГД", r.requested_by)


def _drop(db: Session, t: MachineType, target: Optional[MachineType], user, basis: str) -> int:
    """Убрать неутверждённый тип: позиции и модели получают выбранный существующий; без него позиции снова ждут выбора."""
    n = 0
    for p in db.scalars(select(Position).where((Position.machine_type_id == t.id) | (Position.machine_type == t.name))).all():
        n += 1
        if target is not None and p.type_from_catalog:
            _apply(db, p, target, user.id, basis)
        elif target is not None:
            p.machine_type = target.name
        elif p.type_from_catalog:
            p.machine_type_id, p.machine_type = None, ""
    for m in db.scalars(select(EquipmentModel).where(EquipmentModel.machine_type_id == t.id)).all():
        m.machine_type_id = target.id if target else None
        m.machine_type = target.name if target else m.machine_type
    for d in db.scalars(select(Deal).where(Deal.machine_type_id == t.id)).all():
        d.machine_type_id = target.id if target else None
    _items(db, t.name, target.name if target else "")
    db.flush()
    db.execute(TechParamTemplate.__table__.delete().where(TechParamTemplate.machine_type_id == t.id))
    for x in db.scalars(select(MachineTypeRequest).where(MachineTypeRequest.type_id == t.id)):
        x.type_id = None
    db.flush()
    db.delete(t)
    db.flush()
    return n


def replace(db: Session, r: MachineTypeRequest, user, target_id: str, comment: str = "") -> None:
    """Выбрать существующий тип вместо предложенного."""
    _pending(r)
    target = db.get(MachineType, target_id)
    if target is None or target.status != "approved" or not target.section_id or target.id == r.type_id or is_archived(db, target):
        raise HTTPException(422, "Выберите утверждённый тип каталога")
    _close(db, r, user, "replaced", comment, target.name)
    t = db.get(MachineType, r.type_id) if r.kind == "new" and r.type_id else None
    if t is not None:
        _drop(db, t, target, user, comment or "ЗГД выбрал существующий тип")
    p = db.get(Position, r.position_id) if r.position_id else None
    if p is not None and p.machine_type_id != target.id:
        _apply(db, p, target, user.id, r.justification or comment or "решение ЗГД", r.requested_by)


def reject(db: Session, r: MachineTypeRequest, user, comment: str) -> None:
    if r.status not in OPEN:
        raise HTTPException(409, "Заявка уже рассмотрена")
    if len(clean(comment)) < 3:
        raise HTTPException(422, "Укажите причину отказа")
    _close(db, r, user, "rejected", comment)
    t = db.get(MachineType, r.type_id) if r.kind == "new" and r.type_id else None
    if t is not None and t.status == "pending":
        _drop(db, t, None, user, comment)


def send_back(db: Session, r: MachineTypeRequest, user, comment: str) -> None:
    _pending(r)
    if len(clean(comment)) < 3:
        raise HTTPException(422, "Напишите, что доработать")
    _close(db, r, user, "returned", comment)


def resubmit(db: Session, r: MachineTypeRequest, name: str, section_id: Optional[str], purpose: str, justification: str) -> None:
    if r.status != "returned":
        raise HTTPException(409, "Доработать можно только возвращённую заявку")
    if r.kind == "new":
        t = db.get(MachineType, r.type_id) if r.type_id else None
        sec = db.get(MachineSection, section_id or "")
        if t is None or sec is None:
            raise HTTPException(422, "Выберите раздел")
        _live_section(sec)
        new = _check_name(db, name, t.id)
        if new != t.name:
            _rename(db, t, new)
        t.section_id = r.section_id = sec.id
        r.name, r.purpose = new, purpose.strip()
    r.justification = justification.strip() or r.justification
    r.status, r.decided_by, r.decided_at = "pending", None, None
    db.flush()
    _ask(db, r)


# ------------------------------------------------------------------ архив типов (D-353)

def archive(db: Session, t: MachineType, user) -> None:
    """Тип больше не предлагается. Позиции, модели и шаблоны с ним не меняются; строки непринятых запросов клиента ждут нового выбора."""
    from .deal_service import audit
    if t.status != "approved":
        raise HTTPException(409, "Тип уже в архиве" if t.status == "archived" else "Тип ждёт решения ЗГД: утвердите, замените или отклоните заявку")
    if db.scalar(select(MachineTypeRequest.id).where(MachineTypeRequest.type_id == t.id, MachineTypeRequest.status.in_(OPEN)).limit(1)):
        raise HTTPException(409, "На этот тип есть нерассмотренная заявка. Сначала решите её")
    t.status = "archived"
    _items(db, t.name, "")
    audit(db, user.id, None, "machine_type", t.id, "archive", {"status": "approved"}, {"status": "archived", "name": t.name})


def restore(db: Session, t: MachineType, user) -> None:
    from .deal_service import audit
    if t.status != "archived":
        raise HTTPException(409, "Тип не в архиве")
    t.status = "approved"
    audit(db, user.id, None, "machine_type", t.id, "restore", {"status": "archived"}, {"status": "approved", "name": t.name})


# ------------------------------------------------------------------ прежние сделки: отчёт без изменений

def legacy_report(db: Session) -> list[dict]:
    """Позиции до D-352 в незавершённых сделках, тип которых не совпадает с каталогом. Только чтение."""
    types = {t.name.lower(): t for t in db.scalars(select(MachineType))}
    ids = {t.id: t for t in types.values()}
    models = {m.id: m for m in db.scalars(select(EquipmentModel))}
    out = []
    q = (select(Position, Deal).join(Deal, Deal.id == Position.deal_id)
         .where(Position.type_from_catalog.is_(False), Deal.archived_at.is_(None), Deal.deleted_at.is_(None),
                Deal.status.notin_([DealStatus.CLOSED, DealStatus.LOST, DealStatus.CANCELLED])).order_by(Deal.number.desc(), Position.created_at))
    for p, d in db.execute(q):
        name = clean(p.machine_type)
        t = types.get(name.lower())
        m = models.get(p.equipment_model_id or "")
        mt = ids.get(m.machine_type_id or "") if m else None
        if not name:
            issue = "тип не указан"
        elif t is None:
            issue = "нет в каталоге"
        elif is_archived(db, t):
            issue = "тип в архиве"
        elif t.status != "approved":
            issue = "тип не утверждён"
        elif not t.section_id:
            issue = "тип без раздела"
        elif mt is not None and mt.id != t.id and mt.section_id:
            issue = f"у модели в каталоге — «{mt.name}»"
        else:
            continue
        near = [mt.name] if mt is not None and mt.section_id and mt.status == "approved" else [x["name"] for x in similar(db, name, 3) if x["status"] == "approved" and x["name"] != name]
        out.append({"deal_id": d.id, "deal": d.number, "position_id": p.id, "model": p.designation or p.model, "machine_type": name, "issue": issue, "suggest": near[:1]})
    return out
