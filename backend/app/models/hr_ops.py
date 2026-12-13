"""«Персонал», этап 1 расширения (кадровый и расчётный участок): дела, отсутствия, ведомости, расчётный период.

Принципы (docs/hr-payroll-stage1.md):
- сотрудник, трудовые отношения, приказы, задачи и платёжные обязательства — существующие сущности; здесь только ссылки;
- история дела и действия по периоду — только добавление (триггер); ошибочное действие отменяется новым действием с причиной;
- официальный расчёт — в ЗУП: в CRM регистрируется внешний номер, дата, автор и способ подтверждения;
- version — защита от одновременной правки (lost update): запрос со старой версией получает 409;
- idem_key — повторный клик или повтор запроса не создаёт дубль.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from . import JSONType


def _uuid() -> str:
    return str(uuid.uuid4())


class HrAbsence(Base):
    """Отсутствие сотрудника: отпуск, больничный, командировка, другое. Не удаляется — отменяется (status=cancelled) с причиной.
    Номер больничного листа — только в зашифрованном ext_no_enc; диагноз не хранится вовсе."""
    __tablename__ = "hr_absences"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    employment_id: Mapped[str] = mapped_column(ForeignKey("hr_employments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))                          # vacation | sick | trip | other
    date_from: Mapped[date] = mapped_column(Date, index=True)
    date_to: Mapped[Optional[date]] = mapped_column(Date)                  # больничный: пусто, пока лист не закрыт
    status: Mapped[str] = mapped_column(String(16), default="planned")    # planned | confirmed | cancelled
    by_schedule: Mapped[bool] = mapped_column(Boolean, default=True)       # по утверждённому графику отпусков
    ext_no_enc: Mapped[str] = mapped_column(Text, default="")              # номер ЭЛН (зашифрован)
    kid: Mapped[str] = mapped_column(String(16), default="")
    zup_posted_on: Mapped[Optional[date]] = mapped_column(Date)            # проведено в ЗУП (дата документа)
    zup_doc_no: Mapped[str] = mapped_column(String(64), default="")
    zup_confirm: Mapped[str] = mapped_column(String(16), default="")      # manual | integration
    case_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class HrPayrollSheet(Base):
    """Ведомость (аванс, зарплата, премия, отпускные, больничные). Рассчитана во внешней системе (ЗУП) — здесь регистрация:
    внешний номер, число сотрудников, сумма (зашифрована) и три независимых статуса: проверка, передача на выплату, выплата."""
    __tablename__ = "hr_payroll_sheets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    period: Mapped[date] = mapped_column(Date, index=True)                 # первое число расчётного месяца
    kind: Mapped[str] = mapped_column(String(16))                          # advance | salary | bonus | vacation | sick
    ext_no: Mapped[str] = mapped_column(String(64), default="")
    ext_date: Mapped[Optional[date]] = mapped_column(Date)
    headcount: Mapped[Optional[int]] = mapped_column(Integer)
    amount_enc: Mapped[str] = mapped_column(Text, default="")
    kid: Mapped[str] = mapped_column(String(16), default="")
    pay_due: Mapped[Optional[date]] = mapped_column(Date)
    review_status: Mapped[str] = mapped_column(String(16), default="pending")    # pending | ok | issues
    handover_status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | done
    handover_to: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    handover_on: Mapped[Optional[date]] = mapped_column(Date)
    paid_status: Mapped[str] = mapped_column(String(16), default="pending")      # pending | confirmed
    paid_on: Mapped[Optional[date]] = mapped_column(Date)
    paid_confirm: Mapped[str] = mapped_column(String(16), default="")            # manual | integration
    finance_obligation_id: Mapped[Optional[str]] = mapped_column(String(36))
    case_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class HrCase(Base):
    """Дело расчётного участка: маршрут по версионированному шаблону (services/hr_cases.TEMPLATES).
    Номер нейтральный (HR-О — любое отсутствие, HR-В — ведомость): по номеру нельзя понять, что это больничный."""
    __tablename__ = "hr_cases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)              # vacation | sick | payroll_sheet
    template_version: Mapped[int] = mapped_column(Integer, default=1)
    sensitivity: Mapped[str] = mapped_column(String(16), default="normal")  # normal | sick
    employee_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    employment_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_employments.id"))
    absence_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_absences.id"))
    sheet_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_payroll_sheets.id"))
    period: Mapped[Optional[date]] = mapped_column(Date, index=True)      # расчётный месяц, к которому относится дело
    step: Mapped[str] = mapped_column(String(32), default="")              # текущий шаг (пусто — маршрут пройден)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)   # open | done | cancelled
    due_on: Mapped[Optional[date]] = mapped_column(Date, index=True)
    first_due_on: Mapped[Optional[date]] = mapped_column(Date)
    deferred_to: Mapped[Optional[date]] = mapped_column(Date)             # осознанно перенесено на следующий период (с причиной)
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), index=True)
    watcher_ids: Mapped[list[str]] = mapped_column(JSONType, default=list)
    priority: Mapped[str] = mapped_column(String(16), default="medium")
    version: Mapped[int] = mapped_column(Integer, default=1)
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class HrCaseEntry(Base):
    """История дела — только добавление (триггер). confirm: crm — по данным CRM, manual — подтверждено вручную
    (дата, автор, внешний номер или файл), integration — реальной интеграцией."""
    __tablename__ = "hr_case_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    action: Mapped[str] = mapped_column(String(24))      # create | step | skip | due | defer | assign | link | file | cancel | reopen | comment
    step: Mapped[str] = mapped_column(String(32), default="")
    confirm: Mapped[str] = mapped_column(String(16), default="")
    ext_no: Mapped[str] = mapped_column(String(64), default="")
    ext_date: Mapped[Optional[date]] = mapped_column(Date)
    data: Mapped[dict] = mapped_column(JSONType, default=dict)     # без защищённых значений: только названия полей и ссылки
    comment: Mapped[str] = mapped_column(Text, default="")
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    actor_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrCaseLink(Base):
    """Связь дела с существующим объектом CRM: приказ Канцелярии, кадровое событие, задача, платёжное обязательство."""
    __tablename__ = "hr_case_links"
    __table_args__ = (UniqueConstraint("case_id", "kind", "target_id", name="uq_hr_case_links"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))        # office_doc | hr_event | work_task | finance_obligation
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrCaseFile(Base):
    """Файл дела (заявление, подтверждение выплаты, скан). Зашифрован, как сканы «Персонала»; не удаляется — снимается (archived)."""
    __tablename__ = "hr_case_files"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    step: Mapped[str] = mapped_column(String(32), default="")
    file_name: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(128), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    storage_path: Mapped[str] = mapped_column(Text, default="")
    kid: Mapped[str] = mapped_column(String(16), default="")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    uploaded_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrPeriod(Base):
    """Расчётный период работодателя: один на месяц. Закрытие и повторное открытие — действия в hr_period_entries."""
    __tablename__ = "hr_periods"
    __table_args__ = (UniqueConstraint("employer_id", "month", name="uq_hr_periods_employer_month"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    month: Mapped[date] = mapped_column(Date)            # первое число месяца
    state: Mapped[str] = mapped_column(String(16), default="open")   # open | closed
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrPeriodEntry(Base):
    """Действия по периоду — только добавление: ручное подтверждение проверки (confirm / revoke), закрытие со снимком проверок, повторное открытие."""
    __tablename__ = "hr_period_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    period_id: Mapped[str] = mapped_column(ForeignKey("hr_periods.id"), index=True)
    action: Mapped[str] = mapped_column(String(16))      # confirm | revoke | close | reopen
    check_code: Mapped[str] = mapped_column(String(32), default="")
    ext_no: Mapped[str] = mapped_column(String(64), default="")
    ext_date: Mapped[Optional[date]] = mapped_column(Date)
    snapshot: Mapped[dict] = mapped_column(JSONType, default=dict)
    comment: Mapped[str] = mapped_column(Text, default="")
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    actor_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrSetting(Base):
    """Настройки сроков расчётного участка — версии по работодателю и дате действия, с источником и датой проверки.
    Новая версия закрывает прежнюю днём раньше; прошлые периоды считаются по своей версии. Значения не зашиты в код."""
    __tablename__ = "hr_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    employer_id: Mapped[Optional[str]] = mapped_column(ForeignKey("legal_entities.id"), index=True)   # пусто — для всех работодателей
    key: Mapped[str] = mapped_column(String(48), index=True)
    value: Mapped[dict] = mapped_column(JSONType, default=dict)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[Optional[date]] = mapped_column(Date)
    source: Mapped[str] = mapped_column(Text, default="")
    checked_on: Mapped[Optional[date]] = mapped_column(Date)
    comment: Mapped[str] = mapped_column(Text, default="")
    changed_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrVacationBalance(Base):
    """Остаток отпуска — из ЗУП, внесён вручную с датой, на которую он посчитан. Только добавление: последняя запись — действующая."""
    __tablename__ = "hr_vacation_balances"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    employment_id: Mapped[str] = mapped_column(ForeignKey("hr_employments.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    days: Mapped[float] = mapped_column(Numeric(7, 2, asdecimal=False))
    as_of: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(16), default="manual")    # manual | integration
    comment: Mapped[str] = mapped_column(Text, default="")
    recorded_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------------------ этап 2: командировки, авансовые отчёты, табели

class HrTrip(Base):
    """Командировка: даты — в отсутствии (hr_absences, kind=trip), здесь — направление, цель, согласование и подотчёт.
    Суммы (подотчёт, суточные) зашифрованы; выплата подотчёта — обязательство в существующих Финансах (source_type=hr_trip)."""
    __tablename__ = "hr_trips"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    absence_id: Mapped[str] = mapped_column(ForeignKey("hr_absences.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    destination: Mapped[str] = mapped_column(String(255), default="")
    purpose: Mapped[str] = mapped_column(Text, default="")
    approver_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))      # руководитель подразделения или ЗГД
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    advance_enc: Mapped[str] = mapped_column(Text, default="")                     # подотчётная сумма («kid:шифротекст»)
    per_diem_enc: Mapped[str] = mapped_column(Text, default="")                    # суточные (ставка из настройки × дни)
    advance_on: Mapped[Optional[date]] = mapped_column(Date)                       # плановая дата выдачи подотчёта
    finance_obligation_id: Mapped[Optional[str]] = mapped_column(String(36))
    returned_on: Mapped[Optional[date]] = mapped_column(Date)                      # фактический день возвращения
    report_case_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrAdvanceReport(Base):
    """Авансовый отчёт подотчётного лица: основание (командировка или другое), ожидаемые документы, итог к возврату/доплате.
    Отчёт регистрируется во внешней учётной системе — в CRM только номер, дата и способ подтверждения. Суммы зашифрованы."""
    __tablename__ = "hr_advance_reports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    trip_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_trips.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    basis: Mapped[str] = mapped_column(Text, default="")                           # без командировки: на что выдан подотчёт
    issued_enc: Mapped[str] = mapped_column(Text, default="")                      # выдано под отчёт
    spent_enc: Mapped[str] = mapped_column(Text, default="")                       # подтверждено документами
    result: Mapped[str] = mapped_column(String(16), default="")                    # refund | extra | zero (после проверки)
    returned_on: Mapped[Optional[date]] = mapped_column(Date)                      # от этой даты считается срок отчёта
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrAdvanceDoc(Base):
    """Ожидаемый документ авансового отчёта (билет, посадочный, чек, проживание…). Изменения состояния пишутся в историю дела."""
    __tablename__ = "hr_advance_docs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    report_id: Mapped[str] = mapped_column(ForeignKey("hr_advance_reports.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="other")                # ticket | boarding | receipt | hotel | other
    title: Mapped[str] = mapped_column(String(255), default="")
    state: Mapped[str] = mapped_column(String(16), default="expected")            # expected | received | ok | issues | dropped
    remark: Mapped[str] = mapped_column(Text, default="")
    amount_enc: Mapped[str] = mapped_column(Text, default="")
    received_on: Mapped[Optional[date]] = mapped_column(Date)
    file_id: Mapped[Optional[str]] = mapped_column(String(36))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrTimesheet(Base):
    """Табель за месяц по работодателю и порядку работы (вахта, сменный, оклад). Файлы — версии в hr_case_files (шаг receive):
    тот же файл повторно не принимается (sha256). Отправитель выбирается при регистрации, а не прошит в коде."""
    __tablename__ = "hr_timesheets"
    __table_args__ = (UniqueConstraint("employer_id", "period", "schedule", "label", name="uq_hr_timesheets"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    period: Mapped[date] = mapped_column(Date, index=True)
    schedule: Mapped[str] = mapped_column(String(16))                              # rotation | shift | salary
    label: Mapped[str] = mapped_column(String(128), default="")                    # участок / вахта (несколько табелей за месяц)
    sender_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    employment_ids: Mapped[list[str]] = mapped_column(JSONType, default=list)
    files_count: Mapped[int] = mapped_column(Integer, default=0)
    review_status: Mapped[str] = mapped_column(String(16), default="pending")      # pending | ok | issues
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------------------ этап 3: график отпусков, увольнение, требования СФР

class HrVacationSchedule(Base):
    """Версия графика отпусков работодателя на год. Утверждённая версия не меняется: изменение — новая версия (parent_id)
    с причиной и автором, своим приказом «о внесении изменений» и ознакомлением тех, кого изменение касается.
    Маршрут версии — дело HR-Г (сбор пожеланий → проект → согласование → приказ → ознакомление)."""
    __tablename__ = "hr_vacation_schedules"
    __table_args__ = (UniqueConstraint("employer_id", "year", "version_no", name="uq_hr_vacation_schedules"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    year: Mapped[int] = mapped_column(Integer, index=True)
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_vacation_schedules.id"))
    status: Mapped[str] = mapped_column(String(16), default="draft")        # draft | approved | superseded | cancelled
    reason: Mapped[str] = mapped_column(Text, default="")                    # причина новой версии
    exclusions: Mapped[dict] = mapped_column(JSONType, default=dict)         # {employment_id: причина, почему не в графике}
    office_doc_id: Mapped[Optional[str]] = mapped_column(ForeignKey("office_docs.id"))
    approved_on: Mapped[Optional[date]] = mapped_column(Date)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrVacationPlanItem(Base):
    """Часть отпуска сотрудника в версии графика: пожелание сотрудника и плановые даты, согласование руководителем
    (из оргструктуры или ЗГД), ознакомление с утверждённым графиком (в CRM — по листу ознакомления Канцелярии, иначе вручную)."""
    __tablename__ = "hr_vacation_plan_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    schedule_id: Mapped[str] = mapped_column(ForeignKey("hr_vacation_schedules.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    employment_id: Mapped[str] = mapped_column(ForeignKey("hr_employments.id"), index=True)
    wish_from: Mapped[Optional[date]] = mapped_column(Date)
    wish_to: Mapped[Optional[date]] = mapped_column(Date)
    wish_note: Mapped[str] = mapped_column(Text, default="")
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    days: Mapped[int] = mapped_column(Integer, default=0)                   # календарных дней без нерабочих праздничных (ст. 120 ТК)
    note: Mapped[str] = mapped_column(Text, default="")
    origin_id: Mapped[Optional[str]] = mapped_column(String(36))            # та же часть в прежней версии графика
    approver_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    approve_confirm: Mapped[str] = mapped_column(String(16), default="")    # crm | manual
    reject_comment: Mapped[str] = mapped_column(Text, default="")
    ack_on: Mapped[Optional[date]] = mapped_column(Date)
    ack_confirm: Mapped[str] = mapped_column(String(16), default="")        # crm | manual
    ack_ref: Mapped[str] = mapped_column(String(64), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrTermination(Base):
    """Увольнение: дело HR-У на основе кадрового события terminate (событие не меняется — здесь только ссылка).
    Остаток отпуска к компенсации — из ЗУП, вручную; сумма окончательного расчёта — зашифрована (право «Оплата труда»),
    выплата — обязательство в Финансах (source_type=hr_termination)."""
    __tablename__ = "hr_terminations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("hr_employee_events.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    employment_id: Mapped[str] = mapped_column(ForeignKey("hr_employments.id"), index=True)
    last_day: Mapped[date] = mapped_column(Date, index=True)
    comp_days: Mapped[Optional[float]] = mapped_column(Numeric(6, 2))
    comp_as_of: Mapped[Optional[date]] = mapped_column(Date)
    order_signed_on: Mapped[Optional[date]] = mapped_column(Date)
    amount_enc: Mapped[str] = mapped_column(Text, default="")
    paid_on: Mapped[Optional[date]] = mapped_column(Date)
    book_kind: Mapped[str] = mapped_column(String(16), default="")         # paper | std | both
    book_on: Mapped[Optional[date]] = mapped_column(Date)
    finance_obligation_id: Mapped[Optional[str]] = mapped_column(String(36))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrSfrRequest(Base):
    """Требование СФР: вид, реквизиты, срок ответа (по настройке вида), перечень запрошенного, ответ и квитанция.
    «Ответ готов», «отправлено» и «принято» — разные статусы; отправку и приём подтверждает человек (интеграции нет)."""
    __tablename__ = "hr_sfr_requests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))                            # docs | efs_fix | sick | other
    req_no: Mapped[str] = mapped_column(String(64))
    req_date: Mapped[date] = mapped_column(Date)
    channel: Mapped[str] = mapped_column(String(16))                         # tks | mail | personal
    posted_on: Mapped[Optional[date]] = mapped_column(Date)                  # заказное письмо: дата отправки
    received_on: Mapped[date] = mapped_column(Date)
    subject: Mapped[str] = mapped_column(Text, default="")
    employee_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_employees.id"))
    notice_on: Mapped[Optional[date]] = mapped_column(Date)                  # уведомление о невозможности ответить в срок
    extended_to: Mapped[Optional[date]] = mapped_column(Date)                # новый срок, установленный СФР
    answer_status: Mapped[str] = mapped_column(String(16), default="none")  # none | ready | sent | accepted | rejected
    sent_on: Mapped[Optional[date]] = mapped_column(Date)
    send_method: Mapped[str] = mapped_column(String(16), default="")
    receipt_no: Mapped[str] = mapped_column(String(64), default="")
    receipt_on: Mapped[Optional[date]] = mapped_column(Date)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrSfrItem(Base):
    """Позиция требования СФР: что запрошено, кто готовит, готово ли (файл из дела) или не требуется с причиной."""
    __tablename__ = "hr_sfr_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    request_id: Mapped[str] = mapped_column(ForeignKey("hr_sfr_requests.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    state: Mapped[str] = mapped_column(String(16), default="expected")     # expected | ready | dropped
    remark: Mapped[str] = mapped_column(Text, default="")
    file_id: Mapped[Optional[str]] = mapped_column(String(36))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------------------ этап 4: ведомости, НДФЛ, исполнительные документы (docs/hr-payroll-stage4.md)

class HrSheetMember(Base):
    """Состав ведомости — только кто в неё включён (без сумм): нужен для поиска дублей и сверки с отпусками и больничными."""
    __tablename__ = "hr_sheet_members"
    __table_args__ = (UniqueConstraint("sheet_id", "employment_id", name="uq_hr_sheet_member"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    sheet_id: Mapped[str] = mapped_column(ForeignKey("hr_payroll_sheets.id"), index=True)
    employment_id: Mapped[str] = mapped_column(ForeignKey("hr_employments.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrNdflPeriod(Base):
    """НДФЛ за половину месяца (1–22 и 23 – конец): удержано по ЗУП → уведомление → уплата ЕНП.
    Сам налог считает ЗУП; здесь — номер и дата документа ЗУП, сумма (зашифрована), сроки и подтверждения."""
    __tablename__ = "hr_ndfl_periods"
    __table_args__ = (UniqueConstraint("employer_id", "period", "half", name="uq_hr_ndfl_period"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("hr_cases.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    period: Mapped[date] = mapped_column(Date, index=True)                   # первое число месяца
    half: Mapped[int] = mapped_column(Integer)                               # 1: 1–22 число, 2: 23 – конец месяца
    withheld_enc: Mapped[str] = mapped_column(Text, default="")
    kid: Mapped[str] = mapped_column(String(16), default="")
    zup_ref: Mapped[str] = mapped_column(String(64), default="")
    withheld_on: Mapped[Optional[date]] = mapped_column(Date)
    notice_ref: Mapped[str] = mapped_column(String(64), default="")
    notice_on: Mapped[Optional[date]] = mapped_column(Date)
    paid_ref: Mapped[str] = mapped_column(String(64), default="")
    paid_on: Mapped[Optional[date]] = mapped_column(Date)
    finance_obligation_id: Mapped[Optional[str]] = mapped_column(String(36))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrNdflDeduction(Base):
    """Заявление или уведомление ИФНС о вычете. Поздно полученный (с месяца раньше месяца получения) требует пересчёта в ЗУП."""
    __tablename__ = "hr_ndfl_deductions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    employment_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_employments.id"))
    kind: Mapped[str] = mapped_column(String(16))                            # child | property | social | other
    basis: Mapped[str] = mapped_column(String(16))                           # application | ifns_notice
    doc_no: Mapped[str] = mapped_column(String(64), default="")
    doc_date: Mapped[Optional[date]] = mapped_column(Date)
    received_on: Mapped[date] = mapped_column(Date)
    from_month: Mapped[date] = mapped_column(Date)
    recalc_ref: Mapped[str] = mapped_column(String(64), default="")
    recalc_on: Mapped[Optional[date]] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="active")       # active | withdrawn
    comment: Mapped[str] = mapped_column(Text, default="")
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrWrit(Base):
    """Исполнительный документ (право hr_writs). Реквизиты документа, взыскатель, получатель и суммы — только зашифрованными;
    в списках, поиске, уведомлениях, журнале и ИИ-контексте их нет. Удержание считает ЗУП; CRM сверяет и контролирует сроки."""
    __tablename__ = "hr_writs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(24), unique=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    employment_id: Mapped[str] = mapped_column(ForeignKey("hr_employments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))                            # alimony | health | breadwinner | crime | other
    source: Mapped[str] = mapped_column(String(16))                          # bailiff | claimant
    doc_kind: Mapped[str] = mapped_column(String(16))                        # writ | court_order | bailiff_order | notary | other
    received_on: Mapped[date] = mapped_column(Date)
    method: Mapped[str] = mapped_column(String(16))                          # share | fixed | debt
    share_pct: Mapped[Optional[float]] = mapped_column(Numeric(5, 2))
    keep_min: Mapped[bool] = mapped_column(Boolean, default=False)          # сохранять прожиточный минимум (по постановлению)
    data_enc: Mapped[str] = mapped_column(Text, default="")                  # реквизиты, взыскатель, получатель, суммы
    kid: Mapped[str] = mapped_column(String(16), default="")
    zup_ref: Mapped[str] = mapped_column(String(64), default="")
    zup_on: Mapped[Optional[date]] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="active")       # active | ending | ended
    end_reason: Mapped[str] = mapped_column(String(16), default="")         # paid | dismissal | recalled | other
    ended_on: Mapped[Optional[date]] = mapped_column(Date)
    return_due: Mapped[Optional[date]] = mapped_column(Date)
    returned_on: Mapped[Optional[date]] = mapped_column(Date)
    return_ref: Mapped[str] = mapped_column(String(64), default="")
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrWritMonth(Base):
    """Удержание по документу за месяц: доход после НДФЛ, удержано по ЗУП, должно быть по расчёту CRM, перечисление."""
    __tablename__ = "hr_writ_months"
    __table_args__ = (UniqueConstraint("writ_id", "period", name="uq_hr_writ_month"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    writ_id: Mapped[str] = mapped_column(ForeignKey("hr_writs.id"), index=True)
    period: Mapped[date] = mapped_column(Date, index=True)
    paid_on: Mapped[Optional[date]] = mapped_column(Date)                    # дата выплаты дохода
    data_enc: Mapped[str] = mapped_column(Text, default="")                  # доход, удержано, расчёт, получатель
    kid: Mapped[str] = mapped_column(String(16), default="")
    has_diff: Mapped[bool] = mapped_column(Boolean, default=False)
    diff_reason: Mapped[str] = mapped_column(Text, default="")
    over_limit: Mapped[bool] = mapped_column(Boolean, default=False)
    transfer_due: Mapped[Optional[date]] = mapped_column(Date)
    transferred_on: Mapped[Optional[date]] = mapped_column(Date)
    transfer_ref: Mapped[str] = mapped_column(String(64), default="")
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------------------ этап 5: кадровый учёт (ТЗ 6.8)

class HrContract(Base):
    """Трудовой договор или допсоглашение. Условия оплаты — только зашифрованными (право hr_payroll).
    Допсоглашение ссылается на договор (parent_id) и кадровое событие; version_no — номер версии условий (договор — 1).
    case_id пуст у договора, внесённого «как есть» (заключён до CRM) — подтверждено вручную."""
    __tablename__ = "hr_contracts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    case_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_cases.id"), unique=True)
    kind: Mapped[str] = mapped_column(String(16))                            # contract | amendment
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_contracts.id"), index=True)
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    employment_id: Mapped[str] = mapped_column(ForeignKey("hr_employments.id"), index=True)
    event_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_employee_events.id"), index=True)
    number: Mapped[str] = mapped_column(String(64), default="")
    doc_date: Mapped[Optional[date]] = mapped_column(Date)
    effective_from: Mapped[Optional[date]] = mapped_column(Date)
    position_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_positions.id"))
    department_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_departments.id"))
    schedule: Mapped[str] = mapped_column(String(255), default="")
    probation_months: Mapped[Optional[int]] = mapped_column(Integer)
    term: Mapped[str] = mapped_column(String(16), default="indefinite")      # indefinite | fixed
    term_until: Mapped[Optional[date]] = mapped_column(Date)
    changes: Mapped[str] = mapped_column(Text, default="")                  # допсоглашение: что меняется (без сумм)
    pay_enc: Mapped[str] = mapped_column(Text, default="")                   # условия оплаты
    kid: Mapped[str] = mapped_column(String(16), default="")
    employer_signed_on: Mapped[Optional[date]] = mapped_column(Date)
    employee_signed_on: Mapped[Optional[date]] = mapped_column(Date)
    lawyer_task_id: Mapped[Optional[str]] = mapped_column(String(36))
    approver_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16), default="draft")       # draft | signed | cancelled
    source: Mapped[str] = mapped_column(String(16), default="crm")         # crm | existing
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrEventZup(Base):
    """Отметка о проведении кадрового события в ЗУП — только добавление. Исправление — новая отметка с cancels_id.
    Дата события в CRM и дата в ЗУП хранятся раздельно; расхождение показывается, история не переписывается."""
    __tablename__ = "hr_event_zup"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(ForeignKey("hr_employee_events.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    doc_no: Mapped[str] = mapped_column(String(64), default="")
    posted_on: Mapped[Optional[date]] = mapped_column(Date)
    zup_effective_from: Mapped[Optional[date]] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(16), default="manual")      # manual | import
    cancels_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_event_zup.id"))
    comment: Mapped[str] = mapped_column(Text, default="")
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    recorded_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrWorkBook(Base):
    """Трудовая книжка сотрудника у работодателя: форма (бумажная / электронная) и где хранится бумажная.
    Бумажная книжка не создаётся автоматически — только по факту приёма книжки."""
    __tablename__ = "hr_work_books"
    __table_args__ = (UniqueConstraint("employee_id", "employer_id", name="uq_hr_work_book"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    form: Mapped[str] = mapped_column(String(16))                            # paper | electronic
    basis: Mapped[str] = mapped_column(String(16), default="application")  # application | first_job | law
    basis_ref: Mapped[str] = mapped_column(String(128), default="")
    chosen_on: Mapped[Optional[date]] = mapped_column(Date)
    storage: Mapped[str] = mapped_column(String(255), default="")
    responsible_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrWorkBookMove(Base):
    """Движение бумажной книжки — только добавление: принята, выдана, возвращена, передана на хранение, утрачена."""
    __tablename__ = "hr_work_book_moves"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    book_id: Mapped[str] = mapped_column(ForeignKey("hr_work_books.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))                            # received | issued | returned | stored | lost
    on: Mapped[date] = mapped_column(Date)
    ref: Mapped[str] = mapped_column(String(128), default="")
    storage: Mapped[str] = mapped_column(String(255), default="")
    comment: Mapped[str] = mapped_column(Text, default="")
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    recorded_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrWorkBookEntry(Base):
    """Запись в бумажной книжке со ссылкой на кадровое событие и приказ — только добавление (ошибочную отменяет cancels_id)."""
    __tablename__ = "hr_work_book_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    book_id: Mapped[str] = mapped_column(ForeignKey("hr_work_books.id"), index=True)
    event_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_employee_events.id"), index=True)
    office_doc_id: Mapped[Optional[str]] = mapped_column(ForeignKey("office_docs.id"))
    entry_no: Mapped[str] = mapped_column(String(16), default="")
    entry_on: Mapped[date] = mapped_column(Date)
    text: Mapped[str] = mapped_column(Text, default="")
    cancels_id: Mapped[Optional[str]] = mapped_column(ForeignKey("hr_work_book_entries.id"))
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    recorded_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrEfsItem(Base):
    """Сведения о трудовой деятельности (ЕФС-1, подраздел 1.1) по кадровому событию: срок, подготовка, отправка, квитанция.
    «Сформировано» ≠ «отправлено»: отправка подтверждается вручную — дата, автор и номер квитанции или протокола."""
    __tablename__ = "hr_efs_items"
    __table_args__ = (UniqueConstraint("event_id", "purpose", name="uq_hr_efs_event"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(ForeignKey("hr_employee_events.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(16), default="report")      # report | cancel (отменяющая форма)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))                            # hire | transfer | terminate
    due_on: Mapped[Optional[date]] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="todo")        # todo | formed | sent | accepted | rejected | cancelled
    formed_on: Mapped[Optional[date]] = mapped_column(Date)
    sent_on: Mapped[Optional[date]] = mapped_column(Date)
    sent_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    channel: Mapped[str] = mapped_column(String(16), default="")
    receipt_no: Mapped[str] = mapped_column(String(64), default="")
    receipt_on: Mapped[Optional[date]] = mapped_column(Date)
    error: Mapped[str] = mapped_column(Text, default="")
    late_reason: Mapped[str] = mapped_column(Text, default="")
    history: Mapped[list] = mapped_column(JSONType, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HrOrgOrder(Base):
    """Приказ генерального директора по организации (ПВТР, положение об оплате труда, премирование…) — ссылка на документ Канцелярии."""
    __tablename__ = "hr_org_orders"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    employer_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    topic: Mapped[str] = mapped_column(String(24))                           # pvtr | pay_policy | bonus | staffing | other
    office_doc_id: Mapped[str] = mapped_column(ForeignKey("office_docs.id"), unique=True)
    idem_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
