"""Synthetic scope test: catalogue pending/archived visibility for all configured roles."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.catalog import catalog_tree
from app.api.data_quality import _applicability_unverified, _catalog_unclassified_models
from app.core.auth import CurrentUser
from app.core.roles import DEFAULT_MATRIX, Role
from app.models import Base, EquipmentExecution, EquipmentModel, Factory, MachineSection, MachineType, Part, PartApplicability


@pytest.fixture
def catalog_db():
    engine = create_engine("sqlite://")
    tables = [Factory.__table__, MachineSection.__table__, MachineType.__table__, EquipmentModel.__table__,
              EquipmentExecution.__table__, Part.__table__, PartApplicability.__table__]
    Base.metadata.create_all(engine, tables=tables)
    with Session(engine) as db:
        db.add(Factory(id="f-test", name="Synthetic manufacturer"))
        for status in ("approved", "pending", "archived"):
            db.add(EquipmentModel(id=status, factory_id="f-test", machine_type="Synthetic type", model=status, status=status))
            db.add(EquipmentExecution(id=f"e-{status}", model_id=status, name=status, status=status))
        db.add(EquipmentExecution(id="pending-ex", model_id="approved", name="Synthetic pending execution", status="pending"))
        db.commit()
        yield db
    engine.dispose()


@pytest.mark.parametrize("role", list(Role))
def test_catalog_tree_pending_visibility(catalog_db, role):
    permissions = DEFAULT_MATRIX.get(role, {})
    u = CurrentUser("synthetic", "synthetic@example.org", "Synthetic user", {role}, {}, perms=permissions)
    for request_pending in (False, True):
        tree = catalog_tree(request_pending, catalog_db, u)
        models = [m for f in tree for t in f["types"] for m in t["models"]]
        visible_pending = request_pending and permissions.get("catalog", 0) >= 2
        assert {m["id"] for m in models} == ({"approved", "pending"} if visible_pending else {"approved"})
        assert {e["id"] for m in models for e in m["executions"]} == ({"e-approved", "e-pending", "pending-ex"} if visible_pending else {"e-approved"})


def test_data_quality_reports_unclassified_models_without_moving_history(catalog_db):
    db = catalog_db
    db.add(MachineSection(id="section", code="SYN", name="Synthetic section"))
    db.add_all([MachineType(id="valid", section_id="section", name="Valid", status="approved"),
                MachineType(id="pending-type", section_id="section", name="Pending", status="pending"),
                MachineType(id="no-section", name="No section", status="approved")])
    for key in ("valid", "pending-type", "no-section"):
        db.add(EquipmentModel(id=f"model-{key}", factory_id="f-test", model=f"Synthetic {key}", machine_type="Synthetic type", status="approved", machine_type_id=key))
    db.commit()
    result = _catalog_unclassified_models(db)
    assert result["count"] == 3
    assert set(result["sample"]) == {"approved", "Synthetic pending-type", "Synthetic no-section"}
    assert db.get(EquipmentModel, "archived").status == "archived"
    assert db.get(EquipmentModel, "model-pending-type").machine_type_id == "pending-type"


def test_data_quality_counts_only_active_unverified_applicability(catalog_db):
    db = catalog_db
    db.add_all([Part(id="active", article="SYN-A", name_ru="Synthetic active"),
                Part(id="archive", article="SYN-B", name_ru="Synthetic archived", status="archive")])
    for i, part, status in ((1, "active", "unverified"), (2, "active", "unverified"), (3, "active", "confirmed"),
                            (4, "active", "probable"), (5, "archive", "unverified")):
        db.add(PartApplicability(id=f"link-{i}", part_id=part, status=status, equipment_model_id="approved"))
    db.commit()
    assert _applicability_unverified(db) == {"count": 2, "sample": []}
    assert db.get(PartApplicability, "link-5").status == "unverified"
