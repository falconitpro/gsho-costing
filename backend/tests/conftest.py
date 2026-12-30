"""D-355: сделка ГШО не создаётся без типа машины. Тестам, которым тип сделки не важен, он подставляется здесь;
проверки самого правила (test_deal_type_required_d355.py) передают machine_type_id явно, в том числе пустым."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select


@pytest.fixture(autouse=True, scope="session")
def _deal_machine_type():
    post = TestClient.post

    def with_type(self, url, *args, **kw):
        body = kw.get("json")
        if url == "/api/deals" and isinstance(body, dict) and "machine_type_id" not in body:
            from app.db import SessionLocal
            from app.models import MachineType
            with SessionLocal() as db:
                tid = db.scalar(select(MachineType.id).where(MachineType.name == "ПДМ", MachineType.status == "approved", MachineType.section_id.is_not(None)))
            kw["json"] = {**body, "machine_type_id": tid}
        return post(self, url, *args, **kw)

    TestClient.post = with_type
    yield
    TestClient.post = post
