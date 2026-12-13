"""«Персонал», этап 1: закрытие расчётного месяца работодателя.

Проверки считаются на сервере и только по данным, зарегистрированным в CRM (CRM не видит ЗУП напрямую — так и подписано в ответе).
Блокирующая проверка не обходится прямым вызовом API: close() пересчитывает проверки в той же транзакции.
Ручные подтверждения (табели, пересчёт НДФЛ и взносов) — записи confirm/revoke в hr_period_entries: дата, автор, внешний номер.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import HrAbsence, HrCase, HrPayrollSheet, HrPeriod, HrPeriodEntry
from . import hr_cases as hcs
from . import hr_core as hc

MANUAL_CHECKS = {"timesheet": "Табели учёта рабочего времени подтверждены", "taxes": "Пересчёт НДФЛ и страховых взносов выполнен в ЗУП"}


def get_period(db: Session, employer_id: str, month: date, create: bool = False) -> Optional[HrPeriod]:
    month = hcs.month_of(month)
    p = db.scalar(select(HrPeriod).where(HrPeriod.employer_id == employer_id, HrPeriod.month == month))
    if p is None and create:
        p = HrPeriod(employer_id=employer_id, month=month, state="open")
        db.add(p)
        db.flush()
    return p


def _manual_state(db: Session, p: Optional[HrPeriod], code: str) -> Optional[HrPeriodEntry]:
    """Действующее подтверждение — последнее confirm после последнего revoke и после последнего повторного открытия."""
    if p is None:
        return None
    last = None
    for e in db.scalars(select(HrPeriodEntry).where(HrPeriodEntry.period_id == p.id).order_by(HrPeriodEntry.at, HrPeriodEntry.id)):
        if e.action == "confirm" and e.check_code == code:
            last = e
        elif (e.action == "revoke" and e.check_code == code) or e.action == "reopen":
            last = None
    return last


def checks(db: Session, user, employer_id: str, month: date) -> dict:
    month = hcs.month_of(month)
    end = hcs.next_month(month)
    p = get_period(db, employer_id, month)
    names: dict = {}
    out = []
    # 1. отсутствия месяца проведены в ЗУП
    rows = db.scalars(select(HrAbsence).where(HrAbsence.employer_id == employer_id, HrAbsence.status != "cancelled",
                                              HrAbsence.date_from < end, or_(HrAbsence.date_to.is_(None), HrAbsence.date_to >= month))).all()
    bad = [r for r in rows if r.zup_posted_on is None and r.kind in ("vacation", "sick", "trip")]
    out.append({"code": "absences", "title": "Отсутствия месяца проведены в ЗУП", "source": "crm",
                "state": "blocked" if bad else "ok", "total": len(rows),
                "items": [{"text": f"{a['employee']}: {a['kind_label'].lower()} с {r.date_from:%d.%m.%Y} — не проведено в ЗУП",
                           "absence": a} for r in bad for a in [hcs.absence_out(db, user, r, names=names)]]})
    # 2. ведомость зарплаты зарегистрирована и проверена; ведомостей с замечаниями нет
    sheets = db.scalars(select(HrPayrollSheet).where(HrPayrollSheet.employer_id == employer_id, HrPayrollSheet.period == month)).all()
    salary = [s for s in sheets if s.kind == "salary"]
    issues = [s for s in sheets if s.review_status == "issues"]
    items = []
    if not salary:
        items.append({"text": "Ведомость зарплаты за месяц не зарегистрирована"})
    elif not any(s.review_status == "ok" for s in salary):
        items.append({"text": "Ведомость зарплаты не проверена"})
    items += [{"text": f"{hcs.SHEET_KINDS[s.kind]} № {s.ext_no}: есть замечания", "case_id": s.case_id} for s in issues]
    from . import hr_stage4   # этап 4: дубль начисления блокирует; отпуск или больничный без ведомости — к сведению
    dup_items, info_items = hr_stage4.period_sheet_items(db, user, employer_id, month)
    items += dup_items
    out.append({"code": "sheets", "title": "Ведомости месяца зарегистрированы и проверены, дублей нет", "source": "crm",
                "state": "blocked" if items else "ok", "total": len(sheets), "items": items + info_items})
    # 3. обязательные дела периода закрыты или осознанно перенесены
    open_cases = db.scalars(hcs.cases_query(db, user).where(HrCase.employer_id == employer_id, HrCase.period == month,
                                                             HrCase.status == "open", HrCase.deferred_to.is_(None),
                                                             HrCase.kind.not_in(hcs.STAGE4_KINDS + hcs.STAGE5_KINDS))).all()
    hidden = 0
    if not hcs.can_sick(user):   # чужие дела больничного тоже блокируют — без раскрытия, только числом
        hidden = len(db.scalars(select(HrCase.id).where(HrCase.employer_id == employer_id, HrCase.period == month, HrCase.status == "open",
                                                        HrCase.deferred_to.is_(None), HrCase.sensitivity == "sick")).all())
    items = [{"text": f"{c.number} — {hcs.TEMPLATES[c.kind]['title'].lower()}: открыт шаг «{(hcs.step_def(c, c.step) or {}).get('title', '')}»",
              "case_id": c.id} for c in open_cases]
    if hidden:
        items.append({"text": f"Ещё дел без доступа: {hidden}"})
    out.append({"code": "cases", "title": "Дела периода закрыты или перенесены с причиной", "source": "crm",
                "state": "blocked" if items else "ok", "items": items})
    # этап 2: командировки месяца закрыты, авансовые отчёты не просрочены
    from . import hr_trips as ht
    trips = db.scalars(select(HrCase).where(HrCase.employer_id == employer_id, HrCase.kind == "trip", HrCase.status == "open",
                                            HrCase.deferred_to.is_(None))).all()
    items = []
    for c in trips:
        a = db.get(HrAbsence, c.absence_id)
        if a and a.date_from < end and (a.date_to or a.date_from) >= month:
            items.append({"text": f"{c.number} — командировка {hcs.absence_out(db, user, a, names=names)['employee']}: "
                                  f"открыт шаг «{(hcs.step_def(c, c.step) or {}).get('title', '')}»", "case_id": c.id})
    over = db.scalars(select(HrCase).where(HrCase.employer_id == employer_id, HrCase.kind == "advance_report", HrCase.status == "open",
                                           HrCase.due_on.is_not(None), HrCase.due_on < end)).all()
    from ..core.clock import today as _today
    now = _today()
    for c in over:
        if c.due_on < now:
            items.append({"text": f"{c.number} — авансовый отчёт просрочен (срок {c.due_on:%d.%m.%Y})", "case_id": c.id})
    out.append({"code": "trips", "title": "Командировки месяца закрыты, авансовые отчёты не просрочены", "source": "crm",
                "state": "blocked" if items else "ok", "items": items})
    # табели: если зарегистрированы в CRM — проверка по данным CRM (комплектность и сверка), иначе — ручное подтверждение
    comp = ht.completeness(db, employer_id, month)
    ts_crm = bool(comp["sheets"])
    if ts_crm:
        items = [{"text": f"Табель «{ht.SCHEDULES[s.schedule]}{(' · ' + s.label) if s.label else ''}»: "
                          f"{'есть расхождения' if s.review_status == 'issues' else 'не сверен'}", "case_id": s.case_id}
                 for s in comp["sheets"] if s.review_status != "ok"]
        if comp["missing"]:
            items.append({"text": f"Нет ни в одном табеле: {len(comp['missing'])} из {comp['staff']} работающих в месяце",
                          "missing": [hc.full_name(db.get(hc.HrEmployee, m.employee_id)) for m in comp["missing"][:20]]})
        out.append({"code": "timesheet", "title": "Табели месяца получены, комплектны и сверены", "source": "crm",
                    "state": "blocked" if items else "ok", "total": len(comp["sheets"]), "items": items})
    # этап 3: требования СФР не просрочены (увольнения месяца — в «Дела периода»: дело HR-У относится к месяцу последнего дня)
    from ..core.clock import today as _now
    edge = min(_now(), end - timedelta(days=1))
    sfr = db.scalars(select(HrCase).where(HrCase.employer_id == employer_id, HrCase.kind == "sfr_request", HrCase.status == "open",
                                          HrCase.due_on.is_not(None), HrCase.due_on <= edge, HrCase.step.in_(("collect", "answer", "send")))).all()
    items, hidden = [], 0
    for c in sfr:
        if c.sensitivity == "sick" and not hcs.can_sick(user):
            hidden += 1
            continue
        items.append({"text": f"{c.number} — требование СФР: срок ответа {c.due_on:%d.%m.%Y}, открыт шаг «{(hcs.step_def(c, c.step) or {}).get('title', '')}»",
                      "case_id": c.id})
    if hidden:
        items.append({"text": f"Ещё требований без доступа: {hidden}"})
    out.append({"code": "sfr", "title": "Требования СФР отвечены в срок", "source": "crm", "state": "blocked" if items else "ok", "items": items})
    if month.month == 12:   # декабрь: график отпусков на следующий год утверждён (ст. 123 ТК)
        from . import hr_stage3
        ok = hr_stage3.approved_schedule(db, employer_id, month.year + 1) is not None
        out.append({"code": "vacation_schedule", "title": f"График отпусков на {month.year + 1} год утверждён", "source": "crm",
                    "state": "ok" if ok else "blocked",
                    "items": [] if ok else [{"text": f"Нет утверждённого графика на {month.year + 1} год — раздел «График отпусков»"}]})
    # этап 4: НДФЛ месяца (удержание внесено, уведомление и уплата не просрочены, поздние вычеты пересчитаны) и исполнительные удержания
    items = hr_stage4.period_ndfl_items(db, user, employer_id, month)
    out.append({"code": "ndfl", "title": "НДФЛ месяца: удержание, уведомления и уплата в срок, вычеты учтены", "source": "crm",
                "state": "blocked" if items else "ok", "items": items})
    items = hr_stage4.period_writ_items(db, user, employer_id, month)
    out.append({"code": "deductions", "title": "Удержания по исполнительным документам сверены и перечислены", "source": "crm",
                "state": "blocked" if items else "ok", "items": items})
    # этап 5: кадровые события месяца проведены в ЗУП; ЕФС-1 по событиям отправлены в срок
    from . import hr_stage5
    items = hr_stage5.period_zup_items(db, user, employer_id, month)
    out.append({"code": "zup_events", "title": "Кадровые события месяца проведены в ЗУП", "source": "crm",
                "state": "blocked" if items else "ok", "items": items + hr_stage5.period_zup_info(db, user, employer_id, month)})
    items = hr_stage5.period_efs_items(db, user, employer_id, month)
    out.append({"code": "efs", "title": "ЕФС-1 по кадровым событиям отправлены в срок", "source": "crm",
                "state": "blocked" if items else "ok", "items": items})
    # 4–5. ручные подтверждения
    prev_ok = all(x["state"] == "ok" for x in out)
    for code, title in MANUAL_CHECKS.items():
        if code == "timesheet" and ts_crm:
            continue
        e = _manual_state(db, p, code)
        st = "ok" if e else "manual"
        item = {"code": code, "title": title, "source": "manual", "state": st, "items": []}
        if e:
            item["confirmed"] = {"by": hcs._name(db, e.actor_id, names), "at": e.at, "ext_no": e.ext_no, "ext_date": e.ext_date, "comment": e.comment}
        item["available"] = True if code == "timesheet" else prev_ok and out[-1]["state"] == "ok"
        out.append(item)
    blockers = [x for x in out if x["state"] in ("blocked", "manual")]
    hist = []
    if p is not None:
        hist = [{"action": e.action, "check": e.check_code, "by": hcs._name(db, e.actor_id, names), "at": e.at, "comment": e.comment,
                 "ext_no": e.ext_no, "ext_date": e.ext_date}
                for e in db.scalars(select(HrPeriodEntry).where(HrPeriodEntry.period_id == p.id).order_by(HrPeriodEntry.at.desc(), HrPeriodEntry.id))]
    day = hcs.setting_int(db, employer_id, "period_close_day", "day", month)
    close_due = None
    if day:
        nm = hcs.next_month(month)
        close_due = nm.replace(day=min(day, (hcs.next_month(nm) - nm).days))
    return {"employer_id": employer_id, "month": month, "state": p.state if p else "open", "version": p.version if p else 0,
            "closed_at": p.closed_at if p else None, "closed_by": hcs._name(db, p.closed_by, names) if p else "",
            "close_due": close_due, "checks": out, "can_close": not blockers, "blockers": len(blockers), "history": hist,
            "note": "Проверки — по данным, зарегистрированным в CRM. Официальный расчёт и закрытие месяца — в ЗУП."}


def confirm(db: Session, user, employer_id: str, month: date, code: str, revoke: bool, ext_no: str, ext_date: Optional[date],
            comment: str, idem_key: Optional[str]) -> None:
    if code not in MANUAL_CHECKS:
        raise HTTPException(422, "Неизвестная проверка")
    if idem_key and db.scalar(select(HrPeriodEntry.id).where(HrPeriodEntry.idem_key == idem_key)):
        return
    p = get_period(db, employer_id, month, create=True)
    if p.state == "closed":
        raise HTTPException(409, "Месяц закрыт — сначала откройте его повторно (с причиной)")
    if not revoke:
        if not ext_date:
            raise HTTPException(422, "Укажите дату, на которую подтверждаете")
        if code == "taxes":
            st = checks(db, user, employer_id, month)
            if any(x["state"] != "ok" for x in st["checks"] if x["code"] in ("absences", "sheets", "cases", "timesheet")):
                raise HTTPException(409, "Пересчёт НДФЛ и взносов подтверждается после проверок 1–4")
    elif not comment.strip():
        raise HTTPException(422, "Укажите причину отзыва подтверждения")
    db.add(HrPeriodEntry(period_id=p.id, action="revoke" if revoke else "confirm", check_code=code, ext_no=(ext_no or "").strip()[:64],
                         ext_date=ext_date, comment=comment.strip(), idem_key=idem_key, actor_id=user.id))
    db.flush()


def close(db: Session, user, employer_id: str, month: date, version: Optional[int], idem_key: Optional[str]) -> HrPeriod:
    if idem_key and db.scalar(select(HrPeriodEntry.id).where(HrPeriodEntry.idem_key == idem_key)):
        return get_period(db, employer_id, month)
    p = get_period(db, employer_id, month, create=True)
    if version and int(version) != int(p.version):
        raise HTTPException(409, "Период уже изменил другой пользователь — обновите страницу")
    if p.state == "closed":
        raise HTTPException(409, "Месяц уже закрыт")
    st = checks(db, user, employer_id, month)
    if not st["can_close"]:
        raise HTTPException(409, "Месяц нельзя закрыть: " + "; ".join(x["title"] for x in st["checks"] if x["state"] in ("blocked", "manual")))
    p.state, p.closed_at, p.closed_by = "closed", datetime.now(timezone.utc), user.id
    p.version += 1
    snap = {x["code"]: x["state"] for x in st["checks"]}
    db.add(HrPeriodEntry(period_id=p.id, action="close", snapshot=snap, idem_key=idem_key, actor_id=user.id))
    db.flush()
    return p


def reopen(db: Session, user, employer_id: str, month: date, version: Optional[int], reason: str) -> HrPeriod:
    p = get_period(db, employer_id, month)
    if p is None or p.state != "closed":
        raise HTTPException(409, "Месяц не закрыт")
    if version and int(version) != int(p.version):
        raise HTTPException(409, "Период уже изменил другой пользователь — обновите страницу")
    if not reason.strip():
        raise HTTPException(422, "Укажите причину повторного открытия")
    p.state = "open"
    p.version += 1
    db.add(HrPeriodEntry(period_id=p.id, action="reopen", comment=reason.strip(), actor_id=user.id))
    db.flush()
    return p


def summary(db: Session, user, month: date) -> list[dict]:
    """Короткая сводка по всем работодателям области — для «Рабочего дня»."""
    from ..models import LegalEntity
    sc = hcs.scope(db, user)
    out = []
    for le in db.scalars(select(LegalEntity).where(LegalEntity.is_employer.is_(True)).order_by(LegalEntity.name)):
        if not hc.in_scope(sc, le.id):
            continue
        st = checks(db, user, le.id, month)
        out.append({"employer_id": le.id, "employer": le.name, "state": st["state"], "blockers": st["blockers"],
                    "close_due": st["close_due"],
                    "items": [i["text"] for x in st["checks"] if x["state"] == "blocked" for i in x["items"]][:5]})
    return out

