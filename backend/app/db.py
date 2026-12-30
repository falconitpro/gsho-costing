from __future__ import annotations

import logging
from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .core.config import get_settings

log = logging.getLogger("gsho.db")


class Base(DeclarativeBase):
    pass


_settings = get_settings()
# Пул: 10 постоянных + 20 сверх (было 5 + 10 по умолчанию) — запросы к внешним сервисам (реестр, ИИ) идут секунды и держат
# соединение; при нехватке — отказ через 15 с, а не 30 (инцидент 04.12.2026). Postgres по умолчанию держит 100 соединений.
_pool = {"pool_size": 10, "max_overflow": 20, "pool_timeout": 15} if _settings.database_url.startswith("postgresql") else {}
engine = create_engine(_settings.database_url, pool_pre_ping=True, future=True, **_pool)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

from .core import money_json as _money_json  # noqa: E402,F401 — D-145: суммы в JSON-полях без «хвостов» двоичной дроби


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Создание схемы (dev и тестовый стенд): новые таблицы — create_all, новые столбцы существующих таблиц —
    ALTER TABLE … ADD COLUMN (без удаления и изменения типов). На рабочем сервере init_db не вызывается: схема меняется только
    новыми SQL-файлами backend/migrations (deploy/production/update.sh), сверка — python -m scripts.schema_check."""
    from . import models  # noqa: F401
    sync_enums()
    Base.metadata.create_all(engine)
    add_missing_columns()
    from sqlalchemy.dialects.postgresql import insert
    from .models import OfficeDocType
    # Те же начальные виды, что в 149_work_documents.sql; не меняем настройки пользователя.
    types = [
        ('work-1','СЗ','Служебная записка','Записки','memo','СЗ',1,["recipient"]),
        ('work-2','ДЗ','Докладная записка','Записки','memo','СЗ',2,["recipient"]),
        ('work-3','ОЗ','Объяснительная записка','Записки','memo','СЗ',3,["recipient"]),
        ('work-4','ЗЗ','Заявка на закупку','Заявки','internal','ВН',4,[]),
        ('work-5','ЗО','Заявка на оплату','Заявки','internal','ВН',5,["amount"]),
        ('work-6','ЗК','Заявка на командировку','Заявки','internal','ВН',6,[]),
        ('work-7','ЗР','Заявка на дополнительные расходы','Заявки','internal','ВН',7,["amount"]),
        ('work-8','КУ','Согласование коммерческих условий','Коммерческие','internal','ВН',8,[]),
        ('work-9','ТР','Техническое решение','Технические','internal','ВН',9,[]),
        ('work-10','ЗКЛ','Заключение','Внутренние','internal','ВН',10,[]),
        ('work-11','ПТ','Протокол','Внутренние','internal','ВН',11,[]),
        ('work-12','АК','Акт','Внутренние','internal','ВН',12,[]),
        ('work-13','ПЛ','Положение','Нормативные','internal','ВН',13,[]),
        ('work-14','ИН','Инструкция','Нормативные','internal','ВН',14,[]),
        ('work-15','ВН','Прочий внутренний документ','Внутренние','internal','ВН',15,[]),
    ]
    with engine.begin() as conn:
        conn.execute(insert(OfficeDocType).on_conflict_do_nothing(), [
            dict(id=i, code=c, name=n, group_name=g, base_kind=k, journal=j, sort_order=o, required_fields=r)
            for i, c, n, g, k, j, o, r in types])
        # D-356: то же, что в 152_memo_routes.sql; NULL — маршрут ещё не задавали
        conn.execute(text("UPDATE office_doc_types SET auto_route = CAST(:r AS jsonb) WHERE id = 'work-1' AND auto_route IS NULL"),
                     {"r": '{"head": true, "steps": []}'})
        conn.execute(insert(OfficeDocType).on_conflict_do_nothing(), [
            dict(id=i, code=c, name=n, group_name='Записки', base_kind='memo', journal='СЗ', sort_order=3, required_fields=r,
                 auto_route={"head": True, "steps": [{"role": x} for x in roles]})
            for i, c, n, r, roles in [
                ('work-16','СЗ-СК','Скидка или особая цена',["recipient","client","deal_or_contract","amount"],["cd","fd"]),
                ('work-17','СЗ-ОП','Отсрочка или изменение оплаты',["recipient","client","contract","amount","planned"],["cd","fd","lawyer"]),
                ('work-18','СЗ-РЗ','Расход или закупка',["recipient","amount"],["fd"]),
                ('work-19','СЗ-ОД','Отступление от договора',["recipient","contract"],["lawyer","cd"])]])
    from .services.change_events import ensure_audit_guard, ensure_guard, ensure_hr_events_guard, ensure_hr_ops_guard, ensure_work_order_guard
    from .services.change_events import ensure_ack_guard
    ensure_ack_guard(engine)
    ensure_audit_guard(engine)   # журнал действий — только вставка, как на рабочем сервере (migrations/001)
    ensure_guard(engine)   # реестр событий — только добавление (D-181)
    ensure_work_order_guard(engine)   # события нарядов — только добавление (D-191)
    ensure_hr_events_guard(engine)   # кадровые события — только добавление (D-205)
    ensure_hr_ops_guard(engine)      # «Персонал», этап 1: история дел и периодов — только добавление
    backfill_contact_links()
    vat_22_once()
    from .services.machine_catalog import ensure_engine
    ensure_engine(engine)   # классификатор техники (D-313), на рабочем сервере — migrations/097


def backfill_contact_links() -> None:
    """Dev и стенд (D-188): у контактов без связи с клиентом — связь «свой клиент», как делает migrations/057 на рабочем сервере."""
    if engine.dialect.name != "postgresql":
        return
    from sqlalchemy import text
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO client_contact_links (id, contact_id, client_id, site_id, roles, is_primary, is_active, comment, created_by, created_at, updated_at) "
            "SELECT gen_random_uuid()::text, c.id, c.client_id, c.site_id, c.roles, c.is_primary, c.is_active, '', c.created_by, now(), now() "
            "FROM client_contacts c WHERE NOT EXISTS (SELECT 1 FROM client_contact_links l WHERE l.contact_id = c.id)"))


def vat_22_once() -> None:
    """С 2026 года НДС в РФ — 22 %: однократно переводит действующие ставки справочника ТН ВЭД с 20 % на 22 %."""
    from sqlalchemy.orm import Session
    from .models import HsCode, RateSetting
    with Session(engine) as db:
        if db.query(RateSetting).filter(RateSetting.key == "_migration_vat22").first():
            return
        db.query(HsCode).filter(HsCode.valid_to.is_(None), HsCode.vat_pct == 20).update({HsCode.vat_pct: 22}, synchronize_session=False)
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)   # закрытая запись — служебная отметка, в настройки не попадает
        db.add(RateSetting(key="_migration_vat22", value=True, comment="НДС 20 → 22 % в справочнике ТН ВЭД", valid_from=now, valid_to=now))
        db.commit()


def sync_enums() -> None:
    """Новые значения перечислений (deal_status: contract, execution, closed) — ALTER TYPE … ADD VALUE (PostgreSQL)."""
    if engine.dialect.name != "postgresql":
        return
    from sqlalchemy import Enum as SAEnum
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for table in Base.metadata.sorted_tables:
            for col in table.columns:
                if isinstance(col.type, SAEnum) and col.type.name:
                    exists = conn.execute(text("SELECT 1 FROM pg_type WHERE typname = :n"), {"n": col.type.name}).first()
                    if not exists:
                        continue
                    labels = {r[0] for r in conn.execute(text("SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid WHERE t.typname = :n"), {"n": col.type.name})}
                    for v in col.type.enums:
                        if v not in labels:
                            conn.execute(text(f"ALTER TYPE {col.type.name} ADD VALUE IF NOT EXISTS '{v}'"))


def add_missing_columns() -> list[str]:
    """Добавляет в БД столбцы, которые есть в моделях, но отсутствуют в таблицах (миграция вперёд без alembic)."""
    insp = inspect(engine)
    added: list[str] = []
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            cols = {c["name"]: c for c in insp.get_columns(table.name)}
            existing = set(cols)
            for col in table.columns:
                if col.name in existing:
                    # расширение varchar (например, tasks.block 32 → 64): PostgreSQL меняет тип без перезаписи данных
                    want, have = getattr(col.type, "length", None), getattr(cols[col.name]["type"], "length", None)
                    if want and have and have < want and engine.dialect.name == "postgresql":
                        conn.execute(text(f'ALTER TABLE {table.name} ALTER COLUMN "{col.name}" TYPE VARCHAR({want})'))
                        added.append(f"{table.name}.{col.name}({have}→{want})")
                    continue
                ddl = f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {col.type.compile(dialect=engine.dialect)}'
                default = _sql_default(col)
                if default is not None:
                    ddl += f" DEFAULT {default}"
                conn.execute(text(ddl))
                added.append(f"{table.name}.{col.name}")
    if added:
        log.info("db: добавлены столбцы %s", ", ".join(added))
    return added


def _sql_default(col) -> str | None:
    """Значение по умолчанию для уже существующих строк (скалярные Python-значения из модели)."""
    d = col.default
    if d is None:
        return None
    if getattr(d, "is_callable", False):
        try:   # default=list / default=dict для JSON-полей → '[]' / '{}' для существующих строк
            import json
            produced = d.arg(None)
            if isinstance(produced, (list, dict)):
                return "'" + json.dumps(produced, ensure_ascii=False).replace("'", "''") + "'"
        except Exception:
            return None
        return None
    if not getattr(d, "is_scalar", False):
        return None
    v = d.arg
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        return "'" + v.replace("'", "''") + "'"
    return None
