"""«Персонал», этап 4: ведомости (состав, дубли, подтверждение получения), НДФЛ и исполнительные удержания.

Принципы (docs/hr-payroll-stage4.md):
- официальный расчёт — в ЗУП. CRM не считает НДФЛ («второй налоговый движок» не строится): регистрирует номер и дату
  документа ЗУП, сумму (зашифрована), уведомление и уплату, контролирует сроки п. 6 ст. 226 и п. 9 ст. 58 НК;
- исполнительные документы — отдельный закрытый контур (право hr_writs), не дело «Персонала»: их нет в списке дел, рабочем дне,
  календаре, поиске и уведомлениях с подробностями. Реквизиты, взыскатель, получатель и суммы — только зашифрованными;
  журнал фиксирует просмотр и изменение без значений;
- «должно быть удержано» CRM считает только для сверки с ЗУП (доля / твёрдая сумма / долг, предел ст. 99 229-ФЗ и ст. 138 ТК,
  прожиточный минимум — только по постановлению). Очерёдность при нескольких документах — в ЗУП;
- история только дописывается; version — оптимистичная блокировка; idem_key — повтор запроса не создаёт дубль.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc.calendar import DEFAULT_CALENDAR as CAL
from ..core.roles import EDIT, READ
from ..models import (
    AuditLog, HrAbsence, HrCase, HrCaseEntry, HrEmployee, HrEmployment, HrNdflDeduction, HrNdflPeriod, HrPayrollSheet,
    HrSheetMember, HrTermination, HrWrit, HrWritMonth, User,
)
from . import hr_cases as hcs
from . import hr_core as hc

NEEDS = {"ndfl_withheld", "ndfl_notice", "ndfl_pay"}
HALVES = {1: "1–22 число", 2: "23 – конец месяца"}
NDFL_SHEETS = ("salary", "bonus", "vacation", "sick")   # с аванса НДФЛ не удерживается (п. 4 ст. 226, ст. 223 НК)
DUP_BLOCK = ("advance", "salary")                       # дубль в авансе и зарплате блокирует передачу на выплату
DED_KINDS = {"child": "На детей", "property": "Имущественный", "social": "Социальный", "other": "Иной"}
DED_BASES = {"application": "Заявление сотрудника", "ifns_notice": "Уведомление ИФНС"}
WRIT_KINDS = {"alimony": "Алименты на несовершеннолетних детей", "health": "Возмещение вреда здоровью",
              "breadwinner": "Возмещение вреда в связи со смертью кормильца", "crime": "Возмещение ущерба от преступления",
              "other": "Иное взыскание"}
PRIORITY = ("alimony", "health", "breadwinner", "crime")   # предел 70 % (ч. 3 ст. 99 229-ФЗ)
WRIT_SOURCES = {"bailiff": "От судебного пристава", "claimant": "Напрямую от взыскателя"}
WRIT_DOCS = {"writ": "Исполнительный лист", "court_order": "Судебный приказ", "bailiff_order": "Постановление пристава",
             "notary": "Нотариальное соглашение об алиментах", "other": "Иной документ"}
WRIT_METHODS = {"share": "Доля дохода, %", "fixed": "Твёрдая сумма в месяц", "debt": "Долг: % дохода до погашения"}
WRIT_STATUS = {"active": "Исполняется", "ending": "Окончание: вернуть документ", "ended": "Окончен"}
END_REASONS = {"paid": "Долг погашен", "dismissal": "Увольнение должника", "recalled": "Отозван взыскателем или приставом",
               "other": "Иное"}
SECRET_FIELDS = ("doc_no", "doc_date", "issuer", "proceeding_no", "claimant", "recipient", "recipient_details", "fixed_amount",
                 "debt_amount", "note")
NO_RIGHT = "Исполнительные документы видят сотрудники с правом «Персонал: исполнительные документы»"


def _d(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"))


def _seal(obj, aad: str) -> tuple[str, str]:
    from . import hr_crypto
    return hr_crypto.seal(obj, aad)


def _open(text: str, kid: str, aad: str):
    from . import hr_crypto
    return hr_crypto.unseal(text, kid, aad) if text else None


def _workday_on_or_after(d: date) -> date:
    while not CAL.is_workday(d):   # ст. 6.1 НК, ст. 193 ГК: последний день срока — выходной → ближайший рабочий
        d += timedelta(days=1)
    return d


def _last_workday_of_year(y: int) -> date:
    d = date(y, 12, 31)
    while not CAL.is_workday(d):
        d -= timedelta(days=1)
    return d


def half_of(d: date) -> int:
    return 1 if d.day <= 22 else 2


# ================================================================== НДФЛ

def ndfl_due(db: Session, employer_id: str, period: date, half: int, key: str) -> Optional[date]:
    """key: notice | pay. Для 23–31 декабря — последний рабочий день года (п. 6 ст. 226, п. 9 ст. 58 НК). None — не настроено."""
    if half == 2 and period.month == 12:
        return _last_workday_of_year(period.year)
    day = hcs.setting_int(db, employer_id, f"ndfl_{key}_day", f"h{half}", period)
    if day is None:
        return None
    m = period if half == 1 else hcs.next_month(period)
    last = (hcs.next_month(m) - timedelta(days=1)).day
    return _workday_on_or_after(m.replace(day=min(day, last)))


def ndfl_of(db: Session, c: HrCase) -> HrNdflPeriod:
    n = db.scalar(select(HrNdflPeriod).where(HrNdflPeriod.case_id == c.id))
    if n is None:
        raise HTTPException(404, "Период НДФЛ не найден")
    return n


def step_due(db: Session, c: HrCase, code: str) -> Optional[date]:
    if c.kind != "ndfl":
        return None
    n = db.scalar(select(HrNdflPeriod).where(HrNdflPeriod.case_id == c.id))
    if n is None:
        return None
    return ndfl_due(db, n.employer_id, n.period, n.half, "pay" if code == "pay" else "notice")


def ensure_ndfl(db: Session, user, employer_id: str, period: date, half: int, why: str = "", idem_key: Optional[str] = None) -> HrCase:
    """Одно дело НДФЛ на работодателя + месяц + половину; повторный вызов возвращает существующее."""
    if half not in HALVES:
        raise HTTPException(422, "Половина месяца — 1 (1–22 число) или 2 (23 – конец)")
    period = hcs.month_of(period)
    n = db.scalar(select(HrNdflPeriod).where(HrNdflPeriod.employer_id == employer_id, HrNdflPeriod.period == period,
                                             HrNdflPeriod.half == half))
    if n is not None:
        c = db.get(HrCase, n.case_id)
        if c.status != "cancelled":
            return c
    c = hcs._create_case(db, user, "ndfl", employer_id, idem_key, period=period)
    if n is not None:   # отменённое дело остаётся в истории; период ведётся заново новым делом
        n.case_id, n.withheld_enc, n.kid, n.zup_ref, n.withheld_on = c.id, "", "", "", None
        n.notice_ref, n.notice_on, n.paid_ref, n.paid_on = "", None, "", None
        n.version += 1
    else:
        db.add(HrNdflPeriod(case_id=c.id, employer_id=employer_id, period=period, half=half))
    db.flush()
    if why:
        hcs.entry(db, c, user, "comment", comment=why)
    hcs.refresh_due(db, c)
    return c


def open_ndfl(db: Session, user, employer_id: str, period: date, half: int, idem_key: Optional[str]) -> HrCase:
    if (c := hcs.existing(db, idem_key)) is not None:
        return c
    hcs.need(user, "hr_cases", EDIT, "Дела НДФЛ ведут сотрудники с правом «Дела и процессы: правка»")
    hcs.need(user, "hr_payroll", EDIT, "Дела НДФЛ ведут сотрудники с правом «Оплата труда: правка»")
    if not hc.in_scope(hcs.scope(db, user), employer_id):
        raise HTTPException(404, "Работодатель не найден")
    return ensure_ndfl(db, user, employer_id, period, half, idem_key=idem_key)


def on_sheet_paid(db: Session, user, sh: HrPayrollSheet) -> None:
    if sh.kind in NDFL_SHEETS and sh.paid_on:
        c = ensure_ndfl(db, user, sh.employer_id, sh.paid_on, half_of(sh.paid_on))
        hcs.entry(db, c, user, "comment", comment=f"Выплата по ведомости «{hcs.SHEET_KINDS[sh.kind]}» № {sh.ext_no} "
                                                   f"от {sh.paid_on:%d.%m.%Y} — налог удерживается при выплате")


def sync_ndfl_obligation(db: Session, user, n: HrNdflPeriod, active: bool = True) -> None:
    """Обязательство «к оплате» в Финансах: одна сумма за половину месяца, получатель — ФНС России (ЕНП)."""
    from ..models import FinanceObligation
    from .finance.obligations import LineSpec, project_lines
    amount = _open(n.withheld_enc, n.kid, f"ndfl|{n.id}")
    specs = []
    if amount and float(amount) > 0 and active:
        c = db.get(HrCase, n.case_id)
        due = ndfl_due(db, n.employer_id, n.period, n.half, "pay")
        fields = {"deal_id": None, "contract_id": None, "legal_entity_id": n.employer_id, "counterparty_kind": "other",
                  "counterparty_id": None, "counterparty_name_snapshot": "ФНС России (ЕНП)", "direction": "out", "nature": "operational",
                  "title": f"НДФЛ за {n.period:%m.%Y}, {HALVES[n.half]}: {c.number}"[:255], "event_code": "hr_ndfl",
                  "source_line_no": 1, "legal_due_on": due, "legal_due_text": "" if due else "срок уплаты НДФЛ не настроен",
                  "event_on": n.paid_on or due, "event_is_fact": bool(n.paid_on), "forecast_on": n.paid_on or due}
        rev = hashlib.sha256(json.dumps({"a": str(amount), "d": str(n.paid_on), "due": str(due)}, sort_keys=True).encode()).hexdigest()
        specs.append(LineSpec(key="ndfl", revision=rev, amount=_d(amount), currency="RUB", fields=fields, basis={"hr_case": c.number}))
    project_lines(db, "hr_ndfl", n.id, specs, user.id if user else None, None, "дело НДФЛ отменено")
    o = db.scalar(select(FinanceObligation).where(FinanceObligation.source_type == "hr_ndfl", FinanceObligation.source_id == n.id))
    n.finance_obligation_id = o.id if o else None


def on_step(db: Session, user, c: HrCase, code: str, need_: str, ext_no: str, ext_date: Optional[date], comment: str, data: dict,
            has_files: bool, idem_key: Optional[str]):
    n = ndfl_of(db, c)
    more: list[str] = []
    if not ext_date:
        raise HTTPException(422, "Укажите дату")
    if need_ == "ndfl_withheld":
        if not ext_no:
            raise HTTPException(422, "Укажите номер отчёта или документа ЗУП об удержанном НДФЛ")
        hcs.need(user, "hr_payroll", EDIT, "Сумму НДФЛ вносит сотрудник с правом «Оплата труда: правка»")
        try:
            amount = _d(data.get("amount"))
        except Exception:
            raise HTTPException(422, "Укажите сумму удержанного НДФЛ по ЗУП")
        if amount <= 0:
            raise HTTPException(422, "Сумма удержанного НДФЛ больше нуля; если налога за половину месяца нет — отмените дело с причиной")
        n.withheld_enc, n.kid = _seal(str(amount), f"ndfl|{n.id}")
        n.zup_ref, n.withheld_on = ext_no[:64], ext_date
        more.append("amount")
    elif need_ == "ndfl_notice":
        if not ext_no:
            raise HTTPException(422, "Укажите номер квитанции о приёме уведомления")
        due = ndfl_due(db, n.employer_id, n.period, n.half, "notice")
        if due and ext_date > due and not comment.strip():
            raise HTTPException(422, f"Уведомление подано позже срока {due:%d.%m.%Y} — укажите причину в комментарии")
        n.notice_ref, n.notice_on = ext_no[:64], ext_date
    elif need_ == "ndfl_pay":
        if not ext_no:
            raise HTTPException(422, "Укажите номер платёжного поручения ЕНП")
        due = ndfl_due(db, n.employer_id, n.period, n.half, "pay")
        if due and ext_date > due and not comment.strip():
            raise HTTPException(422, f"Уплата позже срока {due:%d.%m.%Y} — укажите причину в комментарии (пени считает ИФНС)")
        n.paid_ref, n.paid_on = ext_no[:64], ext_date
    n.version += 1
    sync_ndfl_obligation(db, user, n)
    data = {k: v for k, v in data.items() if k != "amount"}
    return "manual", ext_no, ext_date, data, more, False


def ndfl_out(db: Session, user, n: HrNdflPeriod) -> dict:
    return {"id": n.id, "case_id": n.case_id, "employer_id": n.employer_id, "period": n.period, "half": n.half, "half_label": HALVES[n.half],
            "zup_ref": n.zup_ref, "withheld_on": n.withheld_on, "has_amount": bool(n.withheld_enc),
            "amount_visible": user.can("hr_payroll", READ), "notice_ref": n.notice_ref, "notice_on": n.notice_on,
            "paid_ref": n.paid_ref, "paid_on": n.paid_on, "notice_due": ndfl_due(db, n.employer_id, n.period, n.half, "notice"),
            "pay_due": ndfl_due(db, n.employer_id, n.period, n.half, "pay"), "finance_obligation_id": n.finance_obligation_id,
            "version": n.version}


def ndfl_amount(db: Session, user, n: HrNdflPeriod) -> Optional[str]:
    hcs.need(user, "hr_payroll", READ, "Сумму НДФЛ видят сотрудники с доступом к оплате труда")
    v = _open(n.withheld_enc, n.kid, f"ndfl|{n.id}")
    db.add(AuditLog(user_id=user.id, deal_id=None, entity="hr_ndfl_period", entity_id=n.id, action="amount_view", before=None, after=None,
                    comment=""))
    return f"{float(v):.2f}" if v is not None else None


def extra_out(db: Session, user, c: HrCase, full: bool, names: dict) -> dict:
    n = db.scalar(select(HrNdflPeriod).where(HrNdflPeriod.case_id == c.id))
    return {"ndfl": ndfl_out(db, user, n)} if n else {}


def on_cancel(db: Session, user, c: HrCase) -> None:
    if c.kind == "ndfl":
        n = db.scalar(select(HrNdflPeriod).where(HrNdflPeriod.case_id == c.id))
        if n is not None:
            if n.paid_on:
                raise HTTPException(409, "НДФЛ уже уплачен — дело не отменяется")
            sync_ndfl_obligation(db, user, n, active=False)


def after_step(db: Session, user, c: HrCase, code: str, ext_date: Optional[date]) -> None:
    """Увольнение: выплата окончательного расчёта → НДФЛ к уплате; исполнительные документы → окончание и возврат."""
    if c.kind != "termination" or code != "pay":
        return
    t = db.scalar(select(HrTermination).where(HrTermination.case_id == c.id))
    if t is None:
        return
    paid = t.paid_on or ext_date
    if paid:
        n = ensure_ndfl(db, user, c.employer_id, paid, half_of(paid))
        hcs.entry(db, n, user, "comment", comment=f"Окончательный расчёт {c.number} выплачен {paid:%d.%m.%Y}")
    for w in db.scalars(select(HrWrit).where(HrWrit.employment_id == t.employment_id, HrWrit.status == "active")):
        _end(db, user, w, "dismissal", t.last_day)


# ================================================================== ведомости: состав, дубли, получение

def _members(db: Session, sheet_id: str) -> list[HrSheetMember]:
    return list(db.scalars(select(HrSheetMember).where(HrSheetMember.sheet_id == sheet_id)))


def _dup_ok(db: Session, case_ids: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for e in db.scalars(select(HrCaseEntry).where(HrCaseEntry.case_id.in_(case_ids or ["-"]), HrCaseEntry.action == "dup_ok")):
        out[(e.data or {}).get("dup_ok", "")] = e.comment
    return out


def dups(db: Session, sh: HrPayrollSheet, names: Optional[dict] = None) -> list[dict]:
    """Сотрудник в двух ведомостях одного вида за месяц (отменённые дела не считаются). ok — отмечено «не дубль» с причиной."""
    mine = {m.employment_id: m for m in _members(db, sh.id)}
    if not mine:
        return []
    others = [s for s in db.scalars(select(HrPayrollSheet).where(HrPayrollSheet.employer_id == sh.employer_id,
                                                                 HrPayrollSheet.period == sh.period, HrPayrollSheet.kind == sh.kind,
                                                                 HrPayrollSheet.id != sh.id))
              if s.case_id and (db.get(HrCase, s.case_id) or HrCase()).status != "cancelled"]
    out = []
    for o in others:
        ok = _dup_ok(db, [sh.case_id, o.case_id])
        for m in _members(db, o.id):
            if m.employment_id in mine:
                out.append({"employment_id": m.employment_id, "employee": hc.full_name(db.get(HrEmployee, m.employee_id)),
                            "other_sheet": o.ext_no, "other_case_id": o.case_id, "ok": m.employment_id in ok,
                            "reason": ok.get(m.employment_id, "")})
    return out


def sheet_extra(db: Session, user, c: HrCase, full: bool, names: dict) -> dict:
    sh = db.get(HrPayrollSheet, c.sheet_id)
    ms = _members(db, sh.id)
    rec = db.scalar(select(HrCaseEntry).where(HrCaseEntry.case_id == c.id, HrCaseEntry.action == "received")
                    .order_by(HrCaseEntry.at.desc()).limit(1))
    out = {"members_count": len(ms), "received_by": hcs._name(db, rec.actor_id, names) if rec else "",
           "received_at": rec.at if rec else None,
           "can_receive": bool(sh.handover_status == "done" and sh.handover_to == user.id and rec is None),
           "members_editable": sh.handover_status == "pending" and c.status == "open"}
    if ms and sh.headcount and len(ms) != sh.headcount:
        out["members_warning"] = f"В составе {len(ms)} чел., в ведомости ЗУП — {sh.headcount}"
    if full:
        out["members"] = sorted(({"employment_id": m.employment_id, "employee_id": m.employee_id,
                                  "employee": hc.full_name(db.get(HrEmployee, m.employee_id))} for m in ms), key=lambda x: x["employee"])
        out["dups"] = dups(db, sh, names)
        if out["members_editable"]:
            end = hcs.next_month(sh.period)
            staff = db.scalars(select(HrEmployment).where(HrEmployment.employer_id == sh.employer_id, HrEmployment.start_date < end))
            out["staff"] = sorted(({"employment_id": m.id, "employee": hc.full_name(db.get(HrEmployee, m.employee_id))}
                                   for m in staff if m.end_date is None or m.end_date >= sh.period), key=lambda x: x["employee"])
    return out


def set_members(db: Session, user, c: HrCase, version: Optional[int], employment_ids: list[str], idem_key: Optional[str]) -> HrCase:
    if idem_key and db.scalar(select(HrCaseEntry.id).where(HrCaseEntry.idem_key == idem_key)):
        return c
    hcs.need(user, "hr_cases", EDIT, "Состав ведомости ведут сотрудники с правом «Дела и процессы: правка»")
    hcs.check_version(c, version)
    sh = db.get(HrPayrollSheet, c.sheet_id) if c.sheet_id else None
    if sh is None:
        raise HTTPException(404, "Ведомость не найдена")
    if c.status != "open" or sh.handover_status != "pending":
        raise HTTPException(409, "Состав меняется до передачи ведомости на выплату")
    hcs.guard_open(db, c.employer_id, [sh.period])
    ids = list(dict.fromkeys(i for i in employment_ids if i))
    emps = {}
    for i in ids:
        m = db.get(HrEmployment, i)
        if m is None or m.employer_id != sh.employer_id:
            raise HTTPException(422, "Сотрудник не работает у этого работодателя")
        emps[i] = m
    cur = {m.employment_id: m for m in _members(db, sh.id)}
    added = [i for i in ids if i not in cur]
    removed = [i for i in cur if i not in emps]
    for i in removed:
        db.delete(cur[i])
    for i in added:
        db.add(HrSheetMember(sheet_id=sh.id, employment_id=i, employee_id=emps[i].employee_id, created_by=user.id))
    db.flush()
    nm = lambda i: hc.full_name(db.get(HrEmployee, (emps.get(i) or cur[i]).employee_id))  # noqa: E731
    parts = [f"включены: {', '.join(nm(i) for i in added)}" if added else "", f"исключены: {', '.join(nm(i) for i in removed)}" if removed else ""]
    hcs.entry(db, c, user, "members", data={"count": len(ids), "added": len(added), "removed": len(removed)},
              comment=f"Состав ведомости: {len(ids)} чел.; " + "; ".join(p for p in parts if p), idem_key=idem_key)
    hcs.bump(c)
    return c


def mark_dup_ok(db: Session, user, c: HrCase, version: Optional[int], employment_id: str, reason: str) -> HrCase:
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(c, version)
    sh = db.get(HrPayrollSheet, c.sheet_id) if c.sheet_id else None
    if sh is None or not any(d["employment_id"] == employment_id for d in dups(db, sh)):
        raise HTTPException(404, "Совпадение не найдено")
    if not reason.strip():
        raise HTTPException(422, "Укажите, почему это не дубль (например, вторая часть выплаты)")
    hcs.entry(db, c, user, "dup_ok", data={"dup_ok": employment_id}, comment=reason)
    hcs.bump(c)
    return c


def before_handover(db: Session, c: HrCase, sh: HrPayrollSheet) -> None:
    if sh.kind in DUP_BLOCK and any(not d["ok"] for d in dups(db, sh)):
        raise HTTPException(409, "Сотрудник включён в другую ведомость того же вида за месяц — исключите его из состава "
                                 "или отметьте «не дубль» с причиной")
    from .deal_service import notify
    if sh.handover_to:
        notify(db, None, sh.handover_to, "hr_sheet_handover", None,
               f"Вам передана ведомость {c.number} ({hcs.SHEET_KINDS[sh.kind].lower()} за {sh.period:%m.%Y}) — подтвердите получение",
               "/hr?tab=calc")


def receive_sheet(db: Session, user, sh: HrPayrollSheet) -> None:
    """Получатель подтверждает, что ведомость получена. Право на дела не нужно — только быть получателем."""
    c = db.get(HrCase, sh.case_id)
    if sh.handover_to != user.id or c is None:
        raise HTTPException(404, "Ведомость не найдена")
    if sh.handover_status != "done":
        raise HTTPException(409, "Ведомость ещё не передана")
    if db.scalar(select(HrCaseEntry.id).where(HrCaseEntry.case_id == c.id, HrCaseEntry.action == "received")):
        return
    hcs.entry(db, c, user, "received", data={"sheet_received": user.id}, comment="Получение ведомости подтверждено получателем")
    hcs.bump(c)


def inbox(db: Session, user) -> list[dict]:
    """Ведомости, переданные мне и ещё не подтверждённые: без сумм."""
    out = []
    for sh in db.scalars(select(HrPayrollSheet).where(HrPayrollSheet.handover_to == user.id, HrPayrollSheet.handover_status == "done")):
        c = db.get(HrCase, sh.case_id) if sh.case_id else None
        if c is None or db.scalar(select(HrCaseEntry.id).where(HrCaseEntry.case_id == c.id, HrCaseEntry.action == "received")):
            continue
        out.append({"sheet_id": sh.id, "case_id": c.id, "number": c.number, "kind_label": hcs.SHEET_KINDS[sh.kind], "period": sh.period,
                    "ext_no": sh.ext_no, "handover_on": sh.handover_on, "pay_due": sh.pay_due})
    return out


def period_sheet_items(db: Session, user, employer_id: str, month: date) -> tuple[list[dict], list[dict]]:
    """Для закрытия месяца: (блокирующие — дубли без отметки; информационные — отпуск или больничный без ведомости)."""
    sheets = db.scalars(select(HrPayrollSheet).where(HrPayrollSheet.employer_id == employer_id, HrPayrollSheet.period == month)).all()
    block, info, seen = [], [], set()
    for s in sheets:
        c = db.get(HrCase, s.case_id) if s.case_id else None
        if c is None or c.status == "cancelled":
            continue
        for d in dups(db, s):
            key = (frozenset((s.case_id, d["other_case_id"])), d["employment_id"])
            if d["ok"] or key in seen:
                continue
            seen.add(key)
            block.append({"text": f"{d['employee']}: в двух ведомостях «{hcs.SHEET_KINDS[s.kind]}» за месяц (№ {s.ext_no} и № {d['other_sheet']})",
                          "case_id": s.case_id})
    end = hcs.next_month(month)
    for kind in ("vacation", "sick"):
        if kind == "sick" and not hcs.can_sick(user):
            continue
        ks = [s for s in sheets if s.kind == kind]
        ms = {m.employee_id for s in ks for m in _members(db, s.id)}
        if not ms:   # состав не ведётся — сверять не с чем
            continue
        for a in db.scalars(select(HrAbsence).where(HrAbsence.employer_id == employer_id, HrAbsence.kind == kind,
                                                    HrAbsence.status != "cancelled", HrAbsence.date_from >= month, HrAbsence.date_from < end)):
            if a.employee_id not in ms:
                info.append({"text": f"{hc.full_name(db.get(HrEmployee, a.employee_id))}: {'отпуск' if kind == 'vacation' else 'больничный'} "
                                     f"с {a.date_from:%d.%m.%Y}, но нет в ведомости «{hcs.SHEET_KINDS[kind]}» месяца", "warn": True})
    return block, info


# ================================================================== вычеты

def _ded_out(db: Session, d: HrNdflDeduction, names: dict) -> dict:
    late = d.from_month < hcs.month_of(d.received_on)
    return {"id": d.id, "employer_id": d.employer_id, "employee_id": d.employee_id, "employment_id": d.employment_id,
            "employee": hc.full_name(db.get(HrEmployee, d.employee_id)), "kind": d.kind, "kind_label": DED_KINDS[d.kind],
            "basis": d.basis, "basis_label": DED_BASES[d.basis], "doc_no": d.doc_no, "doc_date": d.doc_date, "received_on": d.received_on,
            "from_month": d.from_month, "late": late, "needs_recalc": late and d.status == "active" and not d.recalc_on,
            "recalc_ref": d.recalc_ref, "recalc_on": d.recalc_on, "status": d.status, "comment": d.comment,
            "by": hcs._name(db, d.created_by, names), "version": d.version}


def list_deductions(db: Session, user, employer_id: str = "", employee_id: str = "") -> list[dict]:
    hcs.need(user, "hr_payroll", READ, "Вычеты видят сотрудники с доступом к оплате труда")
    sc = hcs.scope(db, user)
    q = select(HrNdflDeduction).order_by(HrNdflDeduction.received_on.desc())
    if employer_id:
        q = q.where(HrNdflDeduction.employer_id == employer_id)
    if employee_id:
        q = q.where(HrNdflDeduction.employee_id == employee_id)
    names: dict = {}
    return [_ded_out(db, d, names) for d in db.scalars(q.limit(500)) if hc.in_scope(sc, d.employer_id)]


def create_deduction(db: Session, user, employment_id: str, kind: str, basis: str, doc_no: str, doc_date: Optional[date],
                     received_on: date, from_month: date, comment: str, idem_key: Optional[str]) -> HrNdflDeduction:
    from .deal_service import audit
    if idem_key and (d := db.scalar(select(HrNdflDeduction).where(HrNdflDeduction.idem_key == idem_key))) is not None:
        return d
    hcs.need(user, "hr_payroll", EDIT, "Вычеты вносит сотрудник с правом «Оплата труда: правка»")
    m = db.get(HrEmployment, employment_id)
    if m is None or not hc.in_scope(hcs.scope(db, user), m.employer_id):
        raise HTTPException(404, "Сотрудник не найден")
    if kind not in DED_KINDS or basis not in DED_BASES:
        raise HTTPException(422, "Вид вычета и основание — из списка")
    if basis == "ifns_notice" and not (doc_no.strip() and doc_date):
        raise HTTPException(422, "Укажите номер и дату уведомления ИФНС")
    if not received_on or not from_month:
        raise HTTPException(422, "Укажите дату получения и месяц, с которого предоставляется вычет")
    hcs.guard_open(db, m.employer_id, [hcs.month_of(received_on)])
    d = HrNdflDeduction(employer_id=m.employer_id, employee_id=m.employee_id, employment_id=m.id, kind=kind, basis=basis,
                        doc_no=doc_no.strip()[:64], doc_date=doc_date, received_on=received_on, from_month=hcs.month_of(from_month),
                        comment=comment.strip(), created_by=user.id, idem_key=idem_key)
    db.add(d)
    db.flush()
    audit(db, user.id, None, "hr_ndfl_deduction", d.id, "create", after={"kind": kind, "basis": basis, "late": d.from_month < hcs.month_of(received_on)})
    return d


def update_deduction(db: Session, user, d: HrNdflDeduction, version: Optional[int], action: str, ext_no: str, ext_date: Optional[date],
                     comment: str) -> HrNdflDeduction:
    from .deal_service import audit
    hcs.need(user, "hr_payroll", EDIT, "Вычеты ведёт сотрудник с правом «Оплата труда: правка»")
    if not hc.in_scope(hcs.scope(db, user), d.employer_id):
        raise HTTPException(404, "Вычет не найден")
    hcs.check_version(d, version)
    if d.status != "active":
        raise HTTPException(409, "Вычет отозван")
    if action == "recalc":
        if not ext_no.strip() or not ext_date:
            raise HTTPException(422, "Укажите номер и дату документа перерасчёта в ЗУП")
        d.recalc_ref, d.recalc_on = ext_no.strip()[:64], ext_date
    elif action == "withdraw":
        if not comment.strip():
            raise HTTPException(422, "Укажите причину (например, уведомление ИФНС об отказе)")
        d.status = "withdrawn"
    else:
        raise HTTPException(422, "Неизвестное действие")
    d.comment = (d.comment + ("\n" if d.comment else "") + comment.strip()).strip()
    hcs.bump(d)
    audit(db, user.id, None, "hr_ndfl_deduction", d.id, action, after={"fields": ["recalc_ref", "recalc_on"] if action == "recalc" else ["status"]})
    return d


def period_ndfl_items(db: Session, user, employer_id: str, month: date) -> list[dict]:
    from ..core.clock import today
    now = today()
    items = []
    for n in db.scalars(select(HrNdflPeriod).where(HrNdflPeriod.employer_id == employer_id, HrNdflPeriod.period == month)
                        .order_by(HrNdflPeriod.half)):
        c = db.get(HrCase, n.case_id)
        if c is None or c.status != "open":
            continue
        title = (hcs.step_def(c, c.step) or {}).get("title", "")
        if c.step == "withheld":
            items.append({"text": f"{c.number} — НДФЛ {HALVES[n.half]}: удержание по ЗУП не внесено", "case_id": c.id})
        elif c.due_on and c.due_on < now:
            items.append({"text": f"{c.number} — НДФЛ {HALVES[n.half]}: просрочен шаг «{title}» (срок {c.due_on:%d.%m.%Y})", "case_id": c.id})
    late = [d for d in db.scalars(select(HrNdflDeduction).where(HrNdflDeduction.employer_id == employer_id, HrNdflDeduction.status == "active",
                                                                HrNdflDeduction.recalc_on.is_(None), HrNdflDeduction.received_on >= month,
                                                                HrNdflDeduction.received_on < hcs.next_month(month)))
            if d.from_month < month]
    if late:
        if user.can("hr_payroll", READ):
            items += [{"text": f"{hc.full_name(db.get(HrEmployee, d.employee_id))}: вычет с {d.from_month:%m.%Y} получен "
                               f"{d.received_on:%d.%m.%Y} — нужен перерасчёт в ЗУП"} for d in late]
        else:
            items.append({"text": f"Вычетов, требующих перерасчёта: {len(late)} (подробности — с правом «Оплата труда»)"})
    return items


# ================================================================== исполнительные документы

def need_writs(user, level: int = READ) -> None:
    if not user.can("hr_writs", level):
        raise HTTPException(403, NO_RIGHT if level == READ else "Исполнительные документы ведут сотрудники с правом «исполнительные документы: правка»")


def _view(db: Session, user, entity: str, entity_id: str, action: str = "view", fields: Optional[list] = None) -> None:
    """Журнал без значений: кто, когда, что открыл или изменил (список полей)."""
    db.add(AuditLog(user_id=user.id, deal_id=None, entity=entity, entity_id=entity_id, action=action, before=None,
                    after={"fields": fields} if fields else None, comment=""))


def writ_of(db: Session, user, writ_id: str) -> HrWrit:
    need_writs(user)
    w = db.get(HrWrit, writ_id)
    if w is None or not hc.in_scope(hcs.scope(db, user), w.employer_id):
        raise HTTPException(404, "Исполнительный документ не найден")
    return w


def _secret(w: HrWrit) -> dict:
    return _open(w.data_enc, w.kid, f"writ|{w.id}") or {}


def _limit(db: Session, w: HrWrit, on: date) -> Optional[int]:
    return hcs.setting_int(db, w.employer_id, "writ_limit_pct", "priority" if w.kind in PRIORITY else "general", on)


def _month_data(m: HrWritMonth) -> dict:
    return _open(m.data_enc, m.kid, f"writm|{m.id}") or {}


def withheld_total(db: Session, w: HrWrit, before: Optional[date] = None) -> Decimal:
    tot = Decimal("0")
    for m in db.scalars(select(HrWritMonth).where(HrWritMonth.writ_id == w.id)):
        if before is None or m.period < before:
            tot += _d(_month_data(m).get("withheld") or 0)
    return tot


def calc_due(db: Session, w: HrWrit, period: date, income: Decimal) -> tuple[Decimal, list[str]]:
    """«Должно быть удержано» для сверки с ЗУП. Доход — после удержания НДФЛ (ч. 1 ст. 99 229-ФЗ)."""
    sec = _secret(w)
    notes: list[str] = []
    if w.method == "fixed":
        due = _d(sec.get("fixed_amount") or 0)
    else:
        due = _d(income * Decimal(str(w.share_pct or 0)) / 100)
    if w.method == "debt":
        rest = _d(sec.get("debt_amount") or 0) - withheld_total(db, w, before=period)
        if due > rest:
            due = max(rest, Decimal("0"))
            notes.append("ограничено остатком долга")
    lim = _limit(db, w, period)
    if lim is None:
        notes.append("предел удержания не настроен")
    elif due > _d(income * lim / 100):
        due = _d(income * lim / 100)
        notes.append(f"ограничено пределом {lim} %")
    if w.keep_min and w.kind not in PRIORITY:
        pm = hcs.setting_int(db, w.employer_id, "subsistence_min", "rub", period)
        if pm is None:
            notes.append("прожиточный минимум не настроен")
        elif due > max(income - pm, Decimal("0")):
            due = _d(max(income - pm, Decimal("0")))
            notes.append("сохранён прожиточный минимум")
    return due, notes


def writ_out(db: Session, user, w: HrWrit, full: bool = False, names: Optional[dict] = None) -> dict:
    names = names if names is not None else {}
    out = {"id": w.id, "number": w.number, "employer_id": w.employer_id, "employee_id": w.employee_id, "employment_id": w.employment_id,
           "employee": hc.full_name(db.get(HrEmployee, w.employee_id)), "kind": w.kind, "kind_label": WRIT_KINDS[w.kind],
           "source": w.source, "source_label": WRIT_SOURCES[w.source], "doc_kind": w.doc_kind, "doc_kind_label": WRIT_DOCS[w.doc_kind],
           "received_on": w.received_on, "method": w.method, "method_label": WRIT_METHODS[w.method],
           "share_pct": float(w.share_pct) if w.share_pct is not None else None, "keep_min": w.keep_min,
           "zup_ref": w.zup_ref, "zup_on": w.zup_on, "status": w.status, "status_label": WRIT_STATUS[w.status],
           "end_reason": w.end_reason, "end_reason_label": END_REASONS.get(w.end_reason, ""), "ended_on": w.ended_on,
           "return_due": w.return_due, "returned_on": w.returned_on, "return_ref": w.return_ref, "version": w.version,
           "can_edit": user.can("hr_writs", EDIT)}
    ms = list(db.scalars(select(HrWritMonth).where(HrWritMonth.writ_id == w.id).order_by(HrWritMonth.period.desc())))
    out["issues"] = sum(1 for m in ms if (m.has_diff and not m.diff_reason) or m.over_limit)
    if full:
        sec = _secret(w)
        out["secret"] = {k: sec.get(k, "") for k in SECRET_FIELDS}
        out["months"] = []
        for m in ms:
            md = _month_data(m)
            out["months"].append({"id": m.id, "period": m.period, "paid_on": m.paid_on, "income": md.get("income"), "withheld": md.get("withheld"),
                                  "due": md.get("due"), "notes": md.get("notes", []), "has_diff": m.has_diff, "diff_reason": m.diff_reason,
                                  "over_limit": m.over_limit, "transfer_due": m.transfer_due, "transferred_on": m.transferred_on,
                                  "transfer_ref": m.transfer_ref, "by": hcs._name(db, m.created_by, names), "version": m.version})
        if w.method == "debt":
            out["debt_rest"] = str(max(_d(sec.get("debt_amount") or 0) - withheld_total(db, w), Decimal("0")))
        out["limit_pct"] = _limit(db, w, w.received_on)
        _view(db, user, "hr_writ", w.id)
    return out


def list_writs(db: Session, user, employer_id: str = "", employee_id: str = "", status: str = "") -> list[dict]:
    need_writs(user)
    sc = hcs.scope(db, user)
    q = select(HrWrit).order_by(HrWrit.received_on.desc())
    if employer_id:
        q = q.where(HrWrit.employer_id == employer_id)
    if employee_id:
        q = q.where(HrWrit.employee_id == employee_id)
    if status:
        q = q.where(HrWrit.status == status)
    names: dict = {}
    return [writ_out(db, user, w, False, names) for w in db.scalars(q.limit(500)) if hc.in_scope(sc, w.employer_id)]


def _clean_secret(body: dict) -> dict:
    sec = {k: (str(body.get(k) or "").strip()[:2000]) for k in SECRET_FIELDS}
    for k in ("fixed_amount", "debt_amount"):
        if sec[k]:
            try:
                v = _d(sec[k].replace(",", ".").replace(" ", ""))
            except Exception:
                raise HTTPException(422, "Сумма — число")
            if v <= 0:
                raise HTTPException(422, "Сумма больше нуля")
            sec[k] = str(v)
    return sec


def _validate(w: HrWrit, sec: dict) -> None:
    if w.kind not in WRIT_KINDS or w.source not in WRIT_SOURCES or w.doc_kind not in WRIT_DOCS or w.method not in WRIT_METHODS:
        raise HTTPException(422, "Вид, источник, вид документа и способ удержания — из списка")
    if not sec.get("doc_no") or not sec.get("doc_date"):
        raise HTTPException(422, "Укажите номер и дату документа")
    if w.method in ("share", "debt"):
        if w.share_pct is None or not (0 < float(w.share_pct) <= 70):
            raise HTTPException(422, "Доля удержания — от 0 до 70 %")
    if w.method == "fixed" and not sec.get("fixed_amount"):
        raise HTTPException(422, "Укажите твёрдую сумму в месяц")
    if w.method == "debt" and not sec.get("debt_amount"):
        raise HTTPException(422, "Укажите сумму долга")
    if w.keep_min and w.kind in PRIORITY:
        raise HTTPException(422, "Прожиточный минимум не сохраняется по алиментам и возмещению вреда (ч. 1.1 ст. 99 229-ФЗ)")


def create_writ(db: Session, user, employment_id: str, body: dict, idem_key: Optional[str]) -> HrWrit:
    from .numbering import next_seq
    if idem_key and (w := db.scalar(select(HrWrit).where(HrWrit.idem_key == idem_key))) is not None:
        return w
    need_writs(user, EDIT)
    m = db.get(HrEmployment, employment_id)
    if m is None or not hc.in_scope(hcs.scope(db, user), m.employer_id):
        raise HTTPException(404, "Сотрудник не найден")
    if not body.get("received_on"):
        raise HTTPException(422, "Укажите дату поступления документа")
    sec = _clean_secret(body.get("secret") or {})
    w = HrWrit(employer_id=m.employer_id, employee_id=m.employee_id, employment_id=m.id, kind=body.get("kind") or "",
               source=body.get("source") or "", doc_kind=body.get("doc_kind") or "", received_on=body["received_on"],
               method=body.get("method") or "", share_pct=body.get("share_pct"), keep_min=bool(body.get("keep_min")),
               created_by=user.id, idem_key=idem_key, number="-")
    _validate(w, sec)
    for o in db.scalars(select(HrWrit).where(HrWrit.employment_id == m.id)):
        s2 = _secret(o)
        if s2.get("doc_no") == sec["doc_no"] and s2.get("doc_date") == sec["doc_date"]:
            raise HTTPException(409, f"Этот документ уже зарегистрирован: {o.number}")
    w.number = f"HR-И-{next_seq(db, 'hr_writ', 0, 1):04d}"
    db.add(w)
    db.flush()
    w.data_enc, w.kid = _seal(sec, f"writ|{w.id}")
    _view(db, user, "hr_writ", w.id, "create", [k for k, v in sec.items() if v] + ["kind", "method"])
    return w


def update_writ(db: Session, user, w: HrWrit, version: Optional[int], body: dict) -> HrWrit:
    need_writs(user, EDIT)
    hcs.check_version(w, version)
    if w.status == "ended":
        raise HTTPException(409, "Исполнение окончено — документ не меняется")
    fields = []
    if "secret" in body:
        sec = {**_secret(w), **_clean_secret({**_secret(w), **(body.get("secret") or {})})}
        fields += [k for k in SECRET_FIELDS if sec.get(k) != _secret(w).get(k)]
    else:
        sec = _secret(w)
    for k in ("method", "share_pct", "keep_min", "zup_ref", "zup_on"):
        if k in body:
            setattr(w, k, body[k] if k != "zup_ref" else str(body[k] or "").strip()[:64])
            fields.append(k)
    _validate(w, sec)
    w.data_enc, w.kid = _seal(sec, f"writ|{w.id}")
    hcs.bump(w)
    _view(db, user, "hr_writ", w.id, "update", fields)
    return w


def _transfer_due(db: Session, w: HrWrit, paid_on: Optional[date]) -> Optional[date]:
    if not paid_on:
        return None
    n = hcs.setting_int(db, w.employer_id, "writ_transfer_days", "days", paid_on)
    return _workday_on_or_after(paid_on + timedelta(days=n)) if n is not None else None


def add_month(db: Session, user, w: HrWrit, period: date, paid_on: Optional[date], income, withheld, diff_reason: str,
              idem_key: Optional[str]) -> HrWritMonth:
    if idem_key and (m := db.scalar(select(HrWritMonth).where(HrWritMonth.idem_key == idem_key))) is not None:
        return m
    need_writs(user, EDIT)
    if w.status == "ended":
        raise HTTPException(409, "Исполнение окончено")
    period = hcs.month_of(period)
    hcs.guard_open(db, w.employer_id, [period])
    if db.scalar(select(HrWritMonth.id).where(HrWritMonth.writ_id == w.id, HrWritMonth.period == period)):
        raise HTTPException(409, "Удержание за этот месяц уже внесено — исправьте существующую запись")
    try:
        inc, wh = _d(income), _d(withheld)
    except Exception:
        raise HTTPException(422, "Доход после НДФЛ и удержанную сумму укажите числом")
    if inc < 0 or wh < 0:
        raise HTTPException(422, "Суммы не отрицательные")
    m = HrWritMonth(writ_id=w.id, period=period, paid_on=paid_on, created_by=user.id, idem_key=idem_key)
    db.add(m)
    db.flush()
    _fill_month(db, w, m, inc, wh, diff_reason)
    _view(db, user, "hr_writ_month", m.id, "create", ["income", "withheld"])
    return m


def _fill_month(db: Session, w: HrWrit, m: HrWritMonth, inc: Decimal, wh: Decimal, diff_reason: str) -> None:
    due, notes = calc_due(db, w, m.period, inc)
    lim = _limit(db, w, m.period)
    m.has_diff = abs(wh - due) > Decimal("0.01")
    m.over_limit = lim is not None and wh > _d(inc * lim / 100) + Decimal("0.01")
    m.diff_reason = diff_reason.strip() if m.has_diff else ""
    m.transfer_due = _transfer_due(db, w, m.paid_on)
    m.data_enc, m.kid = _seal({"income": str(inc), "withheld": str(wh), "due": str(due), "notes": notes}, f"writm|{m.id}")


def update_month(db: Session, user, w: HrWrit, m: HrWritMonth, version: Optional[int], body: dict) -> HrWritMonth:
    need_writs(user, EDIT)
    hcs.check_version(m, version)
    fields = []
    if "transferred_on" in body or "transfer_ref" in body:
        if not body.get("transferred_on") or not str(body.get("transfer_ref") or "").strip():
            raise HTTPException(422, "Укажите дату и номер платёжного поручения взыскателю")
        if m.transfer_due and body["transferred_on"] > m.transfer_due and not str(body.get("comment") or "").strip():
            raise HTTPException(422, f"Перечислено позже срока {m.transfer_due:%d.%m.%Y} — укажите причину")
        m.transferred_on, m.transfer_ref = body["transferred_on"], str(body["transfer_ref"]).strip()[:64]
        fields += ["transferred_on", "transfer_ref"]
    if any(k in body for k in ("income", "withheld", "paid_on")):
        hcs.guard_open(db, w.employer_id, [m.period])
        md = _month_data(m)
        if "paid_on" in body:
            m.paid_on = body["paid_on"]
        _fill_month(db, w, m, _d(body.get("income", md.get("income"))), _d(body.get("withheld", md.get("withheld"))),
                    str(body.get("diff_reason", m.diff_reason) or ""))
        fields += [k for k in ("income", "withheld", "paid_on") if k in body]
    elif "diff_reason" in body:
        if not m.has_diff:
            raise HTTPException(409, "Расхождения нет")
        if not str(body["diff_reason"] or "").strip():
            raise HTTPException(422, "Укажите причину расхождения (например, очерёдность в ЗУП)")
        m.diff_reason = str(body["diff_reason"]).strip()
        fields.append("diff_reason")
    hcs.bump(m)
    _view(db, user, "hr_writ_month", m.id, "update", fields)
    return m


def _end(db: Session, user, w: HrWrit, reason: str, ended_on: date) -> None:
    from .access_service import perms_for
    from .deal_service import notify
    n = hcs.setting_int(db, w.employer_id, "writ_return_days", "days", ended_on)
    w.status, w.end_reason, w.ended_on = "ending", reason, ended_on
    w.return_due = ended_on + timedelta(days=n) if n is not None else None
    hcs.bump(w)
    _view(db, user, "hr_writ", w.id, "end", ["status", "end_reason", "ended_on"])
    for u in db.scalars(select(User).where(User.is_active.is_(True))):   # без имени и сумм — только номер документа
        if perms_for(db, u).get("hr_writs", 0) >= READ and hc.in_scope(hc.allowed_employers(db, u), w.employer_id):
            notify(db, None, u.id, "hr_writ_return", None,
                   f"Исполнительный документ {w.number}: окончание исполнения — вернуть документ"
                   + (f" до {w.return_due:%d.%m.%Y}" if w.return_due else ""), "/hr?tab=calc")


def end_writ(db: Session, user, w: HrWrit, version: Optional[int], reason: str, ended_on: Optional[date]) -> HrWrit:
    need_writs(user, EDIT)
    hcs.check_version(w, version)
    if w.status != "active":
        raise HTTPException(409, "Документ уже не исполняется")
    if reason not in END_REASONS or not ended_on:
        raise HTTPException(422, "Укажите причину и дату окончания")
    _end(db, user, w, reason, ended_on)
    return w


def return_writ(db: Session, user, w: HrWrit, version: Optional[int], returned_on: Optional[date], ref: str, comment: str) -> HrWrit:
    need_writs(user, EDIT)
    hcs.check_version(w, version)
    if w.status != "ending":
        raise HTTPException(409, "Сначала отметьте окончание исполнения")
    if not returned_on or not ref.strip():
        raise HTTPException(422, "Укажите дату и способ возврата (номер письма, РПО или отметка о передаче)")
    if w.return_due and returned_on > w.return_due and not comment.strip():
        raise HTTPException(422, f"Возврат позже срока {w.return_due:%d.%m.%Y} — укажите причину")
    w.status, w.returned_on, w.return_ref = "ended", returned_on, ref.strip()[:64]
    hcs.bump(w)
    _view(db, user, "hr_writ", w.id, "return", ["returned_on", "return_ref"])
    return w


def period_writ_items(db: Session, user, employer_id: str, month: date) -> list[dict]:
    """Для закрытия месяца. Без права hr_writs — только число вопросов, без имён и номеров."""
    from ..core.clock import today
    now = today()
    end = hcs.next_month(month)
    edge = min(now, end - timedelta(days=1))
    items: list[dict] = []
    by_emp: dict[str, list[tuple[HrWrit, dict]]] = {}
    for w in db.scalars(select(HrWrit).where(HrWrit.employer_id == employer_id, HrWrit.received_on < end)):
        if w.status == "ended" and (w.ended_on or w.received_on) < month:
            continue
        m = db.scalar(select(HrWritMonth).where(HrWritMonth.writ_id == w.id, HrWritMonth.period == month))
        live = w.status == "active" or (w.ended_on and w.ended_on >= month)
        if m is None and live:
            items.append({"text": f"{w.number}: удержание за месяц не внесено (поступил {w.received_on:%d.%m.%Y})", "writ_id": w.id})
        if m is not None:
            md = _month_data(m)
            by_emp.setdefault(w.employee_id, []).append((w, md))
            if m.has_diff and not m.diff_reason:
                items.append({"text": f"{w.number}: удержано не столько, сколько должно по расчёту, — укажите причину", "writ_id": w.id})
            if m.over_limit:
                items.append({"text": f"{w.number}: удержано больше предела ст. 99 229-ФЗ", "writ_id": w.id})
            if not m.transferred_on and m.transfer_due and m.transfer_due < now:
                items.append({"text": f"{w.number}: перечисление взыскателю просрочено (срок {m.transfer_due:%d.%m.%Y})", "writ_id": w.id})
        if w.status == "ending" and not w.returned_on and w.return_due and w.return_due <= edge:
            items.append({"text": f"{w.number}: документ не возвращён (срок {w.return_due:%d.%m.%Y})", "writ_id": w.id})
    for emp, rows in by_emp.items():
        if len(rows) < 2:
            continue
        lims = [x for x in (_limit(db, w, month) for w, _ in rows) if x is not None]
        inc = max(_d(md.get("income") or 0) for _, md in rows)
        tot = sum((_d(md.get("withheld") or 0) for _, md in rows), Decimal("0"))
        if lims and tot > _d(inc * max(lims) / 100) + Decimal("0.01"):
            items.append({"text": f"{', '.join(w.number for w, _ in rows)}: суммарно удержано больше предела — очерёдность проверьте в ЗУП"})
    if items and not user.can("hr_writs", READ):
        return [{"text": f"Вопросов по исполнительным документам: {len(items)} (подробности — с правом «Исполнительные документы»)"}]
    return items
