"""«Персонал», этап 5 (ТЗ 6.8): кадровый учёт поверх существующих кадровых событий и приказов.

Принципы (docs/hr-payroll-stage5.md):
- кадровые события и приказы не заменяются — расширяются: договор и допсоглашение — дела «Персонала» по событию,
  отметка ЗУП, ЕФС-1 и записи трудовой книжки — ссылки на событие; событие не переписывается;
- официальный учёт — в ЗУП и СФР: CRM регистрирует номер, дату и автора («подтверждено вручную»), интеграции нет;
- «сформировано» ≠ «отправлено»: отправка ЕФС-1 — только с датой, автором и номером квитанции;
- бумажная трудовая книжка не создаётся автоматически — только по факту приёма книжки; форма не указана — видно в реестре;
- штатное расписание не дублируется: только проверка несоответствий по существующему справочнику;
- приказы по организации — документы Канцелярии; здесь только реестр со ссылками;
- условия оплаты в договоре — только зашифрованными (право «Оплата труда»); в списках, уведомлениях и журнале их нет;
- история только дописывается; version — оптимистичная блокировка; idem_key — повтор запроса не создаёт дубль.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc.calendar import DEFAULT_CALENDAR as CAL
from ..core.clock import today
from ..core.roles import EDIT, READ, Role
from ..models import (
    AuditLog, HrCase, HrCaseLink, HrContract, HrDepartment, HrEfsItem, HrEmployee, HrEmployeeEvent, HrEmployment,
    HrEventOrder, HrEventZup, HrOrgOrder, HrPosition, HrStaffSlot, HrTermination, HrWorkBook, HrWorkBookEntry, HrWorkBookMove,
    OfficeDoc, User,
)
from . import hr_cases as hcs
from . import hr_core as hc

NEEDS = {"ct_terms", "ct_legal", "ct_approve", "ct_sign", "ct_archive"}
CONTRACT_KINDS = ("contract", "amendment")
CONTRACT_STATUS = {"draft": "проект", "signed": "подписан", "cancelled": "отменён"}
TERMS = {"indefinite": "бессрочный", "fixed": "срочный"}
BOOK_FORMS = {"paper": "бумажная", "electronic": "электронная (сведения в СФР)"}
BOOK_BASES = {"application": "заявление о выборе (ст. 66.1 ТК)", "first_job": "впервые поступает на работу — только электронная",
              "law": "иное основание"}
MOVE_KINDS = {"received": "принята от сотрудника", "issued": "выдана сотруднику", "returned": "возвращена сотрудником",
              "stored": "передана на хранение", "lost": "утрачена", "form": "переход на электронную форму"}
EFS_KINDS = {"hire": "приём", "transfer": "перевод", "terminate": "увольнение"}
EFS_STATUS = {"todo": "не сформированы", "formed": "сформированы, не отправлены", "sent": "отправлены, квитанции нет",
              "accepted": "приняты СФР", "rejected": "не приняты СФР — исправить", "cancelled": "не требуются (событие отменено)"}
EFS_CHANNELS = {"tks": "ТКС (электронно)", "paper": "на бумаге (до 10 человек)", "other": "иначе"}
ORDER_TOPICS = {"pvtr": "Правила внутреннего трудового распорядка", "pay_policy": "Положение об оплате труда",
                "bonus": "Положение о премировании", "staffing": "Штатное расписание", "pd": "Положение о персональных данных",
                "other": "Другой локальный нормативный акт"}
ZUP_IMPORT_MARK = "загрузка из 1С ЗУП"   # событие загружено из файла ЗУП — уже есть в ЗУП
PAY_SECRET = ("salary", "allowances", "bonus", "note")
NO_PAY = "Условия оплаты видят сотрудники с правом «Оплата труда»"


def _seal(obj, aad: str) -> tuple[str, str]:
    from . import hr_crypto
    return hr_crypto.seal(obj, aad)


def _open(text: str, kid: str, aad: str):
    from . import hr_crypto
    return hr_crypto.unseal(text, kid, aad) if text else None


def _workdays_after(d: date, n: int) -> date:
    return CAL.add_working_days(d, n)


def _workday_on_or_after(d: date) -> date:
    while not CAL.is_workday(d):
        d += timedelta(days=1)
    return d


def _hist(obj, user, action: str, **kw) -> None:
    obj.history = [*(obj.history or []), {"action": action, "by": user.id if user else None, "at": today().isoformat(),
                                           **{k: (str(v) if isinstance(v, date) else v) for k, v in kw.items() if v not in (None, "")}}]


def _edit(user, msg: str = "Кадровый учёт ведут сотрудники с правом «Дела и процессы: правка»") -> None:
    hcs.need(user, "hr_cases", EDIT, msg)


def _read(user) -> None:
    hcs.need(user, "hr_cases", READ, "Кадровый учёт видят сотрудники с доступом к делам «Персонала»")


def _employer_ok(db: Session, user, employer_id: str) -> None:
    if not employer_id or not hc.in_scope(hcs.scope(db, user), employer_id):
        raise HTTPException(404, "Работодатель не найден")


def _event(db: Session, user, event_id: str) -> HrEmployeeEvent:
    ev = db.get(HrEmployeeEvent, event_id)
    if ev is None or not hc.in_scope(hcs.scope(db, user), ev.employer_id):
        raise HTTPException(404, "Кадровое событие не найдено")
    return ev


def _dead(db: Session, employment_id: str) -> set[str]:
    return hc.cancelled_ids(hc.events_of(db, [employment_id]).get(employment_id, []))


def _names(db: Session, ids: set, model) -> dict:
    return {r.id: r.name for r in db.scalars(select(model).where(model.id.in_(ids)))} if ids else {}


def event_order(db: Session, event_id: str) -> Optional[OfficeDoc]:
    """Действующий приказ Канцелярии по событию (D-208), если сформирован."""
    for ln in db.scalars(select(HrEventOrder).where(HrEventOrder.event_id == event_id).order_by(HrEventOrder.created_at.desc())):
        d = db.get(OfficeDoc, ln.office_doc_id)
        if d is not None and d.status != "cancelled":
            return d
    return None


def _order_date(db: Session, ev: HrEmployeeEvent) -> tuple[date, str]:
    """Дата, от которой считается срок ЕФС-1: подписанный приказ Канцелярии; без него — дата события (так и подписано)."""
    d = event_order(db, ev.id)
    if d is not None and d.status in hcs.SIGNED and (d.signed_on or d.reg_date):
        return d.signed_on or d.reg_date, "order"
    if ev.kind == "terminate":
        t = db.scalar(select(HrTermination).where(HrTermination.event_id == ev.id))
        if t is not None and t.order_signed_on:
            return t.order_signed_on, "order"
    return ev.effective_from, "event"


# ================================================================== штатное расписание: только проверка

def _occupancy(db: Session, employer_id: str, on: date, skip_employment: str = "") -> dict[str, float]:
    emps = [e for e in db.scalars(select(HrEmployment).where(HrEmployment.employer_id == employer_id))
            if e.id != skip_employment and hc.status_on(e, on) == "active"]
    evs = hc.events_of(db, [e.id for e in emps])
    out: dict[str, float] = {}
    for e in emps:
        a = hc.assignment_on(evs[e.id], on)
        if a.get("staff_slot_id"):
            out[a["staff_slot_id"]] = out.get(a["staff_slot_id"], 0) + float(a.get("rate") or 1)
    return out


def staffing_check(db: Session, employer_id: str, on: date, staff_slot_id: Optional[str], position_id: Optional[str],
                   department_id: Optional[str], rate: Optional[float], employment_id: str = "") -> list[str]:
    """Несоответствия назначения штатному расписанию (предупреждение, не запрет): нет штатной единицы, единица закрыта
    или не начала действовать, другая должность, ставок больше, чем есть."""
    out: list[str] = []
    if not staff_slot_id:
        slots = [s for s in db.scalars(select(HrStaffSlot).where(HrStaffSlot.employer_id == employer_id))
                 if s.valid_from <= on and (s.valid_to is None or s.valid_to >= on)]
        if not slots:
            return out   # штатное расписание в CRM не ведётся — сверять не с чем (так и показывается в реестре)
        match = [s for s in slots if s.position_id == position_id and (not department_id or s.department_id == department_id)]
        out.append("Нет штатной единицы: назначение без ссылки на штатное расписание"
                   + ("" if match else " — и такой должности в подразделении по расписанию нет"))
        return out
    s = db.get(HrStaffSlot, staff_slot_id)
    if s is None:
        return ["Штатная единица не найдена"]
    if s.valid_to is not None and s.valid_to < on:
        out.append(f"Штатная единица закрыта с {s.valid_to + timedelta(days=1):%d.%m.%Y}")
    if s.valid_from > on:
        out.append(f"Штатная единица действует только с {s.valid_from:%d.%m.%Y}")
    if position_id and s.position_id != position_id or department_id and s.department_id != department_id:
        out.append("Должность или подразделение не совпадают со штатной единицей")
    busy = _occupancy(db, employer_id, on, skip_employment=employment_id).get(s.id, 0) + float(rate or 1)
    if busy > float(s.fte) + 1e-9:
        out.append(f"Ставок больше, чем в штатной единице: {busy:g} из {float(s.fte):g}")
    return out


def staffing_report(db: Session, user, employer_id: str, on: date) -> dict:
    _read(user)
    _employer_ok(db, user, employer_id)
    slots = [s for s in db.scalars(select(HrStaffSlot).where(HrStaffSlot.employer_id == employer_id))
             if s.valid_from <= on and (s.valid_to is None or s.valid_to >= on)]
    emps = [e for e in db.scalars(select(HrEmployment).where(HrEmployment.employer_id == employer_id)) if hc.status_on(e, on) == "active"]
    evs = hc.events_of(db, [e.id for e in emps])
    deps = _names(db, {s.department_id for s in slots}, HrDepartment)
    poss = _names(db, {s.position_id for s in slots}, HrPosition)
    rows = []
    for e in emps:
        a = hc.assignment_on(evs[e.id], on)
        issues = staffing_check(db, employer_id, on, a.get("staff_slot_id"), a.get("position_id"), a.get("department_id"),
                                a.get("rate"), e.id) if slots else []
        if issues:
            emp = db.get(HrEmployee, e.employee_id)
            rows.append({"employee_id": e.employee_id, "employee": hc.full_name(emp), "employment_id": e.id, "issues": issues})
    busy = _occupancy(db, employer_id, on)
    over = [{"slot_id": s.id, "title": f"{poss.get(s.position_id, '')} · {deps.get(s.department_id, '')}", "fte": float(s.fte),
             "occupied": round(busy.get(s.id, 0), 2)} for s in slots if busy.get(s.id, 0) > float(s.fte) + 1e-9]
    return {"on": on, "has_schedule": bool(slots), "slots": len(slots), "rows": sorted(rows, key=lambda r: r["employee"]), "over": over}


# ================================================================== отметки ЗУП

def _zup_marks(db: Session, event_ids: list[str]) -> dict[str, Optional[HrEventZup]]:
    """Действующая отметка по событию: последняя не отменённая (отмена — новая отметка с cancels_id)."""
    rows = list(db.scalars(select(HrEventZup).where(HrEventZup.event_id.in_(event_ids)).order_by(HrEventZup.recorded_at, HrEventZup.id))) \
        if event_ids else []
    dead = {r.cancels_id for r in rows if r.cancels_id}
    out: dict[str, Optional[HrEventZup]] = {i: None for i in event_ids}
    for r in rows:
        if r.cancels_id is None and r.id not in dead:
            out[r.event_id] = r
    return out


def zup_state(ev: HrEmployeeEvent, mark: Optional[HrEventZup], cancelled: bool) -> tuple[str, str]:
    if mark is None:
        if (ev.comment or "") == ZUP_IMPORT_MARK:
            return "import", "загружено из ЗУП"
        return ("ok", "отменено, в ЗУП не проводилось") if cancelled else ("missing", "не проведено в ЗУП")
    if cancelled:
        return "diff", "отменено в CRM, но проведено в ЗУП — сторнируйте в ЗУП и отметьте"
    if mark.zup_effective_from and mark.zup_effective_from != ev.effective_from:
        return "diff", f"дата в ЗУП {mark.zup_effective_from:%d.%m.%Y} ≠ дата события {ev.effective_from:%d.%m.%Y}"
    return "ok", "проведено в ЗУП"


def _mark_out(db: Session, m: Optional[HrEventZup], names: dict) -> Optional[dict]:
    if m is None:
        return None
    return {"id": m.id, "doc_no": m.doc_no, "posted_on": m.posted_on, "zup_effective_from": m.zup_effective_from, "comment": m.comment,
            "confirm": "manual", "confirm_label": hcs.CONFIRM["manual"], "by": hcs._name(db, m.recorded_by, names), "at": m.recorded_at}


def events_register(db: Session, user, employer_id: str, month: Optional[date] = None, employee_id: str = "") -> list[dict]:
    """Кадровые события работодателя (за месяц или по сотруднику) с отметкой ЗУП, ЕФС-1, приказом и договором."""
    _read(user)
    _employer_ok(db, user, employer_id)
    q = select(HrEmployeeEvent).where(HrEmployeeEvent.employer_id == employer_id, HrEmployeeEvent.kind != "cancel")
    if month:
        m0 = hcs.month_of(month)
        q = q.where(HrEmployeeEvent.effective_from >= m0, HrEmployeeEvent.effective_from < hcs.next_month(m0))
    if employee_id:
        q = q.where(HrEmployeeEvent.employee_id == employee_id)
    evs = list(db.scalars(q.order_by(HrEmployeeEvent.effective_from, HrEmployeeEvent.recorded_at)))
    marks = _zup_marks(db, [e.id for e in evs])
    dead: set[str] = set()
    for mid in {e.employment_id for e in evs}:
        dead |= _dead(db, mid)
    efs = {i.event_id: i for i in db.scalars(select(HrEfsItem).where(HrEfsItem.event_id.in_([e.id for e in evs]),
                                                                    HrEfsItem.purpose == "report"))} if evs else {}
    cts = {c.event_id: c for c in db.scalars(select(HrContract).where(HrContract.event_id.in_([e.id for e in evs])))} if evs else {}
    names: dict = {}
    emps: dict = {}
    out = []
    for e in evs:
        st, label = zup_state(e, marks[e.id], e.id in dead)
        emp = emps.setdefault(e.employee_id, db.get(HrEmployee, e.employee_id))
        d = event_order(db, e.id)
        i, c = efs.get(e.id), cts.get(e.id)
        out.append({"id": e.id, "kind": e.kind, "kind_label": hc_kind(e.kind), "effective_from": e.effective_from,
                    "effective_to": e.effective_to, "employee_id": e.employee_id, "employee": hc.full_name(emp) if emp else "",
                    "employment_id": e.employment_id, "cancelled": e.id in dead, "recorded_at": e.recorded_at,
                    "zup_state": st, "zup_label": label, "zup": _mark_out(db, marks[e.id], names),
                    "order": {"id": d.id, "number": d.number, "status": d.status, "signed_on": d.signed_on} if d else None,
                    "efs": {"id": i.id, "status": i.status, "status_label": EFS_STATUS[i.status], "due_on": efs_due(db, i)[0]} if i else None,
                    "contract": {"id": c.id, "kind": c.kind, "case_id": c.case_id, "status": c.status, "number": c.number} if c else None})
    return out


def hc_kind(kind: str) -> str:
    return {"hire": "Приём", "transfer": "Перевод", "rate": "Изменение ставки", "terminate": "Увольнение"}.get(kind, kind)


def zup_mark(db: Session, user, event_id: str, doc_no: str, posted_on: Optional[date], zup_effective_from: Optional[date],
             comment: str, cancels_id: Optional[str], idem_key: Optional[str]) -> HrEventZup:
    if idem_key and (m := db.scalar(select(HrEventZup).where(HrEventZup.idem_key == idem_key))) is not None:
        return m
    _edit(user, "Отметки о проведении в ЗУП вносят сотрудники с правом «Дела и процессы: правка»")
    ev = _event(db, user, event_id)
    comment = (comment or "").strip()
    if cancels_id:
        cur = _zup_marks(db, [ev.id])[ev.id]
        if cur is None or cur.id != cancels_id:
            raise HTTPException(409, "Отменить можно только действующую отметку")
        if not comment:
            raise HTTPException(422, "Укажите причину отмены отметки")
        m = HrEventZup(event_id=ev.id, employer_id=ev.employer_id, cancels_id=cancels_id, comment=comment[:2000], idem_key=idem_key,
                       recorded_by=user.id)
    else:
        doc_no = (doc_no or "").strip()
        if not doc_no or not posted_on:
            raise HTTPException(422, "Укажите номер документа ЗУП и дату проведения")
        eff = zup_effective_from or ev.effective_from
        if eff != ev.effective_from and not comment:
            raise HTTPException(422, f"Дата в ЗУП {eff:%d.%m.%Y} не совпадает с датой события {ev.effective_from:%d.%m.%Y} — "
                                     "укажите причину: расхождение сохранится и будет видно, событие не переписывается")
        if _zup_marks(db, [ev.id])[ev.id] is not None:
            raise HTTPException(409, "Отметка уже есть — исправление: отменить действующую отметку с причиной и внести новую")
        hcs.guard_open(db, ev.employer_id, [hcs.month_of(ev.effective_from)])
        m = HrEventZup(event_id=ev.id, employer_id=ev.employer_id, doc_no=doc_no[:64], posted_on=posted_on, zup_effective_from=eff,
                       comment=comment[:2000], idem_key=idem_key, recorded_by=user.id)
    db.add(m)
    db.flush()
    db.add(AuditLog(user_id=user.id, deal_id=None, entity="hr_event", entity_id=ev.id, action="zup_unmark" if cancels_id else "zup_mark",
                    before=None, after={"zup_mark_id": m.id}, comment=""))
    return m


def period_zup_items(db: Session, user, employer_id: str, month: date) -> list[dict]:
    """Закрытие месяца: кадровые события месяца проведены в ЗУП (нет отметки — блокирует; расхождение с причиной — к сведению)."""
    m0 = hcs.month_of(month)
    evs = list(db.scalars(select(HrEmployeeEvent).where(HrEmployeeEvent.employer_id == employer_id, HrEmployeeEvent.kind != "cancel",
                                                        HrEmployeeEvent.effective_from >= m0,
                                                        HrEmployeeEvent.effective_from < hcs.next_month(m0))))
    marks = _zup_marks(db, [e.id for e in evs])
    dead: set[str] = set()
    for mid in {e.employment_id for e in evs}:
        dead |= _dead(db, mid)
    items = []
    for e in evs:
        st, label = zup_state(e, marks[e.id], e.id in dead)
        if st == "missing" or (st == "diff" and e.id in dead):
            emp = db.get(HrEmployee, e.employee_id)
            items.append({"text": f"{hc.full_name(emp)}: {hc_kind(e.kind).lower()} с {e.effective_from:%d.%m.%Y} — {label}",
                          "event_id": e.id, "employee_id": e.employee_id})
    return items


def period_zup_info(db: Session, user, employer_id: str, month: date) -> list[dict]:
    m0 = hcs.month_of(month)
    evs = list(db.scalars(select(HrEmployeeEvent).where(HrEmployeeEvent.employer_id == employer_id, HrEmployeeEvent.kind != "cancel",
                                                        HrEmployeeEvent.effective_from >= m0,
                                                        HrEmployeeEvent.effective_from < hcs.next_month(m0))))
    marks = _zup_marks(db, [e.id for e in evs])
    out = []
    for e in evs:
        st, label = zup_state(e, marks[e.id], False)
        if st == "diff":
            emp = db.get(HrEmployee, e.employee_id)
            out.append({"text": f"К сведению: {hc.full_name(emp)}, {hc_kind(e.kind).lower()} — {label}", "info": True, "event_id": e.id})
    return out


# ================================================================== ЕФС-1

def efs_due(db: Session, i: HrEfsItem) -> tuple[Optional[date], str]:
    """Срок подраздела 1.1 ЕФС-1 (ст. 11 27-ФЗ): приём и увольнение — N-й рабочий день после приказа, перевод — до числа
    следующего месяца. Значения — версионированные настройки; не настроено → None («срок не настроен»)."""
    ev = db.get(HrEmployeeEvent, i.event_id)
    base, src = _order_date(db, ev)
    if i.purpose == "cancel":
        base, src = (i.created_at.date() if i.created_at else today()), "cancel"
    if i.kind == "transfer" and i.purpose == "report":
        day = hcs.setting_int(db, i.employer_id, "efs_transfer_day", "day", base)
        if day is None:
            return None, src
        m = hcs.next_month(hcs.month_of(base))
        last = (hcs.next_month(m) - timedelta(days=1)).day
        return _workday_on_or_after(m.replace(day=min(day, last))), src
    key = "termination_efs_workdays" if i.kind == "terminate" else "efs_hire_workdays"
    n = hcs.setting_int(db, i.employer_id, key, "days", base)
    return (_workdays_after(base, n) if n is not None else None), src


def _efs_needed(ev: HrEmployeeEvent) -> Optional[str]:
    if ev.kind in ("hire", "terminate"):
        return ev.kind
    if ev.kind == "transfer" and not ev.effective_to and ({"position_id", "department_id"} & set(ev.data or {})):
        return "transfer"   # временный перевод и изменение ставки в подраздел 1.1 не подаются
    return None


def ensure_efs(db: Session, ev: HrEmployeeEvent) -> Optional[HrEfsItem]:
    kind = _efs_needed(ev)
    if kind is None:
        return None
    i = db.scalar(select(HrEfsItem).where(HrEfsItem.event_id == ev.id, HrEfsItem.purpose == "report"))
    if i is None:
        i = HrEfsItem(event_id=ev.id, purpose="report", employer_id=ev.employer_id, employee_id=ev.employee_id, kind=kind, history=[])
        db.add(i)
        db.flush()
    return i


def efs_out(db: Session, i: HrEfsItem, names: dict, emp: Optional[HrEmployee] = None) -> dict:
    ev = db.get(HrEmployeeEvent, i.event_id)
    emp = emp or db.get(HrEmployee, i.employee_id)
    due, src = efs_due(db, i)
    now = today()
    open_ = i.status in ("todo", "formed", "rejected")
    return {"id": i.id, "event_id": i.event_id, "purpose": i.purpose, "employer_id": i.employer_id, "employee_id": i.employee_id,
            "employee": hc.full_name(emp) if emp else "", "kind": i.kind, "kind_label": EFS_KINDS[i.kind],
            "event_on": ev.effective_from if ev else None, "due_on": due, "due_from": src, "due_set": due is not None,
            "overdue": bool(open_ and due and due < now), "status": i.status, "status_label": EFS_STATUS[i.status],
            "formed_on": i.formed_on, "sent_on": i.sent_on, "sent_by": hcs._name(db, i.sent_by, names), "channel": i.channel,
            "receipt_no": i.receipt_no, "receipt_on": i.receipt_on, "error": i.error, "late_reason": i.late_reason,
            "confirm_label": hcs.CONFIRM["manual"] if i.sent_on else "", "history": i.history or [], "version": i.version}


def efs_register(db: Session, user, employer_id: str, status: str = "", month: Optional[date] = None) -> list[dict]:
    _read(user)
    _employer_ok(db, user, employer_id)
    q = select(HrEfsItem).where(HrEfsItem.employer_id == employer_id)
    rows = list(db.scalars(q.order_by(HrEfsItem.created_at)))
    names: dict = {}
    out = [efs_out(db, i, names) for i in rows]
    if status == "open":
        out = [r for r in out if r["status"] in ("todo", "formed", "rejected")]
    elif status:
        out = [r for r in out if r["status"] == status]
    if month:
        m0 = hcs.month_of(month)
        out = [r for r in out if r["event_on"] and hcs.month_of(r["event_on"]) == m0]
    return out


def efs_act(db: Session, user, item_id: str, action: str, version: Optional[int], on: Optional[date], receipt_no: str = "",
            channel: str = "", error: str = "", comment: str = "") -> HrEfsItem:
    _edit(user, "ЕФС-1 ведут сотрудники с правом «Дела и процессы: правка»")
    i = db.get(HrEfsItem, item_id)
    if i is None or not hc.in_scope(hcs.scope(db, user), i.employer_id):
        raise HTTPException(404, "Пункт ЕФС-1 не найден")
    hcs.check_version(i, version)
    if not on:
        raise HTTPException(422, "Укажите дату")
    receipt_no, comment = (receipt_no or "").strip(), (comment or "").strip()
    if action == "formed":
        if i.status not in ("todo", "rejected"):
            raise HTTPException(409, "Сведения уже сформированы")
        i.status, i.formed_on = "formed", on
    elif action == "sent":
        if i.status not in ("todo", "formed", "rejected"):
            raise HTTPException(409, "Сведения уже отправлены")
        if not receipt_no:
            raise HTTPException(422, "«Отправлено» — только с номером квитанции или протокола о приёме; без него — «сформировано»")
        if channel and channel not in EFS_CHANNELS:
            raise HTTPException(422, "Неизвестный способ отправки")
        due, _ = efs_due(db, i)
        if due and on > due and not comment:
            raise HTTPException(422, f"Отправлено позже срока {due:%d.%m.%Y} — укажите причину")
        i.status, i.sent_on, i.sent_by, i.channel, i.receipt_no = "sent", on, user.id, channel or "tks", receipt_no[:64]
        i.formed_on = i.formed_on or on
        i.late_reason = comment if due and on > due else i.late_reason
    elif action == "accepted":
        if i.status != "sent":
            raise HTTPException(409, "Принять можно только отправленные сведения")
        i.status, i.receipt_on = "accepted", on
        if receipt_no:
            i.receipt_no = receipt_no[:64]
    elif action == "rejected":
        if i.status not in ("sent", "accepted"):
            raise HTTPException(409, "Отказ СФР — только по отправленным сведениям")
        if not (error or "").strip():
            raise HTTPException(422, "Укажите причину отказа из протокола СФР")
        i.status, i.error = "rejected", error.strip()[:2000]
    else:
        raise HTTPException(422, "Неизвестное действие")
    _hist(i, user, action, on=on, receipt_no=receipt_no, channel=channel, error=error, comment=comment)
    i.version += 1
    db.add(AuditLog(user_id=user.id, deal_id=None, entity="hr_efs_item", entity_id=i.id, action=action, before=None, after=None, comment=""))
    return i


def period_efs_items(db: Session, user, employer_id: str, month: date) -> list[dict]:
    """Закрытие месяца: срок ЕФС-1 истёк в этом месяце или раньше, а отправка не отмечена — блокирует."""
    end = hcs.next_month(hcs.month_of(month))
    edge = min(today(), end - timedelta(days=1))
    items = []
    names: dict = {}
    for i in db.scalars(select(HrEfsItem).where(HrEfsItem.employer_id == employer_id, HrEfsItem.status.in_(("todo", "formed", "rejected")))):
        due, _ = efs_due(db, i)
        if due and due < edge:
            o = efs_out(db, i, names)
            items.append({"text": f"{o['employee']}: ЕФС-1 ({o['kind_label']}{', отмена' if i.purpose == 'cancel' else ''}) — срок "
                                  f"{due:%d.%m.%Y}, {o['status_label']}", "efs_id": i.id})
    return items


# ================================================================== договоры и допсоглашения

def contract_of(db: Session, c: HrCase) -> HrContract:
    k = db.scalar(select(HrContract).where(HrContract.case_id == c.id))
    if k is None:
        raise HTTPException(404, "Договор не найден")
    return k


def active_contract(db: Session, employment_id: str) -> Optional[HrContract]:
    return db.scalar(select(HrContract).where(HrContract.employment_id == employment_id, HrContract.kind == "contract",
                                              HrContract.status != "cancelled").order_by(HrContract.created_at.desc()))


def _lawyers(db: Session) -> list[User]:
    return [u for u in db.scalars(select(User).where(User.is_active.is_(True))) if Role.LAWYER.value in (u.roles or [])]


def open_contract_case(db: Session, user, ev: HrEmployeeEvent, idem_key: Optional[str] = None) -> Optional[HrCase]:
    """Приём → дело «Трудовой договор»; перевод или изменение ставки → «Дополнительное соглашение». Повтор — существующее."""
    kind = "contract" if ev.kind == "hire" else "amendment" if ev.kind in ("transfer", "rate") else None
    if kind is None:
        return None
    k = db.scalar(select(HrContract).where(HrContract.event_id == ev.id, HrContract.status != "cancelled"))
    if k is not None and k.case_id:
        return db.get(HrCase, k.case_id)
    m = db.get(HrEmployment, ev.employment_id)
    emp = db.get(HrEmployee, ev.employee_id)
    c = hcs._create_case(db, user, kind, ev.employer_id, idem_key, employee_id=ev.employee_id, employment_id=ev.employment_id,
                         period=hcs.month_of(ev.effective_from))
    a = hc.assignment_on(hc.events_of(db, [m.id])[m.id], ev.effective_from)
    parent = active_contract(db, m.id) if kind == "amendment" else None
    ver = 1
    if parent is not None:
        ver = 1 + max([parent.version_no] + [x.version_no for x in db.scalars(select(HrContract).where(HrContract.parent_id == parent.id))])
    from .hr_trips import find_approver
    approver, why = find_approver(db, m, emp, ev.effective_from)
    db.add(HrContract(case_id=c.id, kind="contract" if kind == "contract" else "amendment", parent_id=parent.id if parent else None,
                      version_no=ver, employer_id=ev.employer_id, employee_id=ev.employee_id, employment_id=m.id, event_id=ev.id,
                      effective_from=ev.effective_from, position_id=a.get("position_id"), department_id=a.get("department_id"),
                      approver_id=approver, created_by=user.id))
    db.flush()
    hcs.entry(db, c, user, "comment", confirm="crm", comment=f"Открыто по событию «{hc_kind(ev.kind)}» с {ev.effective_from:%d.%m.%Y}; "
                                                             f"согласующий — {why}")
    hcs.refresh_due(db, c)
    return c


def step_due(db: Session, c: HrCase, code: str) -> Optional[date]:
    """Договор — не позднее 3 рабочих дней со дня допуска к работе (ст. 67 ТК); допсоглашение — до даты изменения (ст. 72 ТК)."""
    k = db.scalar(select(HrContract).where(HrContract.case_id == c.id))
    if k is None or not k.effective_from or code == "archive":
        return None
    return _workdays_after(k.effective_from, 3) if k.kind == "contract" else k.effective_from


def _pay(data: dict) -> Optional[dict]:
    p = data.pop("pay", None)
    if not p:
        return None
    if not isinstance(p, dict):
        raise HTTPException(422, "Условия оплаты — оклад или тариф, надбавки, премии")
    return {k: str(p.get(k) or "").strip()[:500] for k in PAY_SECRET if str(p.get(k) or "").strip()}


def on_step(db: Session, user, c: HrCase, code: str, need_: str, ext_no: str, ext_date: Optional[date], comment: str, data: dict,
            has_files: bool, idem_key: Optional[str]):
    k = contract_of(db, c)
    more: list[str] = []
    confirm = "crm"
    if need_ == "ct_terms":
        pay = _pay(data)
        if k.kind == "amendment":
            if k.parent_id is None:
                raise HTTPException(409, "Нет трудового договора, к которому заключается соглашение — сначала внесите действующий договор")
            ch = str(data.pop("changes", "") or "").strip()
            if not ch:
                raise HTTPException(422, "Опишите, что меняется в договоре (без сумм — суммы в условиях оплаты)")
            k.changes = ch[:4000]
            more.append("changes")
        sched = str(data.pop("schedule", "") or "").strip()
        if k.kind == "contract" and not sched:
            raise HTTPException(422, "Укажите режим работы (график)")
        if sched:
            k.schedule = sched[:255]
            more.append("schedule")
        if "probation_months" in data:
            pm = data.pop("probation_months")
            if pm not in (None, ""):
                try:
                    pm = int(pm)
                except (TypeError, ValueError):
                    raise HTTPException(422, "Испытательный срок — число месяцев")
                if not 0 <= pm <= 6:
                    raise HTTPException(422, "Испытательный срок — не более 6 месяцев (ст. 70 ТК)")
                pos = db.get(HrPosition, k.position_id) if k.position_id else None
                if pm > 3 and (pos is None or pos.category != "manager"):
                    raise HTTPException(422, "Испытание больше 3 месяцев — только для руководителей и главных бухгалтеров (ст. 70 ТК); "
                                             "у должности категория не «руководитель»")
                k.probation_months = pm
                more.append("probation")
        term = data.pop("term", None) or k.term
        if term not in TERMS:
            raise HTTPException(422, "Срок договора — бессрочный или срочный")
        k.term = term
        if term == "fixed":
            until = data.pop("term_until", None)
            if not until:
                raise HTTPException(422, "Срочный договор — укажите дату окончания и основание в комментарии (ст. 59 ТК)")
            k.term_until = date.fromisoformat(str(until))
            if not comment.strip():
                raise HTTPException(422, "Укажите основание срочного договора (ст. 59 ТК)")
        if pay:
            hcs.need(user, "hr_payroll", EDIT, "Условия оплаты вносит сотрудник с правом «Оплата труда: правка»")
            k.pay_enc, k.kid = _seal(pay, f"contract|{k.id}")
            more.append("pay")
        k.version += 1
        # задание юристу — обычная задача CRM; в названии и описании нет условий оплаты
        law = _lawyers(db)
        if law and not k.lawyer_task_id:
            from . import work_tasks as wt
            emp = db.get(HrEmployee, k.employee_id)
            what = "трудового договора" if k.kind == "contract" else "дополнительного соглашения"
            t = wt.create(db, user, {"title": f"Дело {c.number}: проверить проект {what} — {emp.last_name}",
                                     "details": f"Проект {what} по делу {c.number}. Заключение или файл проекта — в деле: "
                                                f"/hr?tab=cases&case={c.id}", "assignee_ids": [law[0].id],
                                     "due_on": step_due(db, c, "legal"), "project": "Персонал"})
            t.hr_case_id = c.id
            db.add(HrCaseLink(case_id=c.id, kind="work_task", target_id=t.id, created_by=user.id))
            k.lawyer_task_id = t.id
            data = {**data, "work_task_id": t.id}
        elif not law:
            data = {**data, "no_lawyer": True}
    elif need_ == "ct_legal":
        if not has_files and not (ext_no and ext_date):
            raise HTTPException(422, "Приложите проект, проверенный юристом, или номер и дату заключения")
        confirm = "manual"
    elif need_ == "ct_approve":
        if not (user.id == k.approver_id or user.has(Role.GD)):
            raise HTTPException(403, "Согласует руководитель подразделения сотрудника или ЗГД")
        res = data.get("result")
        if res not in ("ok", "issues"):
            raise HTTPException(422, "Укажите результат: согласовано или есть замечания")
        if res == "issues":
            if not comment.strip():
                raise HTTPException(422, "Опишите замечания")
            hcs.entry(db, c, user, "comment", step=code, comment=comment, data={"review": "issues"}, idem_key=idem_key)
            hcs.bump(c)
            return confirm, ext_no, ext_date, data, more, True
    elif need_ == "ct_sign":
        if not ext_no or not ext_date:
            raise HTTPException(422, "Укажите номер и дату документа")
        try:
            er = date.fromisoformat(str(data.pop("employer_signed_on")))
            ee = date.fromisoformat(str(data.pop("employee_signed_on")))
        except Exception:
            raise HTTPException(422, "Укажите даты подписания работодателем и сотрудником")
        if er < ext_date or ee < ext_date:
            raise HTTPException(422, "Подписание не может быть раньше даты документа")
        due = step_due(db, c, "sign")
        if due and max(er, ee) > due and not comment.strip():
            raise HTTPException(422, f"Подписано позже срока {due:%d.%m.%Y} — укажите причину")
        k.number, k.doc_date, k.employer_signed_on, k.employee_signed_on = ext_no[:64], ext_date, er, ee
        k.status = "signed"
        k.version += 1
        data = {**data, "employer_signed_on": str(er), "employee_signed_on": str(ee)}
        confirm = "manual"
    elif need_ == "ct_archive":
        if not has_files:
            raise HTTPException(422, "Приложите скан подписанного документа")
        confirm = "manual"
    return confirm, ext_no, ext_date, data, more, False


def contract_out(db: Session, user, k: HrContract, names: dict) -> dict:
    deps = _names(db, {k.department_id} - {None}, HrDepartment)
    poss = _names(db, {k.position_id} - {None}, HrPosition)
    parent = db.get(HrContract, k.parent_id) if k.parent_id else None
    emp = db.get(HrEmployee, k.employee_id)
    return {"id": k.id, "case_id": k.case_id, "kind": k.kind, "kind_label": "Трудовой договор" if k.kind == "contract" else
            f"Дополнительное соглашение № {k.version_no - 1}", "version_no": k.version_no, "parent_id": k.parent_id,
            "parent_number": parent.number if parent else "", "employer_id": k.employer_id, "employee_id": k.employee_id,
            "employee": hc.full_name(emp) if emp else "", "employment_id": k.employment_id, "event_id": k.event_id, "number": k.number,
            "doc_date": k.doc_date, "effective_from": k.effective_from, "position": poss.get(k.position_id, ""),
            "department": deps.get(k.department_id, ""), "schedule": k.schedule, "probation_months": k.probation_months, "term": k.term,
            "term_label": TERMS.get(k.term, ""), "term_until": k.term_until, "changes": k.changes,
            "employer_signed_on": k.employer_signed_on, "employee_signed_on": k.employee_signed_on, "status": k.status,
            "status_label": CONTRACT_STATUS[k.status], "source": k.source,
            "confirm_label": hcs.CONFIRM["manual"] if k.source == "existing" else hcs.CONFIRM["crm"],
            "has_pay": bool(k.pay_enc), "pay_visible": user.can("hr_payroll", READ), "lawyer_task_id": k.lawyer_task_id,
            "approver": hcs._name(db, k.approver_id, names), "approver_id": k.approver_id, "version": k.version}


def contract_pay(db: Session, user, k: HrContract) -> Optional[dict]:
    hcs.need(user, "hr_payroll", READ, NO_PAY)
    v = _open(k.pay_enc, k.kid, f"contract|{k.id}")
    db.add(AuditLog(user_id=user.id, deal_id=None, entity="hr_contract", entity_id=k.id, action="pay_view", before=None, after=None, comment=""))
    return v


def extra_out(db: Session, user, c: HrCase, full: bool, names: dict) -> dict:
    k = db.scalar(select(HrContract).where(HrContract.case_id == c.id))
    return {"contract": contract_out(db, user, k, names)} if k else {}


def on_cancel(db: Session, user, c: HrCase) -> None:
    if c.kind in CONTRACT_KINDS:
        k = db.scalar(select(HrContract).where(HrContract.case_id == c.id))
        if k is not None:
            if k.status == "signed":
                raise HTTPException(409, "Документ уже подписан — дело не отменяется; изменение — новым дополнительным соглашением")
            k.status = "cancelled"
            k.version += 1


def contracts_register(db: Session, user, employer_id: str, employee_id: str = "", status: str = "") -> list[dict]:
    _read(user)
    _employer_ok(db, user, employer_id)
    q = select(HrContract).where(HrContract.employer_id == employer_id)
    if employee_id:
        q = q.where(HrContract.employee_id == employee_id)
    if status:
        q = q.where(HrContract.status == status)
    names: dict = {}
    out = []
    for k in db.scalars(q.order_by(HrContract.created_at)):
        o = contract_out(db, user, k, names)
        if k.case_id:
            c = db.get(HrCase, k.case_id)
            o.update({"case_number": c.number, "case_status": c.status, "case_step": (hcs.step_def(c, c.step) or {}).get("title", ""),
                      "due_on": c.due_on, "overdue": bool(c.status == "open" and c.due_on and c.due_on < today())})
        out.append(o)
    return out


def missing_contracts(db: Session, user, employer_id: str) -> list[dict]:
    """Работающие без договора в CRM — внести действующий договор (заключён до CRM) или открыть дело."""
    on = today()
    have = set(db.scalars(select(HrContract.employment_id).where(HrContract.employer_id == employer_id, HrContract.kind == "contract",
                                                                  HrContract.status != "cancelled")))
    out = []
    for m in db.scalars(select(HrEmployment).where(HrEmployment.employer_id == employer_id)):
        if m.id not in have and hc.status_on(m, on) == "active":
            e = db.get(HrEmployee, m.employee_id)
            out.append({"employment_id": m.id, "employee_id": m.employee_id, "employee": hc.full_name(e), "start_date": m.start_date})
    return sorted(out, key=lambda r: r["employee"])


def add_existing_contract(db: Session, user, employment_id: str, number: str, doc_date: date, schedule: str,
                          employer_signed_on: Optional[date], employee_signed_on: Optional[date], pay: Optional[dict],
                          idem_key: Optional[str]) -> HrContract:
    """Договор, заключённый до CRM: вносится «как есть» (подтверждено вручную), без дела; скан — в карточке сотрудника."""
    if idem_key and (k := db.scalar(select(HrContract).where(HrContract.idem_key == idem_key))) is not None:
        return k
    _edit(user)
    m, _ = hcs.employment_in_scope(db, user, employment_id)
    cur = active_contract(db, m.id)
    if cur is not None and (cur.status == "signed" or not cur.case_id):
        raise HTTPException(409, "Договор по этим трудовым отношениям уже есть")
    if cur is not None:   # проект из дела, открытого при приёме, — договор уже заключён вне CRM: дело отменяется с причиной
        c = db.get(HrCase, cur.case_id)
        cur.status = "cancelled"
        cur.version += 1
        if c is not None and c.status == "open":
            from datetime import datetime, timezone
            c.status, c.step, c.due_on, c.closed_at = "cancelled", "", None, datetime.now(timezone.utc)
            hcs.entry(db, c, user, "cancel", confirm="crm", comment=f"Внесён действующий договор № {(number or '').strip()[:64]}")
            hcs.bump(c)
    if not (number or "").strip() or not doc_date:
        raise HTTPException(422, "Укажите номер и дату договора")
    a = hc.assignment_on(hc.events_of(db, [m.id])[m.id], today())
    k = HrContract(kind="contract", version_no=1, employer_id=m.employer_id, employee_id=m.employee_id, employment_id=m.id,
                   event_id=next((e.id for e in hc.events_of(db, [m.id])[m.id] if e.kind == "hire"), None), number=number.strip()[:64],
                   doc_date=doc_date, effective_from=m.start_date, position_id=a.get("position_id"), department_id=a.get("department_id"),
                   schedule=(schedule or "").strip()[:255], employer_signed_on=employer_signed_on, employee_signed_on=employee_signed_on,
                   status="signed", source="existing", idem_key=idem_key, created_by=user.id)
    db.add(k)
    db.flush()
    p = {kk: str(v).strip()[:500] for kk, v in (pay or {}).items() if kk in PAY_SECRET and str(v or "").strip()}
    if p:
        hcs.need(user, "hr_payroll", EDIT, "Условия оплаты вносит сотрудник с правом «Оплата труда: правка»")
        k.pay_enc, k.kid = _seal(p, f"contract|{k.id}")
    # открытые допсоглашения без договора — привязываются к нему
    for x in db.scalars(select(HrContract).where(HrContract.employment_id == m.id, HrContract.kind == "amendment",
                                                 HrContract.parent_id.is_(None), HrContract.status == "draft")):
        x.parent_id = k.id
        x.version_no = 1 + max([1] + [y.version_no for y in db.scalars(select(HrContract).where(HrContract.parent_id == k.id))])
    db.add(AuditLog(user_id=user.id, deal_id=None, entity="hr_contract", entity_id=k.id, action="existing", before=None,
                    after={"fields": ["number", "doc_date"] + (["pay"] if p else [])}, comment=""))
    return k


# ================================================================== трудовые книжки

def _book_state(db: Session, b: HrWorkBook) -> tuple[str, Optional[HrWorkBookMove]]:
    last = db.scalar(select(HrWorkBookMove).where(HrWorkBookMove.book_id == b.id, HrWorkBookMove.kind != "form")
                     .order_by(HrWorkBookMove.on.desc(), HrWorkBookMove.recorded_at.desc()).limit(1))
    if b.form == "electronic" and (last is None or last.kind == "issued"):
        return "electronic", last
    if last is None:
        return "not_received", None
    return {"received": "on_hand", "returned": "on_hand", "stored": "on_hand", "issued": "issued", "lost": "lost"}[last.kind], last


BOOK_STATES = {"on_hand": "у работодателя", "issued": "выдана сотруднику", "lost": "утрачена", "not_received": "не принята",
               "electronic": "ведётся в электронном виде"}


def book_out(db: Session, b: HrWorkBook, names: dict, full: bool = False) -> dict:
    st, last = _book_state(db, b)
    out = {"id": b.id, "employee_id": b.employee_id, "employer_id": b.employer_id, "form": b.form, "form_label": BOOK_FORMS[b.form],
           "basis": b.basis, "basis_label": BOOK_BASES.get(b.basis, ""), "basis_ref": b.basis_ref, "chosen_on": b.chosen_on,
           "storage": b.storage, "responsible_id": b.responsible_id, "responsible": hcs._name(db, b.responsible_id, names),
           "state": st, "state_label": BOOK_STATES[st], "last_move_on": last.on if last else None, "version": b.version}
    if full:
        out["moves"] = [{"id": x.id, "kind": x.kind, "kind_label": MOVE_KINDS[x.kind], "on": x.on, "ref": x.ref, "storage": x.storage,
                         "comment": x.comment, "by": hcs._name(db, x.recorded_by, names), "at": x.recorded_at}
                        for x in db.scalars(select(HrWorkBookMove).where(HrWorkBookMove.book_id == b.id)
                                            .order_by(HrWorkBookMove.on, HrWorkBookMove.recorded_at))]
        rows = list(db.scalars(select(HrWorkBookEntry).where(HrWorkBookEntry.book_id == b.id)
                               .order_by(HrWorkBookEntry.entry_on, HrWorkBookEntry.recorded_at)))
        dead = {r.cancels_id for r in rows if r.cancels_id}
        out["entries"] = [{"id": r.id, "event_id": r.event_id, "office_doc_id": r.office_doc_id,
                           "order_number": (db.get(OfficeDoc, r.office_doc_id).number if r.office_doc_id else ""), "entry_no": r.entry_no,
                           "entry_on": r.entry_on, "text": r.text, "cancels_id": r.cancels_id, "cancelled": r.id in dead,
                           "by": hcs._name(db, r.recorded_by, names), "at": r.recorded_at} for r in rows]
    return out


def _book(db: Session, user, book_id: str) -> HrWorkBook:
    b = db.get(HrWorkBook, book_id)
    if b is None or not hc.in_scope(hcs.scope(db, user), b.employer_id):
        raise HTTPException(404, "Трудовая книжка не найдена")
    return b


def set_book(db: Session, user, employee_id: str, employer_id: str, form: str, basis: str, basis_ref: str, chosen_on: Optional[date],
             storage: str, responsible_id: Optional[str]) -> HrWorkBook:
    """Форма книжки — по заявлению сотрудника (ст. 66.1 ТК). Создаётся только вручную; бумажная → электронная — один раз,
    обратно нельзя (книжка выдаётся сотруднику, ч. 5 ст. 66.1 ТК)."""
    _edit(user)
    _employer_ok(db, user, employer_id)
    if form not in BOOK_FORMS:
        raise HTTPException(422, "Форма — бумажная или электронная")
    if basis not in BOOK_BASES:
        raise HTTPException(422, "Укажите основание: заявление, первое трудоустройство или иное")
    if basis == "first_job" and form == "paper":
        raise HTTPException(422, "Впервые поступающим на работу после 2020 года бумажная книжка не оформляется")
    if not db.scalar(select(HrEmployment.id).where(HrEmployment.employee_id == employee_id, HrEmployment.employer_id == employer_id)):
        raise HTTPException(404, "Сотрудник у этого работодателя не найден")
    if responsible_id and db.get(User, responsible_id) is None:
        raise HTTPException(422, "Ответственный — пользователь CRM")
    b = db.scalar(select(HrWorkBook).where(HrWorkBook.employee_id == employee_id, HrWorkBook.employer_id == employer_id))
    if b is not None:
        raise HTTPException(409, "Форма книжки уже указана — изменение: переход на электронную форму")
    b = HrWorkBook(employee_id=employee_id, employer_id=employer_id, form=form, basis=basis, basis_ref=(basis_ref or "").strip()[:128],
                   chosen_on=chosen_on, storage=(storage or "").strip()[:255], responsible_id=responsible_id or None, created_by=user.id)
    db.add(b)
    db.flush()
    db.add(AuditLog(user_id=user.id, deal_id=None, entity="hr_work_book", entity_id=b.id, action="create", before=None,
                    after={"form": form}, comment=""))
    return b


def patch_book(db: Session, user, book_id: str, version: Optional[int], data: dict) -> HrWorkBook:
    _edit(user)
    b = _book(db, user, book_id)
    hcs.check_version(b, version)
    if data.get("form") == "electronic" and b.form == "paper":
        if not (data.get("basis_ref") or "").strip() or not data.get("chosen_on"):
            raise HTTPException(422, "Переход на электронную форму — по заявлению: номер и дата заявления")
        b.form, b.basis, b.basis_ref, b.chosen_on = "electronic", "application", data["basis_ref"].strip()[:128], data["chosen_on"]
        db.add(HrWorkBookMove(book_id=b.id, kind="form", on=data["chosen_on"], ref=b.basis_ref, comment="переход на электронную форму",
                              recorded_by=user.id))
    elif data.get("form") and data["form"] != b.form:
        raise HTTPException(409, "С электронной формы на бумажную не переходят")
    for f in ("storage",):
        if data.get(f) is not None:
            setattr(b, f, data[f].strip()[:255])
    if "responsible_id" in data:
        if data["responsible_id"] and db.get(User, data["responsible_id"]) is None:
            raise HTTPException(422, "Ответственный — пользователь CRM")
        b.responsible_id = data["responsible_id"] or None
    b.version += 1
    return b


def add_move(db: Session, user, book_id: str, kind: str, on: date, ref: str, storage: str, comment: str, idem_key: Optional[str]) -> HrWorkBookMove:
    if idem_key and (x := db.scalar(select(HrWorkBookMove).where(HrWorkBookMove.idem_key == idem_key))) is not None:
        return x
    _edit(user)
    b = _book(db, user, book_id)
    if kind not in MOVE_KINDS or kind == "form":
        raise HTTPException(422, "Движение — принята, выдана, возвращена, передана на хранение или утрачена")
    if not on:
        raise HTTPException(422, "Укажите дату")
    st, _ = _book_state(db, b)
    if b.form == "electronic" and kind != "issued":
        raise HTTPException(409, "Электронная форма: бумажная книжка у работодателя не хранится — можно отметить только выдачу")
    if kind in ("issued", "lost", "stored") and st not in ("on_hand",) and not (b.form == "electronic" and kind == "issued"):
        raise HTTPException(409, "Книжки нет у работодателя — сначала отметьте, что она принята или возвращена")
    if kind in ("received", "returned") and st == "on_hand":
        raise HTTPException(409, "Книжка уже у работодателя")
    if kind == "lost" and not (comment or "").strip():
        raise HTTPException(422, "Укажите обстоятельства утраты (дубликат оформляется по ст. 66 ТК)")
    x = HrWorkBookMove(book_id=b.id, kind=kind, on=on, ref=(ref or "").strip()[:128], storage=(storage or "").strip()[:255],
                       comment=(comment or "").strip()[:2000], idem_key=idem_key, recorded_by=user.id)
    db.add(x)
    if storage and kind in ("received", "returned", "stored"):
        b.storage = storage.strip()[:255]
        b.version += 1
    db.flush()
    return x


def add_entry(db: Session, user, book_id: str, event_id: Optional[str], entry_no: str, entry_on: date, text: str,
              cancels_id: Optional[str], idem_key: Optional[str]) -> HrWorkBookEntry:
    if idem_key and (x := db.scalar(select(HrWorkBookEntry).where(HrWorkBookEntry.idem_key == idem_key))) is not None:
        return x
    _edit(user)
    b = _book(db, user, book_id)
    if b.form != "paper":
        raise HTTPException(409, "Записи вносятся только в бумажную книжку; при электронной — сведения ЕФС-1")
    if not entry_on or not (text or "").strip():
        raise HTTPException(422, "Укажите дату и текст записи")
    doc_id = None
    if event_id:
        ev = _event(db, user, event_id)
        if ev.employee_id != b.employee_id or ev.employer_id != b.employer_id:
            raise HTTPException(422, "Событие — другого сотрудника или работодателя")
        d = event_order(db, ev.id)
        doc_id = d.id if d else None
    if cancels_id:
        t = db.get(HrWorkBookEntry, cancels_id)
        if t is None or t.book_id != b.id:
            raise HTTPException(404, "Отменяемая запись не найдена")
    x = HrWorkBookEntry(book_id=b.id, event_id=event_id or None, office_doc_id=doc_id, entry_no=(entry_no or "").strip()[:16],
                        entry_on=entry_on, text=text.strip()[:2000], cancels_id=cancels_id or None, idem_key=idem_key, recorded_by=user.id)
    db.add(x)
    db.flush()
    return x


def books_register(db: Session, user, employer_id: str) -> list[dict]:
    """Все сотрудники работодателя (работающие и уволенные за последний год) — форма книжки, где она, что не так."""
    _read(user)
    _employer_ok(db, user, employer_id)
    on = today()
    names: dict = {}
    books = {b.employee_id: b for b in db.scalars(select(HrWorkBook).where(HrWorkBook.employer_id == employer_id))}
    out: dict[str, dict] = {}
    for m in db.scalars(select(HrEmployment).where(HrEmployment.employer_id == employer_id).order_by(HrEmployment.start_date)):
        if m.end_date and m.end_date < on - timedelta(days=366):
            continue
        e = db.get(HrEmployee, m.employee_id)
        b = books.get(m.employee_id)
        issues: list[str] = []
        row = out.setdefault(m.employee_id, {"employee_id": m.employee_id, "employee": hc.full_name(e), "employment_id": m.id,
                                             "terminated_on": None, "book": book_out(db, b, names) if b else None, "issues": issues})
        row["employment_id"] = m.id
        row["terminated_on"] = m.end_date
        if b is None:
            row["issues"] = ["Форма трудовой книжки не указана"]
            continue
        st, last = _book_state(db, b)
        iss = []
        if m.end_date and m.end_date <= on and b.form == "paper" and st != "issued":
            iss.append(f"Уволен {m.end_date:%d.%m.%Y} — книжка не выдана (ст. 84.1 ТК)")
        if b.form == "paper" and st == "not_received" and not m.end_date:
            iss.append("Бумажная книжка не принята — отметьте приём или уточните форму")
        if b.form == "paper":
            have = set(db.scalars(select(HrWorkBookEntry.event_id).where(HrWorkBookEntry.book_id == b.id, HrWorkBookEntry.event_id.is_not(None))))
            dead = _dead(db, m.id)
            for ev in hc.events_of(db, [m.id])[m.id]:
                if ev.kind in ("hire", "transfer", "terminate") and ev.id not in dead and ev.id not in have and not ev.effective_to \
                        and ev.effective_from <= on and (ev.kind != "transfer" or {"position_id", "department_id"} & set(ev.data or {})):
                    iss.append(f"Нет записи о событии «{hc_kind(ev.kind).lower()}» с {ev.effective_from:%d.%m.%Y}")
        row["issues"] = iss
    return sorted(out.values(), key=lambda r: r["employee"])


def book_detail(db: Session, user, book_id: str) -> dict:
    _read(user)
    return book_out(db, _book(db, user, book_id), {}, full=True)


# ================================================================== приказы по организации

def org_order_draft(db: Session, user, employer_id: str, topic: str, subject: str, effective_on: Optional[date],
                    idem_key: Optional[str]) -> HrOrgOrder:
    """Черновик приказа ГД по организации в Канцелярии (категория «основная деятельность»); регистрирует и подписывает Канцелярия."""
    if idem_key and (o := db.scalar(select(HrOrgOrder).where(HrOrgOrder.idem_key == idem_key))) is not None:
        return o
    _edit(user, "Приказы по организации готовят сотрудники с правом «Дела и процессы: правка»")
    _employer_ok(db, user, employer_id)
    if topic not in ORDER_TOPICS:
        raise HTTPException(422, "Укажите, какой документ утверждается")
    from . import office as office_svc
    from .deal_service import audit, notify
    title = (subject or "").strip() or f"Об утверждении: {ORDER_TOPICS[topic]}"
    doc = OfficeDoc(entity_id=employer_id, kind="order", category="od", subject=title[:512], summary="Сформирован в «Персонале» (кадровый учёт)",
                    body=f"Утвердить и ввести в действие{(' с ' + effective_on.strftime('%d.%m.%Y')) if effective_on else ''}: "
                         f"{ORDER_TOPICS[topic]}.\nОзнакомить работников под подпись (ст. 22, 68 ТК).",
                    effective_on=effective_on, status="draft", created_by=user.id, files=[], history=[], comments=[],
                    pay_restricted=topic in ("pay_policy", "bonus"), viewer_ids=[], planned_acks=[])
    db.add(doc)
    db.flush()
    office_svc.hist(doc, user.id, "created", "из «Персонала», кадровый учёт")
    o = HrOrgOrder(employer_id=employer_id, topic=topic, office_doc_id=doc.id, idem_key=idem_key, created_by=user.id)
    db.add(o)
    db.flush()
    audit(db, user.id, None, "hr_org_order", o.id, "draft", after={"office_doc_id": doc.id, "topic": topic})
    from ..api.hr_orders import _office_hr_editors
    for uid in _office_hr_editors(db, exclude=user.id):
        notify(db, None, uid, "office_hr_order", None, f"Приказ по организации на регистрацию: {title}", f"/office?doc={doc.id}")
    return o


def org_orders(db: Session, user, employer_id: str) -> list[dict]:
    _read(user)
    _employer_ok(db, user, employer_id)
    from . import office as office_svc
    out = []
    for o in db.scalars(select(HrOrgOrder).where(HrOrgOrder.employer_id == employer_id).order_by(HrOrgOrder.created_at.desc())):
        d = db.get(OfficeDoc, o.office_doc_id)
        out.append({"id": o.id, "topic": o.topic, "topic_label": ORDER_TOPICS[o.topic], "office_doc_id": o.office_doc_id,
                    "subject": d.subject if d else "", "number": d.number if d else "", "status": d.status if d else "",
                    "status_title": office_svc.STATUSES.get(d.status, d.status) if d else "", "signed_on": d.signed_on if d else None,
                    "effective_on": d.effective_on if d else None, "signed": bool(d and d.status in hcs.SIGNED),
                    "url": f"/office?doc={o.office_doc_id}", "created_at": o.created_at})
    return out


# ================================================================== хуки кадровых событий и дел

def on_event(db: Session, user, ev: HrEmployeeEvent) -> list[str]:
    """Новое кадровое событие: пункт ЕФС-1, дело договора / допсоглашения (если у автора есть право на дела),
    проверка штатного расписания (предупреждения возвращаются — событие не запрещается)."""
    ensure_efs(db, ev)
    if ev.kind in ("hire", "transfer", "rate") and user.can("hr_cases", EDIT):
        open_contract_case(db, user, ev)
    warn: list[str] = []
    if ev.kind in ("hire", "transfer", "rate"):
        a = hc.assignment_on(hc.events_of(db, [ev.employment_id])[ev.employment_id], ev.effective_from)
        warn = staffing_check(db, ev.employer_id, ev.effective_from, a.get("staff_slot_id"), a.get("position_id"), a.get("department_id"),
                              a.get("rate"), ev.employment_id)
    return warn


def on_event_cancel(db: Session, user, target: HrEmployeeEvent, reason: str) -> None:
    """Событие отменено: открытые дела договора отменяются; ЕФС-1 не отправлены — не требуются, отправлены — отменяющая форма."""
    for k in db.scalars(select(HrContract).where(HrContract.event_id == target.id, HrContract.status == "draft")):
        c = db.get(HrCase, k.case_id) if k.case_id else None
        k.status = "cancelled"
        k.version += 1
        if c is not None and c.status == "open":
            from datetime import datetime, timezone
            c.status, c.step, c.due_on, c.closed_at = "cancelled", "", None, datetime.now(timezone.utc)
            hcs.entry(db, c, user, "cancel", confirm="crm", comment=f"Событие отменено в кадрах: {reason.strip()}")
            hcs.bump(c)
    i = db.scalar(select(HrEfsItem).where(HrEfsItem.event_id == target.id, HrEfsItem.purpose == "report"))
    if i is None:
        return
    if i.status in ("todo", "formed", "rejected"):
        i.status = "cancelled"
        _hist(i, user, "cancelled", comment=reason.strip())
        i.version += 1
    elif not db.scalar(select(HrEfsItem.id).where(HrEfsItem.event_id == target.id, HrEfsItem.purpose == "cancel")):
        x = HrEfsItem(event_id=target.id, purpose="cancel", employer_id=i.employer_id, employee_id=i.employee_id, kind=i.kind, history=[])
        db.add(x)
        db.flush()
        _hist(x, user, "created", comment=f"Сведения уже отправлены — нужна отменяющая форма: {reason.strip()}")


def after_step(db: Session, user, c: HrCase, code: str, ext_no: str, ext_date: Optional[date]) -> None:
    """Дело «Увольнение»: шаг ЕФС-1 (квитанция) → пункт ЕФС-1 принят; шаг «Трудовая книжка» → движение «выдана»."""
    if c.kind != "termination":
        return
    t = db.scalar(select(HrTermination).where(HrTermination.case_id == c.id))
    if t is None:
        return
    if code == "efs":
        i = db.scalar(select(HrEfsItem).where(HrEfsItem.event_id == t.event_id, HrEfsItem.purpose == "report"))
        if i is not None and i.status in ("todo", "formed", "rejected"):
            i.status, i.sent_on, i.sent_by, i.receipt_no, i.receipt_on, i.channel = "accepted", ext_date, user.id, ext_no[:64], ext_date, "tks"
            i.formed_on = i.formed_on or ext_date
            _hist(i, user, "accepted", on=ext_date, receipt_no=ext_no, comment=f"по делу {c.number}")
            i.version += 1
    if code == "book" and t.book_kind in ("paper", "both"):
        b = db.scalar(select(HrWorkBook).where(HrWorkBook.employee_id == t.employee_id, HrWorkBook.employer_id == c.employer_id))
        if b is not None and b.form == "paper" and _book_state(db, b)[0] == "on_hand":
            db.add(HrWorkBookMove(book_id=b.id, kind="issued", on=t.book_on or ext_date or today(), ref=f"дело {c.number}",
                                  comment="выдана при увольнении", recorded_by=user.id))


# ================================================================== карточка сотрудника

def employee_block(db: Session, user, employee_id: str) -> dict:
    """Раздел «Кадры» карточки: события с отметкой ЗУП, договоры и допсоглашения, трудовая книжка, ЕФС-1."""
    _read(user)
    e = db.get(HrEmployee, employee_id)
    if e is None:
        raise HTTPException(404, "Сотрудник не найден")
    employers = {m.employer_id for m in db.scalars(select(HrEmployment).where(HrEmployment.employee_id == employee_id))
                 if hc.in_scope(hcs.scope(db, user), m.employer_id)}
    if not employers:
        raise HTTPException(404, "Сотрудник не найден")
    names: dict = {}
    out = {"events": [], "contracts": [], "books": [], "efs": []}
    for er in sorted(employers):
        out["events"] += events_register(db, user, er, employee_id=employee_id)
        out["contracts"] += contracts_register(db, user, er, employee_id=employee_id)
        b = db.scalar(select(HrWorkBook).where(HrWorkBook.employee_id == employee_id, HrWorkBook.employer_id == er))
        out["books"].append({"employer_id": er, "book": book_out(db, b, names, full=True) if b else None})
        out["efs"] += [efs_out(db, i, names, e) for i in db.scalars(select(HrEfsItem).where(HrEfsItem.employee_id == employee_id,
                                                                                              HrEfsItem.employer_id == er))]
    return out

