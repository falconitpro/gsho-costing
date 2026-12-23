from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select, event
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser
from app.core.roles import Role
from app.core.workflow import DealStatus
from app.models import Base, Deal, User, Client, DealVersion, DealPurgeFile
from app.models.finance import FinanceObligation, FinanceTransaction
from app.services.deal_purge import BLOCK, OWNED, allowed, inspect_deal, cleanup_files
from app.services.deal_service import next_number


def actor(uid="owner", role=Role.GD):
    return CurrentUser(uid, "test@example.org", "Test", {role}, {}, step_up_fresh=True, auth_method="password")


@pytest.mark.parametrize("role", list(Role))
def test_no_role_inherits_purge(role, monkeypatch):
    monkeypatch.setenv("DEAL_PURGE_USER_ID", "owner")
    other = actor("other", role)
    other.acting_for.add("owner")
    with pytest.raises(HTTPException) as exc:
        inspect_deal(None, other, "id")
    assert exc.value.status_code == 403
    assert allowed(actor(role=role)) == (role == Role.GD)
    monkeypatch.delenv("DEAL_PURGE_USER_ID")
    assert not allowed(actor())


def test_all_direct_dependencies_classified():
    direct = {t.name for t in Base.metadata.tables.values() if "deal_id" in t.c}
    assert direct == set(OWNED) | set(BLOCK) | {"audit_log", "security_events", "change_events", "finance_obligations"}


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setenv("DEAL_PURGE_USER_ID", "owner")
    monkeypatch.setenv("STORAGE_PROVIDER", "local")
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(tmp_path))
    monkeypatch.setattr("app.services.deal_purge.get_settings", lambda: SimpleNamespace(
        storage_provider="local", storage_local_root=str(tmp_path / "storage"), quarantine_dir=str(tmp_path / "quarantine")))
    engine = create_engine("sqlite://")
    @event.listens_for(engine, "connect")
    def fk(conn, record):
        conn.execute("PRAGMA foreign_keys=ON")
    with engine.begin() as conn:
        for t in Base.metadata.sorted_tables:
            if t.name != "change_events":
                t.create(conn)
        conn.exec_driver_sql("CREATE TABLE change_events(seq INTEGER PRIMARY KEY, actor_id TEXT, entity TEXT, entity_id TEXT, action TEXT, deal_id TEXT, at TEXT, xid INTEGER)")
    with Session(engine, expire_on_commit=False) as session:
        session.add(User(id="manager", external_id="mgr", email="manager@example.org", display_name="Test"))
        session.add(Client(id="client", inn="123", name="Test"))
        session.commit()
        for i in ("1", "2"):
            session.add(Deal(id=i, number="D-2030-000"+i, client_id="client", manager_id="manager",
                             requested_at=date.today(), status=DealStatus.CONTRACT))
            session.add(FinanceObligation(id=i, source_type="calculation", source_id=i, source_line_key=i,
                                          deal_id=i, direction="in", nature="forecast", amount=10, currency="RUB"))
        session.commit()
        yield session


@pytest.mark.parametrize("status", list(DealStatus))
def test_purge_each_stage(db, status):
    db.get(Deal, "2").status = status
    db.commit()
    user = actor()
    preview = SimpleNamespace(**inspect_deal(db, user, "2"))
    assert not preview.blockers
    inspect_deal(db, user, "2", preview)
    db.expire_all()
    assert list(db.scalars(select(Deal.id))) == ["1"]
    assert list(db.scalars(select(FinanceObligation.id))) == ["1"]
    assert next_number(db, 2030) == "D-2030-0003"


def test_recheck(db):
    user = actor()
    preview = SimpleNamespace(**inspect_deal(db, user, "2"))
    user.step_up_fresh = False
    with pytest.raises(HTTPException) as exc:
        inspect_deal(db, user, "2", preview)
    assert exc.value.status_code == 403
    user.step_up_fresh = True
    db.get(FinanceObligation, "2").amount = 999
    db.commit()
    with pytest.raises(HTTPException) as exc:
        inspect_deal(db, user, "2", preview)
    assert exc.value.status_code == 409
    db.get(FinanceObligation, "2").nature = "contractual"
    db.commit()
    assert inspect_deal(db, user, "2")["blockers"]
    assert db.get(Deal, "2")


def test_allocated_forecast_blocks_purge(db):
    from app.models.finance import FinanceAllocation
    db.add(FinanceTransaction(id="tx", idempotency_key="test-tx", direction="in", amount=10,
                              currency="RUB", booked_at=datetime.now(timezone.utc)))
    db.flush()
    db.add(FinanceAllocation(transaction_id="tx", obligation_id="2", amount_tx=10, amount_obligation=10,
                             allocated_on=date.today(), idempotency_key="test"))
    db.commit()
    user = actor()
    preview = SimpleNamespace(**inspect_deal(db, user, "2"))
    assert "финансовые операции" in preview.blockers
    with pytest.raises(HTTPException) as exc:
        inspect_deal(db, user, "2", preview)
    assert exc.value.status_code == 409
    assert db.get(FinanceObligation, "2")


def test_file_cleanup_and_catalog_preserved(db, tmp_path):
    from app.models import Attachment
    deal = db.get(Deal, "2")
    deal.storage_folder = "Test/2030/D-2030-0002–Test"
    folder = tmp_path / "storage" / deal.storage_folder
    folder.mkdir(parents=True)
    file = folder / "test.txt"
    file.write_text("test")
    db.add(Attachment(deal_id=deal.id, folder="01_rfq", file_name="test.txt",
                      storage_path=str(file.relative_to(tmp_path / "storage")), sha256="test"))
    db.commit()
    user = actor()
    preview = SimpleNamespace(**inspect_deal(db, user, "2"))
    assert not preview.blockers
    assert preview.files == 1
    assert inspect_deal(db, user, "2", preview)["files_pending"] == 1
    assert file.exists()
    cleanup_files(db)
    db.commit()
    assert not file.exists()
    assert not db.scalars(select(DealPurgeFile)).all()
    assert db.get(Client, "client")


def test_file_shared_blocks_purge(db, tmp_path):
    from app.models import Attachment
    deal = db.get(Deal, "2")
    deal.storage_folder = "Test/2030/D-2030-0002–Test"
    path = deal.storage_folder + "/test.txt"
    for did in ("1", "2"):
        db.add(Attachment(deal_id=did, folder="01_rfq", file_name="test.txt", storage_path=path, sha256="test"))
    db.commit()
    assert "файл используется другой записью" in inspect_deal(db, actor(), "2")["blockers"]


def test_dev_cannot_purge(monkeypatch):
    monkeypatch.setenv("DEAL_PURGE_USER_ID", "owner")
    user = actor()
    user.auth_method = "dev"
    assert not allowed(user)


def test_forecast_does_not_reappear(db):
    from app.services.finance.sources import sync_calculation
    deal = db.get(Deal, "2")
    user = actor()
    preview = SimpleNamespace(**inspect_deal(db, user, "2"))
    inspect_deal(db, user, "2", preview)
    sync_calculation(db, deal)
    db.commit()
    assert db.get(FinanceObligation, "2") is None


def test_token_binds_to_deal(db):
    user = actor()
    preview = SimpleNamespace(**inspect_deal(db, user, "1"))
    with pytest.raises(HTTPException) as exc:
        inspect_deal(db, user, "2", preview)
    assert exc.value.status_code == 409
    assert len(list(db.scalars(select(Deal.id)))) == 2


def test_indirect_records_and_quarantine_cleanup(db, tmp_path):
    from app.models import Attachment, AttachmentScan, NotificationLog, SignalLog
    deal = db.get(Deal, "2")
    deal.storage_folder = "Test/2030/D-2030-0002–Test"
    storage = tmp_path / "storage"
    p = storage / deal.storage_folder / "file.txt"
    p.parent.mkdir(parents=True)
    p.write_text("synthetic")
    a = Attachment(deal_id=deal.id, folder="01_rfq", file_name="file.txt", storage_path=str(p.relative_to(storage)), sha256="test")
    db.add(a)
    db.flush()
    scan = AttachmentScan(attachment_id=a.id, source="storage", storage_path=a.storage_path, status="infected")
    db.add(scan)
    db.flush()
    q = tmp_path / "quarantine" / scan.quarantine_key
    q.parent.mkdir()
    q.write_text("synthetic quarantine")
    db.add_all([SignalLog(key="deal:2:late", url="/deals/2?tab=execution"), SignalLog(key="deal:20:late", url="/deals/20"),
                NotificationLog(event="test", channel="app", text="test", link="/finance?deal_id=2"),
                NotificationLog(event="test", channel="app", text="other", link="/deals/20")])
    db.commit()
    preview = SimpleNamespace(**inspect_deal(db, actor(), "2"))
    assert preview.blockers == [] and preview.files == 2
    assert preview.financial_impact == {"RUB": {"in": "10.00", "out": "0"}}
    assert inspect_deal(db, actor(), "2", preview)["files_pending"] == 2
    cleanup_files(db)
    db.commit()
    assert not p.exists() and not q.exists()
    assert list(db.scalars(select(SignalLog.key))) == ["deal:20:late"]
    assert list(db.scalars(select(NotificationLog.text))) == ["other"]
    assert not list(db.scalars(select(AttachmentScan)))


def test_shared_json_reference_blocks_purge(db):
    from app.models import IntegrationLog
    db.add(IntegrationLog(system="test", operation="test", ok=True, details={"record": {"deal_id": "2"}}))
    db.commit()
    assert "общая запись содержит ссылку: integration_log" in inspect_deal(db, actor(), "2")["blockers"]


def test_worker_rechecks_shared_file(db, tmp_path):
    from app.models import Attachment
    d = db.get(Deal, "2")
    d.storage_folder = "Test/2030/D-2030-0002–Test"
    path = d.storage_folder + "/f.txt"
    p = tmp_path / "storage" / path
    p.parent.mkdir(parents=True)
    p.write_text("synthetic")
    db.commit()
    preview = SimpleNamespace(**inspect_deal(db, actor(), "2"))
    inspect_deal(db, actor(), "2", preview)
    db.add(Attachment(deal_id="1", folder="01_rfq", file_name="f.txt", storage_path=path, sha256="test"))
    db.commit()
    cleanup_files(db)
    db.commit()
    assert p.exists()
    queued = db.scalar(select(DealPurgeFile))
    assert queued.attempts == 1 and queued.last_error


def test_legacy_external_files_retained_and_deal_deleted(db, tmp_path):
    """An old attachment can reference the same physical file as another deal."""
    from app.models import Attachment, AuditLog
    deal = db.get(Deal, "2")
    deal.storage_folder = "Test/2030/D-2030-0002–Test"
    storage = tmp_path / "storage"
    own = deal.storage_folder + "/own.txt"
    external = "Test/2030/D-2030-0001–Test/shared.txt"
    for path in (own, external):
        file = storage / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("synthetic")
    for did, path in (("2", own), ("2", external), ("1", external)):
        db.add(Attachment(deal_id=did, folder="01_rfq", file_name="test.txt", storage_path=path, sha256="test"))
    db.commit()
    preview = SimpleNamespace(**inspect_deal(db, actor(), "2"))
    assert preview.blockers == []
    assert preview.files == 1 and preview.files_retained == 1
    result = inspect_deal(db, actor(), "2", preview)
    assert result["files_pending"] == 1 and result["files_retained"] == 1
    assert db.scalar(select(AuditLog).where(AuditLog.action == "purge")).after["files_retained"] == 1
    assert list(db.scalars(select(DealPurgeFile.storage_path))) == [own]
    cleanup_files(db)
    db.commit()
    assert not (storage / own).exists()
    assert (storage / external).read_text() == "synthetic"
    db.expire_all()
    assert db.get(Deal, "2") is None
    assert db.scalar(select(Attachment).where(Attachment.deal_id == "1")).storage_path == external


@pytest.mark.parametrize("path", ["../external.txt", "/external.txt", "Test/2030/D-2030-0002–Test/../external.txt"])
def test_unsafe_legacy_path_still_blocks_purge(db, path):
    from app.models import Attachment
    deal = db.get(Deal, "2")
    deal.storage_folder = "Test/2030/D-2030-0002–Test"
    db.add(Attachment(deal_id="2", folder="01_rfq", file_name="test.txt", storage_path=path, sha256="test"))
    db.commit()
    preview = SimpleNamespace(**inspect_deal(db, actor(), "2"))
    assert "Небезопасный путь файла" in preview.blockers
    with pytest.raises(HTTPException) as exc:
        inspect_deal(db, actor(), "2", preview)
    assert exc.value.status_code == 409
    assert db.get(Deal, "2")
    assert not list(db.scalars(select(DealPurgeFile)))


def test_external_symlink_still_blocks_purge(db, tmp_path):
    from app.models import Attachment
    deal = db.get(Deal, "2")
    deal.storage_folder = "Test/2030/D-2030-0002–Test"
    storage = tmp_path / "storage"
    storage.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("synthetic")
    (storage / "link.txt").symlink_to(outside)
    db.add(Attachment(deal_id="2", folder="01_rfq", file_name="test.txt", storage_path="link.txt", sha256="test"))
    db.commit()
    assert "Небезопасный путь файла" in inspect_deal(db, actor(), "2")["blockers"]
    assert outside.read_text() == "synthetic"
