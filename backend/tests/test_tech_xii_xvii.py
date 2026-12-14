from datetime import timedelta
import pytest
from sqlalchemy import select
from app.core.clock import today, now
from app.core.workflow import DealStatus
from app.db import SessionLocal
from app.models import (
    Deal,
    Position,
    Task,
    LocalOption,
    ExecutionStage,
    TechnicalRevision,
)
from app.services.tech_triage import advice, evidence
from app.services.tech_quality import question
from tests.test_api_flow import CD, GD, MGR, FD, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture
from tests.test_logistics_workspace import _deal


@pytest.mark.parametrize(
    "req,value,expected",
    [
        ("2", "Соответствует", "clarify"),
        ("указать", "Нет данных", "clarify"),
        ("нет", "Соответствует", "review"),
        ("не допускается", "соответствует", "review"),
        ("предложение поставщика", "17.5-25-36PR", "fact"),
        ("закрытая или открытая", "открытая", "similar"),
        ("без кабины или с кабиной", "без кабины", "review"),
        ("2 спереди, 2 сзади", "4", "review"),
        ("DANA C270", "DANA C270", "similar"),
        ("DANA C270", "DANA C271", "review"),
    ],
)
def test_local_advice(req, value, expected):
    assert advice("Параметр", req, value, "")[0] == expected


def test_explanation_not_approval():
    row = dict(
        state="review",
        name="Количество",
        requirement="2 шт.",
        answer={"value": "Соответствует", "confirmed": True},
    )
    assert question(row)[0] == "factory" and not row.get("offer")
    assert "2 шт" in evidence(row["requirement"], "соответствует")


def test_wrong_data_never_auto_accepted():
    from types import SimpleNamespace as NS
    from app.services.tech_preview import preview
    from app.services.tech_control import stats

    rows = [
        NS(
            id=str(i),
            no=i,
            name_ru=name,
            name_zh="",
            section="Тест",
            customer_requirement_ru=req,
            customer_requirement_zh="",
            value_ru=value,
            value_zh="",
            unit="",
            required=False,
            source_ref={"page": i},
            local_ru=False,
            translation_status=tr,
            source="manual",
        )
        for i, (name, req, value, tr) in enumerate(
            [
                ("Количество фар", "2", "Соответствует", "none"),
                ("Марка шин", "Указать", "Нет данных", "none"),
                ("Защита", "да", "да", "machine"),
                ("Кузов", "открытый или закрытый", "закрытый", "none"),
                ("Сигнал", "да", "нет", "none"),
            ],
            1,
        )
    ]
    data = preview(NS(tech_param_rows=rows))
    assert [r["state"] for r in data] == [
        "clarify",
        "clarify",
        "review",
        "similar",
        "diff",
    ]
    assert data[0]["question"][0] == "factory" and data[0]["source"] == "1"
    counts = stats(data, False)
    assert counts["factory"] == 3 and counts["mine"] == 1 and counts["approval"] == 1
    assert not any(counts[k] for k in ("offer", "confirmed", "contract"))


def test_gst_current_title_and_history(client):
    did, p, _ = _deal(client)
    h = H(GD)
    root = "/api/deals/" + did
    url = root + "/positions/" + p["id"]
    _ok(client.patch(url, headers=h, json={"model": "ATY310"}))
    option = _ok(
        client.post(
            url + "/local-options",
            headers=h,
            json={
                "name": "ГСТ",
                "cost": 1000,
                "vat_rate": 22,
                "param_name_ru": "Система",
                "param_value_ru": "ГСТ",
            },
        ),
        201,
    )
    block = "local_option_install_est:" + option["id"]
    with SessionLocal() as db:
        task = db.scalar(select(Task).where(Task.block == block))
        assert "ATY310" in task.title
        task.due = today() - timedelta(days=20)
        db.commit()
    _ok(client.patch(url, headers=h, json={"model": "AYR322"}))
    current = _ok(client.get(root, headers=h))["now"]["task"]
    assert (
        current["block"] == block
        and "AYR322" in current["title"]
        and "ATY310" not in current["title"]
    )
    with SessionLocal() as db:
        task = db.scalar(select(Task).where(Task.block == block))
        db.get(LocalOption, option["id"]).name = "Новая опция"
        db.flush()
        assert "Новая опция" in task.display_title and "ГСТ" in task.title
        task.done_at = now()
        assert "ATY310" in task.display_title
        db.rollback()


def test_followup_and_draft(client):
    api, url, _, _ = fixture(client)
    pid = url.split("/")[-1]
    did = api.split("/")[-2]
    endpoint = "/api/technical-control/followup"
    for who in (MGR, FD):
        assert client.get(endpoint, headers=H(who)).status_code == 403
    day = today()
    h = H(GD)
    sent = _ok(
        client.post(
            url + "/dispatch",
            headers=h,
            json=dict(
                action="sent", revision=2, confirmed=True, day=str(day), due=str(day)
            ),
        )
    )
    with SessionLocal() as db:
        pos = db.get(Position, pid)
        pos.model = "ПДМ на АКБ"
        db.commit()
    with SessionLocal() as db:
        task = db.scalar(select(Task).where(Task.block == "tech_reply:" + pid))
        assert "прежний запрос" in task.display_title
    for _ in range(2):
        p = _ok(client.get(api, headers=h))["positions"][0]
        assert p["stale"] and p["intake"]["draft"]["parameters"] > 0
    with SessionLocal() as db:
        assert (
            len(
                list(
                    db.scalars(
                        select(TechnicalRevision).where(
                            TechnicalRevision.position_id == pid
                        )
                    )
                )
            )
            == 2
        )
    _ok(
        client.post(
            url + "/dispatch",
            headers=h,
            json=dict(
                action="cancel",
                previous=sent["id"],
                revision=2,
                confirmed=True,
                day=str(day),
            ),
        )
    )
    with SessionLocal() as db:
        db.get(Deal, did).status = DealStatus.EXECUTION
        for i in range(4):
            db.add(
                ExecutionStage(
                    deal_id=did,
                    code="demo" + str(i),
                    title="Этап " + str(i),
                    planned_on=day - timedelta(days=1) if i != 3 else None,
                    refined_on=day + timedelta(days=1) if i == 1 else None,
                    actual_on=day if i == 2 else None,
                )
            )
        db.commit()
    for who in (CD, GD):
        board = _ok(client.get(endpoint, headers=H(who)))
        row = next(r for r in board["contracts"] if r["id"] == did)
        assert (
            row["late"] == 1
            and row["undated"] == 1
            and row["done"] == 1
            and row["title"] == "Этап 0"
        )
        assert len(board["weeks"]) == 4 and all(
            board["weeks"][0][k] >= 1
            for k in ("sent", "cancel", "revisions", "completed")
        )
        assert not any(
            r["id"] == did
            for r in _ok(client.get("/api/technical-control", headers=H(who)))["items"]
        )
    with SessionLocal() as db:
        db.get(Deal, did).archived_at = now()
        db.commit()
    assert not any(
        r["id"] == did for r in _ok(client.get(endpoint, headers=h))["contracts"]
    )
