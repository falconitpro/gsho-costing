from app.core.workflow import DealStatus
from app.db import SessionLocal
from app.models import Deal, PositionTechParam, TechnicalRevision
from app.services.tech_tasks import OPEN
from sqlalchemy import select

from tests.test_api_flow import CD, MGR, H, _ok, client  # noqa: F401


def test_preview_all_stages(client):  # noqa: F811
    h = H(MGR)
    customer = _ok(client.get("/api/refs/clients", headers=h))[0]
    did = _ok(
        client.post(
            "/api/deals",
            headers=h,
            json={"client_id": customer["id"], "site": "Сверка без записи"},
        ),
        201,
    )["id"]
    root = "/api/deals/" + did
    api = root + "/technical"

    def position():
        return _ok(
            client.post(
                root + "/positions",
                headers=h,
                json={
                    "machine_type": "ПДМ",
                    "model": "ПДМ на АКБ",
                    "qty": 1,
                    "unit_price": 1,
                    "currency": "CNY",
                },
            ),
            201,
        )["id"]

    pid, empty = position(), position()
    for key in (pid, empty):
        _ok(
            client.put(
                root + "/positions/" + key + "/tech-params", headers=H(CD), json=[]
            )
        )
    with SessionLocal() as db:
        for i, (name, req, val) in enumerate(
            [
                ("Ширина", "не более 2300 мм", "2,4 м"),
                ("Высота", "не более 2400 мм", "2,4 м"),
                ("Статус поставщика", "завод", "дилер"),
                ("Глубина", "", "100"),
                ("Радиус", "3 м", ""),
                ("Материал", "резина", "пластик"),
                ("Длина", "9 м", "9000 мм"),
                ("Колея", "20°", "20°"),
            ],
            1,
        ):
            db.add(
                PositionTechParam(
                    position_id=pid,
                    no=i,
                    name_ru=name,
                    customer_requirement_ru=req,
                    value_ru=val,
                    unit="мм" if i == 8 else "",
                    translation_status="machine" if i == 7 else "none",
                    source_ref={"file": "ТЗ", "page": i, "private": "секрет"},
                )
            )
        db.commit()

    def read():
        overview = _ok(client.get(api, headers=h))
        return overview, {x["id"]: x for x in overview["positions"]}

    setup = {
        "action": "setup",
        "revision": 0,
        "profile": "lhd-bev",
        "recipient": read()[0]["factories"][0]["id"],
        "details": {"site": "A", "brand": "Alpha", "country": "CN"},
    }
    for status in DealStatus:
        with SessionLocal() as db:
            db.get(Deal, did).status = status
            db.commit()
        data, positions = read()
        assert positions[empty]["preliminary"] == []
        row = positions[pid]
        assert not row["data"] and not row["factory"] and row["revision"] == 0
        previous = row["preliminary"]
        assert [r["state"] for r in previous] == [
            "diff",
            "similar",
            "internal",
            "fact",
            "missing",
            "review",
            "review",
            "review",
        ]
        assert "секрет" not in str(previous)
        assert previous[0]["source"] == "ТЗ · 1"
        assert [n["field"] for n in previous[7]["quality"]] == ["requirement", "value"]
        assert all("confirmed" not in r and "answer" not in r for r in previous)
        assert data["editable"] == (status in OPEN)
        if status not in OPEN:
            assert data["restriction"]
            assert (
                client.post(api + "/" + pid, headers=h, json=setup).status_code == 403
            )
        with SessionLocal() as db:
            assert db.get(Deal, did).status == status
            assert not db.scalar(
                select(TechnicalRevision).where(TechnicalRevision.position_id == pid)
            )
            assert not db.scalar(
                select(PositionTechParam).where(PositionTechParam.position_id == empty)
            )
    with SessionLocal() as db:
        db.get(Deal, did).status = DealStatus.DRAFT
        db.commit()
    _ok(client.post(api + "/" + pid, headers=H(CD), json=setup))
    row = read()[1][pid]
    assert row["revision"] == 1 and row["preliminary"] is None
    assert all("quality" in r for r in row["data"]["rows"])
    assert all(not r.get("answer") for r in row["data"]["rows"])
    with SessionLocal() as db:
        db.scalar(
            select(PositionTechParam).where(
                PositionTechParam.position_id == pid, PositionTechParam.no == 1
            )
        ).value_ru = "2500 мм"
        db.commit()
    row = read()[1][pid]
    assert row["stale"] and row["revision"] == 1
    assert row["preliminary"][0]["value"] == "2500 мм"
    print("PREVIEW", did, len(DealStatus))
