"""Реестр событий изменений (D-181): запись и чтение. Только добавление; значений полей в событиях нет."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..models import ChangeEvent

# Запрет изменения и удаления — тот же текст, что в migrations/053 (dev и стенд создают схему через init_db)
GUARD_SQL = """
CREATE OR REPLACE FUNCTION change_events_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'change_events: только добавление (изменение и удаление запрещены)';
END $$;
DROP TRIGGER IF EXISTS change_events_no_update ON change_events;
CREATE TRIGGER change_events_no_update BEFORE UPDATE OR DELETE ON change_events
    FOR EACH ROW EXECUTE FUNCTION change_events_append_only();
DROP TRIGGER IF EXISTS change_events_no_truncate ON change_events;
CREATE TRIGGER change_events_no_truncate BEFORE TRUNCATE ON change_events
    FOR EACH STATEMENT EXECUTE FUNCTION change_events_append_only();
"""


def ensure_guard(engine) -> None:
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        # init_db может выполняться одновременно в нескольких процессах: замок и проверка «уже есть», иначе
        # параллельный CREATE OR REPLACE FUNCTION падает с «tuple concurrently updated»
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(181181)")
        done = conn.exec_driver_sql("SELECT count(*) FROM pg_trigger WHERE tgname IN ('change_events_no_update', 'change_events_no_truncate')").scalar()
        if done == 2:
            return
        conn.exec_driver_sql(GUARD_SQL)


# Журнал действий audit_log — только вставка. На рабочем сервере защита стоит с первого дня (migrations/001_audit_immutable.sql),
# а dev и тесты её не ставили — правка записи журнала проходила тесты и падала только на рабочей базе (ошибка 593e74cc,
# POST /rework). Тот же триггер, что в migrations/001 (без REVOKE: роли БД в dev и CI другие).
AUDIT_GUARD_SQL = """
CREATE OR REPLACE FUNCTION audit_log_immutable() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only';
END; $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_audit_immutable ON audit_log;
CREATE TRIGGER trg_audit_immutable BEFORE UPDATE OR DELETE ON audit_log FOR EACH ROW EXECUTE FUNCTION audit_log_immutable();
"""


def ensure_audit_guard(engine) -> None:
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(117001)")
        if conn.exec_driver_sql("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_audit_immutable'").scalar():
            return
        conn.exec_driver_sql(AUDIT_GUARD_SQL)


# D-191: события заказ-нарядов — тоже только добавление (тот же текст, что в migrations/060)
WORK_ORDER_GUARD_SQL = """
CREATE OR REPLACE FUNCTION work_order_events_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'work_order_events: только добавление (изменение и удаление запрещены)';
END $$;
DROP TRIGGER IF EXISTS work_order_events_no_update ON work_order_events;
CREATE TRIGGER work_order_events_no_update BEFORE UPDATE OR DELETE ON work_order_events
    FOR EACH ROW EXECUTE FUNCTION work_order_events_append_only();
DROP TRIGGER IF EXISTS work_order_events_no_truncate ON work_order_events;
CREATE TRIGGER work_order_events_no_truncate BEFORE TRUNCATE ON work_order_events
    FOR EACH STATEMENT EXECUTE FUNCTION work_order_events_append_only();
"""


def ensure_work_order_guard(engine) -> None:
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(191191)")
        done = conn.exec_driver_sql("SELECT count(*) FROM pg_trigger WHERE tgname IN ('work_order_events_no_update', 'work_order_events_no_truncate')").scalar()
        if done != 2:
            conn.exec_driver_sql(WORK_ORDER_GUARD_SQL)


HR_EVENTS_GUARD_SQL = """
CREATE OR REPLACE FUNCTION hr_employee_events_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING MESSAGE = TG_TABLE_NAME || ': только добавление (ошибочная запись отменяется записью cancel)';
END $$;
DROP TRIGGER IF EXISTS hr_pay_records_no_update ON hr_pay_records;
CREATE TRIGGER hr_pay_records_no_update BEFORE UPDATE OR DELETE ON hr_pay_records
    FOR EACH ROW EXECUTE FUNCTION hr_employee_events_append_only();
DROP TRIGGER IF EXISTS hr_pay_records_no_truncate ON hr_pay_records;
CREATE TRIGGER hr_pay_records_no_truncate BEFORE TRUNCATE ON hr_pay_records
    FOR EACH STATEMENT EXECUTE FUNCTION hr_employee_events_append_only();
DROP TRIGGER IF EXISTS hr_employee_events_no_update ON hr_employee_events;
CREATE TRIGGER hr_employee_events_no_update BEFORE UPDATE OR DELETE ON hr_employee_events
    FOR EACH ROW EXECUTE FUNCTION hr_employee_events_append_only();
DROP TRIGGER IF EXISTS hr_employee_events_no_truncate ON hr_employee_events;
CREATE TRIGGER hr_employee_events_no_truncate BEFORE TRUNCATE ON hr_employee_events
    FOR EACH STATEMENT EXECUTE FUNCTION hr_employee_events_append_only();
"""


def ensure_hr_events_guard(engine) -> None:
    """D-205: кадровые события — только добавление."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(205205)")
        done = conn.exec_driver_sql("SELECT count(*) FROM pg_trigger WHERE tgname IN ('hr_employee_events_no_update', 'hr_employee_events_no_truncate', 'hr_pay_records_no_update', 'hr_pay_records_no_truncate')").scalar()
        if done != 4:
            conn.exec_driver_sql(HR_EVENTS_GUARD_SQL)


HR_OPS_GUARD_SQL = """
CREATE OR REPLACE FUNCTION hr_ops_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING MESSAGE = TG_TABLE_NAME || ': только добавление (ошибочное действие отменяется новым действием с причиной)';
END $$;
DROP TRIGGER IF EXISTS hr_case_entries_no_update ON hr_case_entries;
CREATE TRIGGER hr_case_entries_no_update BEFORE UPDATE OR DELETE ON hr_case_entries
    FOR EACH ROW EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_case_entries_no_truncate ON hr_case_entries;
CREATE TRIGGER hr_case_entries_no_truncate BEFORE TRUNCATE ON hr_case_entries
    FOR EACH STATEMENT EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_period_entries_no_update ON hr_period_entries;
CREATE TRIGGER hr_period_entries_no_update BEFORE UPDATE OR DELETE ON hr_period_entries
    FOR EACH ROW EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_period_entries_no_truncate ON hr_period_entries;
CREATE TRIGGER hr_period_entries_no_truncate BEFORE TRUNCATE ON hr_period_entries
    FOR EACH STATEMENT EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_vacation_balances_no_update ON hr_vacation_balances;
CREATE TRIGGER hr_vacation_balances_no_update BEFORE UPDATE OR DELETE ON hr_vacation_balances
    FOR EACH ROW EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_vacation_balances_no_truncate ON hr_vacation_balances;
CREATE TRIGGER hr_vacation_balances_no_truncate BEFORE TRUNCATE ON hr_vacation_balances
    FOR EACH STATEMENT EXECUTE FUNCTION hr_ops_append_only();
"""


def ensure_hr_ops_guard(engine) -> None:
    """«Персонал», этап 1: история дел, действия по периоду и остатки отпуска — только добавление."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(118118)")
        done = conn.exec_driver_sql("SELECT count(*) FROM pg_trigger WHERE tgname IN ('hr_case_entries_no_update', 'hr_case_entries_no_truncate', 'hr_period_entries_no_update', 'hr_period_entries_no_truncate', 'hr_vacation_balances_no_update', 'hr_vacation_balances_no_truncate')").scalar()
        if done != 6:
            conn.exec_driver_sql(HR_OPS_GUARD_SQL)


def ensure_ack_guard(engine) -> None:
    """На тестовом стенде применяем ту же защиту, что в миграции 140."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(140140)")
        done = conn.exec_driver_sql("SELECT count(*) FROM pg_trigger WHERE tgrelid = 'office_ack_proofs'::regclass "
                                    "AND tgname IN ('office_ack_readonly', 'office_ack_no_truncate')").scalar()
        if done != 2:
            conn.exec_driver_sql("""
CREATE OR REPLACE FUNCTION office_ack_readonly() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Office acknowledgement proofs are append-only';
END;
$$;
DROP TRIGGER IF EXISTS office_ack_readonly ON office_ack_proofs;
CREATE TRIGGER office_ack_readonly BEFORE DELETE OR UPDATE ON office_ack_proofs
    FOR EACH ROW EXECUTE FUNCTION office_ack_readonly();
DROP TRIGGER IF EXISTS office_ack_no_truncate ON office_ack_proofs;
CREATE TRIGGER office_ack_no_truncate BEFORE TRUNCATE ON office_ack_proofs
    FOR EACH STATEMENT EXECUTE FUNCTION office_ack_readonly();
""")


def record(db: Session, entity: str, entity_id: str, action: str, actor_id: Optional[str] = None,
           deal_id: Optional[str] = None) -> None:
    """Добавить событие в текущую транзакцию: откат транзакции откатывает и событие."""
    db.add(ChangeEvent(entity=entity[:64], entity_id=str(entity_id)[:128], action=action[:32], actor_id=actor_id, deal_id=deal_id))


def settled(db: Session, after: int = 0, limit: int = 500, entity: str = "") -> tuple[list[ChangeEvent], int]:
    """События с seq > after только из завершённых транзакций (xid ниже горизонта всех незавершённых).

    Возвращает события и курсор для следующего запроса. Курсор не перескакивает через незавершённые транзакции:
    если транзакция с меньшим seq ещё идёт, чтение останавливается перед ней."""
    horizon = db.execute(text("SELECT (pg_snapshot_xmin(pg_current_snapshot())::text)::bigint")).scalar_one()
    rows = db.scalars(select(ChangeEvent).where(ChangeEvent.seq > after).order_by(ChangeEvent.seq).limit(max(1, min(limit, 2000)) + 1)).all()
    out: list[ChangeEvent] = []
    cursor = after
    for ev in rows[:limit]:
        if ev.xid >= horizon:     # транзакция ещё могла не завершиться — дальше не читаем
            break
        cursor = ev.seq
        if not entity or ev.entity == entity:
            out.append(ev)
    return out, cursor
