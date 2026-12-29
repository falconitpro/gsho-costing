"""Личные выпуски. Все коммиты обработчика остаются внутри откатываемой транзакции теста."""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta, timezone
from io import BytesIO

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)

from openpyxl import load_workbook
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.db import engine, init_db
from app.models import AccessUserOverride, FinanceReportIssue as Issue, FinanceReportRun, NotificationLog, User
from app.services.finance import report_issues as ri
from app.services.notification_kinds import INFO_EVENTS


def test_calendar_in_moscow():
    at = datetime(2027, 1, 1, 6, tzinfo=timezone.utc)
    assert not list(ri._schedule(at - timedelta(microseconds=1)))
    assert list(ri._schedule(at)) == [
        (at, "month", date(2026, 12, 1), date(2026, 12, 31)),
        (at, "quarter", date(2026, 10, 1), date(2026, 12, 31)),
    ]
    missed = list(ri._schedule(datetime(2028, 4, 1, 6, tzinfo=timezone.utc)))
    assert len(missed) == 16 + 6
    assert missed[-3][2:] == (date(2028, 2, 1), date(2028, 2, 29))
    assert missed[-1][2:] == (date(2028, 1, 1), date(2028, 3, 31))


@pytest.fixture()
def roster(monkeypatch):
    init_db()
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        tx = conn.begin()
        try:
            with Session(conn, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                db.execute(delete(Issue))
                db.execute(delete(FinanceReportRun))
                ids = {}
                for name, role in (("fd", "fd"), ("gd", "gd"), ("off", "gd"), ("deputy", "manager"),
                                   ("accountant", "accountant"), ("restricted", "fd")):
                    uid = ids[name] = str(uuid.uuid4())
                    db.add(User(id=uid, external_id=uid, email=f"{uid}@example.invalid", display_name=name,
                                roles=[role], is_active=name != "off", notify_channels=["email", "wecom", "app"]))
                db.flush()
                db.get(User, ids["fd"]).deputy_id = ids["deputy"]
                db.add(AccessUserOverride(user_id=ids["restricted"], field_group="fin_plan", level=0))
                db.commit()
                real = ri._recipient
                monkeypatch.setattr(ri, "_recipient", lambda db, uid: real(db, uid) if uid in ids.values() else None)
                yield db, ids
        finally:
            tx.rollback()


def test_real_files_frozen_once_and_only_personal_app_notices(roster, monkeypatch):
    db, ids = roster
    monkeypatch.setattr(ri.clock, "now", lambda: ri.FIRST)
    assert ri.run_due(db, ri.FIRST - timedelta(seconds=1)) == 0
    assert ri.run_due(db) == 4
    rows = db.scalars(select(Issue)).all()
    assert {(r.user_id, r.period_kind) for r in rows} == {(ids[n], k) for n in ("fd", "gd") for k in ("month", "quarter")}
    assert all(r.status == "ready" and r.generated_at == ri.FIRST and r.attempts == 1 for r in rows)
    assert all(r.pdf.startswith(b"%PDF-") and len(load_workbook(BytesIO(r.xlsx), read_only=True).sheetnames) >= 7 for r in rows)
    frozen = {r.id: (r.xlsx, r.pdf, r.warnings) for r in rows}
    db.get(User, ids["off"]).is_active = True
    db.commit()
    assert ri.run_due(db, ri.FIRST + timedelta(days=1)) == 0
    db.expire_all()
    assert frozen == {r.id: (r.xlsx, r.pdf, r.warnings) for r in db.scalars(select(Issue))}
    notices = db.scalars(select(NotificationLog).where(NotificationLog.user_id.in_(ids.values()))).all()
    assert len(notices) == 4
    assert all(n.user_id in (ids["fd"], ids["gd"]) and n.channel == "app" and n.event in INFO_EVENTS for n in notices)


def test_catchup_atomic_retry_and_revocation(roster, monkeypatch):
    db, ids = roster
    later = ri.FIRST.replace(month=2, day=3)
    calls = []

    def pdf(pack, kinds):
        assert pack.db.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        calls.append(pack.user.id)
        if len(calls) == 1:
            raise RuntimeError("private detail")
        return b"pdf", 7

    monkeypatch.setattr(ri.reports.Reports, "warnings", lambda p: [{"text": "Проверить"}])
    monkeypatch.setattr(ri.reports.Reports, "xlsx", lambda p, kinds: (b"xlsx", 7))
    monkeypatch.setattr(ri.reports.Reports, "pdf", pdf)
    assert ri.run_due(db, later) == 5
    row = db.scalars(select(Issue).where(Issue.status == "failed")).one()
    assert row.error_code == "RuntimeError" and row.xlsx is row.pdf is row.generated_at is None
    assert ri.run_due(db, later + timedelta(minutes=1)) == 0
    actor = ri._recipient(db, row.user_id)
    assert ri.can_access(db, actor)
    db.get(User, actor.id).is_active = False
    db.commit()
    assert not ri.can_access(db, actor)
    assert ri.run_due(db, later + ri.RETRY) == 0
    db.get(User, actor.id).is_active = True
    db.commit()
    assert ri.run_due(db, later + ri.RETRY) == 1
    db.refresh(row)
    assert row.status == "ready" and row.error_code is None and row.attempts == 2
    assert row.warnings == ["Проверить"] and row.xlsx == b"xlsx" and row.pdf == b"pdf"
    assert len(calls) == 7
