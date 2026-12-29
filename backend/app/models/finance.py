"""Раздел «Финансы», вариант Б (docs/finance/02_Архитектура_и_модель_данных.md).

Финансовый домен внутри монолита:
- FinanceObligation — проекция строки обязательства из канонического источника (договор и др.). Не редактор графика:
  сумма и срок меняются только в источнике, проекция пересобирается адаптером.
- FinanceAccount / FinanceBalanceSnapshot — счёт компании группы на существующем BankProfile и подтверждённые остатки.
- FinanceTransaction — банковская операция (draft → posted → reversed; исправление — сторно).
- FinanceAllocation — разнесение операции на обязательство (many-to-many, частичное).

Все деньги — Numeric (Decimal), не Float. Схема аддитивная: только новые таблицы.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, LargeBinary, Numeric, String, Text, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import BYTEA
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from . import JSONType

MONEY = Numeric(18, 2)
RATE = Numeric(18, 8)


def _uuid() -> str:
    return str(uuid.uuid4())


class _Stamp:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class FinanceObligation(_Stamp, Base):
    """Проекция строки обязательства. paid/status не хранятся — вычисляются по подтверждённым разнесениям."""
    __tablename__ = "finance_obligations"
    __table_args__ = (
        UniqueConstraint("source_type", "source_id", "source_line_key", name="uq_fin_obligation_source"),
        CheckConstraint("amount >= 0", name="ck_fin_obligation_amount"),
        CheckConstraint("direction in ('in','out')", name="ck_fin_obligation_direction"),
        Index("ix_fin_obl_deal_forecast", "deal_id", "forecast_on"),
        Index("ix_fin_obl_entity_dir", "legal_entity_id", "direction"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    source_type: Mapped[str] = mapped_column(String(32))                 # contract | calculation | purchase_order | batch | part_request | penalty
    source_id: Mapped[str] = mapped_column(String(36), index=True)
    source_line_key: Mapped[str] = mapped_column(String(128))            # payment:{line_uid|legacy_no}
    source_revision: Mapped[str] = mapped_column(String(64), default="")  # sha256 значимых полей строки источника
    source_line_no: Mapped[Optional[int]] = mapped_column()
    deal_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    contract_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    legal_entity_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    counterparty_kind: Mapped[str] = mapped_column(String(16), default="other")   # client | factory | other
    counterparty_id: Mapped[Optional[str]] = mapped_column(String(36))
    counterparty_name_snapshot: Mapped[str] = mapped_column(String(255), default="")
    superseded_by_id: Mapped[Optional[str]] = mapped_column(ForeignKey("finance_obligations.id"))
    direction: Mapped[str] = mapped_column(String(3))                    # in | out
    nature: Mapped[str] = mapped_column(String(16), default="contractual")   # forecast | contractual | operational | penalty
    title: Mapped[str] = mapped_column(String(255), default="")
    event_code: Mapped[str] = mapped_column(String(32), default="")
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    legal_due_on: Mapped[Optional[date]] = mapped_column(Date, index=True)
    legal_due_text: Mapped[str] = mapped_column(Text, default="")
    event_on: Mapped[Optional[date]] = mapped_column(Date)
    event_is_fact: Mapped[bool] = mapped_column(Boolean, default=False)
    forecast_on: Mapped[Optional[date]] = mapped_column(Date, index=True)
    basis_snapshot: Mapped[dict] = mapped_column(JSONType, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    excluded_reason: Mapped[str] = mapped_column(String(255), default="")
    sync_status: Mapped[str] = mapped_column(String(16), default="ok")  # ok | conflict | orphaned
    synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class FinanceAccount(_Stamp, Base):
    """Финансовый счёт компании группы. Реквизиты — только в BankProfile, здесь их нет."""
    __tablename__ = "finance_accounts"
    __table_args__ = (
        # один активный финансовый счёт на банковский профиль
        Index("uq_fin_account_active_bank", "bank_profile_id", unique=True, postgresql_where=text("status = 'active'")),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    legal_entity_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id"), index=True)
    bank_profile_id: Mapped[str] = mapped_column(ForeignKey("bank_profiles.id"), index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(16), default="active")    # active | archived
    opened_on: Mapped[Optional[date]] = mapped_column(Date)
    archived_on: Mapped[Optional[date]] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[Optional[str]] = mapped_column(String(36))


class FinanceBalanceSnapshot(Base):
    """Подтверждённый остаток на момент as_of. Не перезаписывается: исправление — новый снимок."""
    __tablename__ = "finance_balance_snapshots"
    __table_args__ = (Index("ix_fin_snapshot_account_asof", "account_id", "as_of"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    account_id: Mapped[str] = mapped_column(ForeignKey("finance_accounts.id"))
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    source: Mapped[str] = mapped_column(String(32), default="manual")     # manual | statement_import | migration
    external_ref: Mapped[str] = mapped_column(String(255), default="")
    attachment_id: Mapped[Optional[str]] = mapped_column(String(36))
    note: Mapped[str] = mapped_column(Text, default="")
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    confirmed_by: Mapped[Optional[str]] = mapped_column(String(36))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FinanceTransaction(_Stamp, Base):
    """Банковская операция. posted не меняется и не удаляется; исправление — сторно (новая операция обратного направления)."""
    __tablename__ = "finance_transactions"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_fin_tx_amount"),
        CheckConstraint("direction in ('in','out')", name="ck_fin_tx_direction"),
        CheckConstraint("status in ('draft','needs_reconciliation','posted','reversed')", name="ck_fin_tx_status"),
        Index("ix_fin_tx_account_booked", "account_id", "booked_at"),
        # D-344: номер платёжки не уникален; дубли определяет services/finance/dedup.py
        Index("ix_fin_tx_account_extref", "account_id", "external_ref", postgresql_where=text("external_ref <> ''")),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    account_id: Mapped[Optional[str]] = mapped_column(ForeignKey("finance_accounts.id"))
    direction: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    value_date: Mapped[Optional[date]] = mapped_column(Date)
    counterparty_name: Mapped[str] = mapped_column(String(255), default="")
    counterparty_inn: Mapped[str] = mapped_column(String(12), default="", server_default="", index=True)   # D-262: ИНН другой стороны (из выписки)
    contract_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)   # D-263: договор по ссылке в назначении платежа
    purpose: Mapped[str] = mapped_column(Text, default="")
    external_ref: Mapped[str] = mapped_column(String(128), default="", index=True)
    import_batch_id: Mapped[Optional[str]] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    reversal_of_id: Mapped[Optional[str]] = mapped_column(ForeignKey("finance_transactions.id"))
    reversed_by_id: Mapped[Optional[str]] = mapped_column(String(36))
    origin_type: Mapped[str] = mapped_column(String(24), default="manual")   # manual | bank_import | *_legacy | migration | fx | reversal
    origin_id: Mapped[Optional[str]] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    attachment_id: Mapped[Optional[str]] = mapped_column(String(36))
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[Optional[str]] = mapped_column(String(36))
    posted_by: Mapped[Optional[str]] = mapped_column(String(36))
    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # отзыв непроведённой записи (старая отметка снята, дубль, не платёж) — запись остаётся для истории, из сверки уходит
    withdrawn_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    withdrawn_by: Mapped[Optional[str]] = mapped_column(String(36))
    withdrawn_reason: Mapped[str] = mapped_column(Text, default="")


class FinanceAllocation(Base):
    """Разнесение операции на обязательство. confirmed — только для проведённой операции."""
    __tablename__ = "finance_allocations"
    __table_args__ = (
        CheckConstraint("amount_tx > 0 AND amount_obligation > 0", name="ck_fin_alloc_amount"),
        CheckConstraint("status in ('provisional','confirmed','reversed')", name="ck_fin_alloc_status"),
        Index("ix_fin_alloc_obligation_status", "obligation_id", "status"),
        Index("ix_fin_alloc_tx_status", "transaction_id", "status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    transaction_id: Mapped[str] = mapped_column(ForeignKey("finance_transactions.id"))
    obligation_id: Mapped[str] = mapped_column(ForeignKey("finance_obligations.id"))
    amount_tx: Mapped[Decimal] = mapped_column(MONEY)
    amount_obligation: Mapped[Decimal] = mapped_column(MONEY)
    fx_rate: Mapped[Optional[Decimal]] = mapped_column(RATE)
    fx_on: Mapped[Optional[date]] = mapped_column(Date)
    fx_source: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="provisional")
    allocated_on: Mapped[date] = mapped_column(Date)
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[Optional[str]] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    confirmed_by: Mapped[Optional[str]] = mapped_column(String(36))
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reversed_by: Mapped[Optional[str]] = mapped_column(String(36))
    reversed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reverse_reason: Mapped[str] = mapped_column(Text, default="")


class FinanceImportBatch(_Stamp, Base):
    """Пакет импорта банковской выписки: preview ничего не проводит; confirm создаёт проведённые операции, повтор не дублирует."""
    __tablename__ = "finance_import_batches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    account_id: Mapped[str] = mapped_column(ForeignKey("finance_accounts.id"), index=True)
    file_name: Mapped[str] = mapped_column(String(255), default="")
    file_sha256: Mapped[str] = mapped_column(String(64), index=True)
    mapping: Mapped[dict] = mapped_column(JSONType, default=dict)
    rows: Mapped[list] = mapped_column(JSONType, default=list)        # разобранные строки: {n, status, booked_on, direction, amount, ..., errors}
    rows_total: Mapped[int] = mapped_column(default=0)
    rows_valid: Mapped[int] = mapped_column(default=0)
    rows_duplicates: Mapped[int] = mapped_column(default=0)
    rows_errors: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(16), default="preview")   # preview | confirmed | cancelled
    result: Mapped[dict] = mapped_column(JSONType, default=dict)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), unique=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(36))
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class FinanceFxOperation(_Stamp, Base):
    """Конвертация: две реальные проведённые операции — списание проданной валюты и зачисление купленной (D-025).
    Не выручка и не расход; ноги не разносятся на обязательства; одна нога — не более чем в одной конвертации."""
    __tablename__ = "finance_fx_operations"
    __table_args__ = (
        CheckConstraint("sell_amount > 0 AND buy_amount > 0 AND rate > 0", name="ck_fin_fx_amounts"),
        CheckConstraint("sell_currency <> buy_currency", name="ck_fin_fx_currencies"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    sell_transaction_id: Mapped[str] = mapped_column(ForeignKey("finance_transactions.id"), unique=True)
    buy_transaction_id: Mapped[str] = mapped_column(ForeignKey("finance_transactions.id"), unique=True)
    fee_transaction_id: Mapped[Optional[str]] = mapped_column(ForeignKey("finance_transactions.id"), unique=True)
    sell_account_id: Mapped[str] = mapped_column(ForeignKey("finance_accounts.id"), index=True)
    buy_account_id: Mapped[str] = mapped_column(ForeignKey("finance_accounts.id"), index=True)
    sell_amount: Mapped[Decimal] = mapped_column(MONEY)
    sell_currency: Mapped[str] = mapped_column(String(3))
    buy_amount: Mapped[Decimal] = mapped_column(MONEY)
    buy_currency: Mapped[str] = mapped_column(String(3))
    rate: Mapped[Decimal] = mapped_column(RATE)                       # единиц проданной валюты за 1 единицу купленной
    rate_source: Mapped[str] = mapped_column(String(64), default="")
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    external_ref: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(16), default="posted")  # posted | reversed
    reverse_reason: Mapped[str] = mapped_column(Text, default="")
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    comment: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[Optional[str]] = mapped_column(String(36))


class FinanceRecognitionEvent(_Stamp, Base):
    """Признание выручки/расхода по первичному документу или хозяйственному событию (D-014). Оплата сама по себе его не создаёт.
    Связь с обязательством не означает равенства оплаты и признания."""
    __tablename__ = "finance_recognition_events"
    __table_args__ = (
        UniqueConstraint("source_type", "source_id", name="uq_fin_recognition_source"),
        CheckConstraint("amount > 0", name="ck_fin_recognition_amount"),
        CheckConstraint("kind in ('revenue','expense')", name="ck_fin_recognition_kind"),
        Index("ix_fin_recognition_deal", "deal_id", "kind", "recognized_on"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(8))                          # revenue | expense
    deal_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    obligation_id: Mapped[Optional[str]] = mapped_column(ForeignKey("finance_obligations.id"))
    cost_item_code: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    position_id: Mapped[Optional[str]] = mapped_column(String(36))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    fx_rate: Mapped[Optional[Decimal]] = mapped_column(RATE)              # RUB за единицу валюты; для RUB — пусто
    fx_source: Mapped[str] = mapped_column(String(64), default="")
    fx_on: Mapped[Optional[date]] = mapped_column(Date)
    amount_rub: Mapped[Decimal] = mapped_column(MONEY)
    recognized_on: Mapped[date] = mapped_column(Date)
    basis_type: Mapped[str] = mapped_column(String(32))                    # primary_document | business_event | legacy_business_event
    document_type: Mapped[str] = mapped_column(String(64), default="")
    document_number: Mapped[str] = mapped_column(String(64), default="")
    document_date: Mapped[Optional[date]] = mapped_column(Date)
    attachment_id: Mapped[Optional[str]] = mapped_column(String(36))
    source_type: Mapped[str] = mapped_column(String(32), default="manual")   # manual | planfact (миграция старого факта по статье)
    source_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="posted")        # posted | reversed
    reversal_reason: Mapped[str] = mapped_column(Text, default="")
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), unique=True)
    comment: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[Optional[str]] = mapped_column(String(36))
    reversed_by: Mapped[Optional[str]] = mapped_column(String(36))
    reversed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class FinanceQuestion(_Stamp, Base):
    """Уточнение по финансовой строке (02, раздел 4.10; D-140). Не Task: попадает в «Мои задачи» task-like элементом.
    Ответ сам ничего не исправляет: данные меняются в каноническом источнике его владельцем; отметка «данные исправлены» — только с фактической ссылкой."""
    __tablename__ = "finance_questions"
    __table_args__ = (
        CheckConstraint("status in ('open','answered','verified','rejected','closed')", name="ck_fin_question_status"),
        Index("ix_fin_question_assignee_status", "assignee_id", "status"),
        Index("ix_fin_question_subject", "subject_type", "subject_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    subject_type: Mapped[str] = mapped_column(String(24))                 # obligation | transaction | recognition | account | deal_metric | reconciliation
    subject_id: Mapped[str] = mapped_column(String(64))
    deal_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    question: Mapped[str] = mapped_column(Text)
    context_snapshot: Mapped[dict] = mapped_column(JSONType, default=dict)   # минимальный разрешённый контекст, сформирован сервером
    asked_by: Mapped[Optional[str]] = mapped_column(String(36))
    assignee_id: Mapped[str] = mapped_column(String(36))
    due_on: Mapped[Optional[date]] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="open")
    answer: Mapped[str] = mapped_column(Text, default="")
    answered_by: Mapped[Optional[str]] = mapped_column(String(36))
    answered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(36))
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str] = mapped_column(Text, default="")
    source_updated_by: Mapped[Optional[str]] = mapped_column(String(36))
    source_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    source_update_ref: Mapped[str] = mapped_column(String(255), default="")
    files: Mapped[list] = mapped_column(JSONType, default=list)           # [{id, name, size, uploaded_by, uploaded_at}]
    history: Mapped[list] = mapped_column(JSONType, default=list)         # [{at, by, action, comment}]


class BankConnection(_Stamp, Base):
    """D-266: автоматическая загрузка выписки по счёту из банка (API). D-268: mode auto — исправные строки проводятся сами, спорные — в предпросмотр.
    Секреты приложения (ClientID, секрет, сертификат) — в backend/.env; токен доступа пользователя банка — здесь, зашифрованным."""
    __tablename__ = "bank_connections"
    __table_args__ = (Index("uq_bank_connection_account", "account_id", unique=True),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    account_id: Mapped[str] = mapped_column(ForeignKey("finance_accounts.id"))
    provider: Mapped[str] = mapped_column(String(24))                  # sber_api | alfa_api | demo
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mode: Mapped[str] = mapped_column(String(16), default="preview")   # auto — исправные строки проводятся сами (D-268) | preview — всё в предпросмотр
    token_blob: Mapped[str] = mapped_column(Text, default="")          # зашифрованный refresh-токен (services.mfa.encrypt)
    token_kid: Mapped[str] = mapped_column(String(16), default="")
    token_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    loaded_through: Mapped[Optional[date]] = mapped_column(Date)       # выписка полностью загружена по эту дату включительно
    last_sync_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_ok_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_batch_id: Mapped[Optional[str]] = mapped_column(String(36))
    created_by: Mapped[Optional[str]] = mapped_column(String(36))


class FinPlanVersion(_Stamp, Base):
    """D-284: версия финансового плана на год (план продаж, выручки, поступлений). Утверждённая версия не меняется —
    правка только новой версией с причиной. Суммы плана — в рублях без НДС (поступления — с НДС, как придут деньги);
    валютные планы пересчитаны по бюджетному курсу версии (fx_rates)."""
    __tablename__ = "fin_plan_versions"
    __table_args__ = (CheckConstraint("status in ('draft','approved','archived')", name="ck_fin_plan_status"),
                      Index("ix_fin_plan_year_status", "year", "status"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    year: Mapped[int] = mapped_column()
    title: Mapped[str] = mapped_column(String(255), default="")
    kind: Mapped[str] = mapped_column(String(16), default="budget")           # budget | reforecast
    status: Mapped[str] = mapped_column(String(16), default="draft")
    fx_rates: Mapped[dict] = mapped_column(JSONType, default=dict)             # бюджетный курс: {"USD": "92.5", "CNY": "12.8", ...}
    based_on_id: Mapped[Optional[str]] = mapped_column(String(36))
    reason: Mapped[str] = mapped_column(Text, default="")                      # причина новой версии
    comment: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[Optional[str]] = mapped_column(String(36))
    approved_by: Mapped[Optional[str]] = mapped_column(String(36))
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class FinPlanLine(Base):
    """Строка плана: показатель × бизнес-направление × месяц (опционально — компания группы и менеджер)."""
    __tablename__ = "fin_plan_lines"
    __table_args__ = (
        UniqueConstraint("version_id", "metric", "line", "entity_key", "manager_key", "month", name="uq_fin_plan_line"),
        CheckConstraint("month between 1 and 12", name="ck_fin_plan_month"),
        CheckConstraint("amount >= 0", name="ck_fin_plan_amount"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    version_id: Mapped[str] = mapped_column(ForeignKey("fin_plan_versions.id", ondelete="CASCADE"), index=True)
    metric: Mapped[str] = mapped_column(String(16))                            # contracting | revenue | receipts
    line: Mapped[str] = mapped_column(String(16))                              # gsho | parts | service
    entity_key: Mapped[str] = mapped_column(String(36), default="")            # id компании группы или "" — все
    manager_key: Mapped[str] = mapped_column(String(36), default="")           # id менеджера или "" — направление целиком
    month: Mapped[int] = mapped_column()
    amount: Mapped[Decimal] = mapped_column(MONEY)                             # рубли


class FinPlanExplanation(_Stamp, Base):
    """D-286: объяснение отклонения факта от плана за месяц по показателю и направлению («блок ответов»).
    Запрос создаётся сам после закрытия месяца, если отклонение больше порога; ответственный объясняет до 5-го числа, ЗГД принимает или возвращает."""
    __tablename__ = "fin_plan_explanations"
    __table_args__ = (UniqueConstraint("year", "month", "metric", "line", name="uq_fin_plan_expl"),
                      CheckConstraint("status in ('requested','answered','accepted','returned')", name="ck_fin_plan_expl_status"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    year: Mapped[int] = mapped_column()
    month: Mapped[int] = mapped_column()
    metric: Mapped[str] = mapped_column(String(16))
    line: Mapped[str] = mapped_column(String(16))
    plan: Mapped[Decimal] = mapped_column(MONEY)
    fact: Mapped[Decimal] = mapped_column(MONEY)
    factors: Mapped[dict] = mapped_column(JSONType, default=dict)            # автоматическая часть: {"shift": сумма сдвинутых доставок, ...}
    responsible_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    due_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="requested")
    reason_code: Mapped[str] = mapped_column(String(16), default="")         # volume | price | fx | shift | lost | other
    comment: Mapped[str] = mapped_column(Text, default="")
    expected_on: Mapped[Optional[date]] = mapped_column(Date)
    expected_amount: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    measure: Mapped[str] = mapped_column(Text, default="")
    answered_by: Mapped[Optional[str]] = mapped_column(String(36))
    answered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(36))
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str] = mapped_column(Text, default="")


class FinBudgetItem(Base):
    """D-287: статья бюджета (БДР) — постоянные и прочие расходы. Справочник ведут ФД и ЗГД."""
    __tablename__ = "fin_budget_items"
    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16), default="opex")          # opex — постоянные расходы | other — прочие (не в операционной прибыли)
    sort: Mapped[int] = mapped_column(default=100)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class FinTxBudget(Base):
    """Статья бюджета банковской операции-расхода (без разнесения на обязательства). Операция не меняется."""
    __tablename__ = "fin_tx_budget"
    transaction_id: Mapped[str] = mapped_column(ForeignKey("finance_transactions.id", ondelete="CASCADE"), primary_key=True)
    item_code: Mapped[str] = mapped_column(ForeignKey("fin_budget_items.code"), index=True)
    auto: Mapped[bool] = mapped_column(Boolean, default=False)
    assigned_by: Mapped[Optional[str]] = mapped_column(String(36))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FinBudgetRule(Base):
    """Запомненная статья для контрагента (ИНН, иначе название) — подставляется новым операциям сама."""
    __tablename__ = "fin_budget_rules"
    cp_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    item_code: Mapped[str] = mapped_column(ForeignKey("fin_budget_items.code"))
    created_by: Mapped[Optional[str]] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FinanceTxCategory(Base):
    """D-347: статья операции, указанная человеком (кроме статей бюджета — они в fin_tx_budget)."""
    __tablename__ = "finance_tx_categories"
    transaction_id: Mapped[str] = mapped_column(ForeignKey("finance_transactions.id", ondelete="CASCADE"), primary_key=True)
    code: Mapped[str] = mapped_column(String(24), index=True)
    assigned_by: Mapped[Optional[str]] = mapped_column(String(36))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FinanceCategoryRule(Base):
    """D-347: статья для всех операций контрагента в этом направлении."""
    __tablename__ = "finance_category_rules"
    cp_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    direction: Mapped[str] = mapped_column(String(3), primary_key=True)
    code: Mapped[str] = mapped_column(String(24))
    created_by: Mapped[Optional[str]] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FinanceView(Base):
    """D-347: сохранённый набор фильтров «Операций» — личный."""
    __tablename__ = "finance_views"
    __table_args__ = (UniqueConstraint("user_id", "title", name="uq_finance_views_user_title"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(80))
    query: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FinanceReportRun(Base):
    """Список адресатов на дату выпуска зафиксирован, даже если получателей не было."""
    __tablename__ = "finance_report_runs"
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)


class FinanceReportIssue(Base):
    """Личный снимок полного пакета. При запросе списка не загружаем сами файлы."""
    __tablename__ = "finance_report_issues"
    __table_args__ = (
        UniqueConstraint("user_id", "period_kind", "date_from", name="uq_finance_report_issue"),
        CheckConstraint("period_kind IN ('month','quarter') AND date_from <= date_to"),
        CheckConstraint("status IN ('pending','failed','ready')"),
        CheckConstraint("(status='ready' AND generated_at IS NOT NULL AND xlsx IS NOT NULL AND pdf IS NOT NULL) OR "
                        "(status<>'ready' AND generated_at IS NULL AND xlsx IS NULL AND pdf IS NULL AND read_at IS NULL)"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    period_kind: Mapped[str] = mapped_column(String(8))
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(8), server_default="pending")
    attempts: Mapped[int] = mapped_column(server_default="0")
    last_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[Optional[str]] = mapped_column(String(64))
    warnings: Mapped[list[str]] = mapped_column(JSONType, server_default="[]")
    xlsx: Mapped[Optional[bytes]] = mapped_column(BYTEA().with_variant(LargeBinary(), "sqlite"), deferred=True)
    pdf: Mapped[Optional[bytes]] = mapped_column(BYTEA().with_variant(LargeBinary(), "sqlite"), deferred=True)
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class EntityDocument(Base):
    """D-293: документ компании группы — учредительные, регистрационные, лицензии, дилерские сертификаты, свидетельства.
    История: новая редакция документа того же вида заменяет прежнюю (prev_id), прежняя остаётся в истории и доступна."""
    __tablename__ = "entity_documents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    entity_id: Mapped[str] = mapped_column(ForeignKey("legal_entities.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(255), default="")
    number: Mapped[str] = mapped_column(String(128), default="")
    issuer: Mapped[str] = mapped_column(String(255), default="")
    issued_on: Mapped[Optional[date]] = mapped_column(Date)
    valid_until: Mapped[Optional[date]] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="current")       # current | replaced | removed
    prev_id: Mapped[Optional[str]] = mapped_column(String(36))
    file_name: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(1024))
    size: Mapped[int] = mapped_column(default=0)
    comment: Mapped[str] = mapped_column(Text, default="")
    expiry_notified_on: Mapped[Optional[date]] = mapped_column(Date)
    uploaded_by: Mapped[Optional[str]] = mapped_column(String(36))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
