"""Regression: avoid exposing new or legacy raw SQL diagnostics in the CRM journal."""
from tests.test_app_errors import client, SessionLocal, AppError, GD, H  # noqa: F401


def test_database_exception_details_are_not_stored_or_exposed(client):
    import uuid
    from app.services import app_errors
    from sqlalchemy.exc import ProgrammingError
    class FakeDBError(Exception):
        sqlstate = "P0001"
    secret = "synthetic-" + uuid.uuid4().hex
    exc = ProgrammingError("UPDATE private_table SET name=:name", {"name": secret}, FakeDBError(secret))
    app_errors.record_exception(exc, method="POST", path="/api/_synthetic_db_error", user_id=None, request_id="synthetic-test")
    with SessionLocal() as db:
        row = db.query(AppError).filter(AppError.last_request_id == "synthetic-test").one()
        assert row.message == "Ошибка операции с базой данных (SQLSTATE P0001)"
        # Simulate the legacy data already stored before the fix; don't delete or rewrite it when displaying.
        row.message = "(psycopg.errors.RaiseException) " + secret + " [SQL: UPDATE private_table]"
        rid = row.id
        db.commit()
    r = client.get("/api/admin/app-errors", headers=H(GD))
    assert r.status_code == 200 and secret not in r.text and "private_table" not in r.text
    item = next(x for x in r.json()["rows"] if x["id"] == rid)
    assert item["kind"] == "ProgrammingError" and "подробности скрыты" in item["message"]
    with SessionLocal() as db:
        assert secret in db.get(AppError, rid).message
