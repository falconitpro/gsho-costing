from copy import deepcopy
from types import SimpleNamespace

import pytest
from app.core.workflow import DealStatus
from app.db import SessionLocal
from app.models import Deal, PositionTechParam, TechnicalRevision
from app.services.tech_assembly import change, suggestion
from app.services.tech_compare import sync
from sqlalchemy import select

from tests.test_api_flow import CD, MGR, H, _ok, client  # noqa: F401


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        ("не более 2,45 м", "мм", "не более 2450 мм"),
        ("12000 кг", "т", "12 т"),
        ("10°", "мм", ""),
        ("600", "кг", ""),
        ("400", "", ""),
        ("0 мм", "м", ""),
        ("3 кВт·ч", "кВт", ""),
        ("5–7 м", "мм", ""),
        ("1 м при нагрузке", "мм", ""),
    ],
)
def test_suggestion(value, unit, expected):
    assert suggestion(value, unit) == expected


def test_only_changed_values_are_invalidated():
    proof = {
        "answer": {"value": "600", "confirmed": True},
        "decision": {"kind": "accept"},
        "hint": "600",
    }
    s = {
        "edition": 3,
        "rows": {
            key: {
                "name": key,
                "requirement": "600",
                "original": "600",
                "requirement_zh": "旧",
                "tracking": {"checked": True},
                **deepcopy(proof),
            }
            for key in ("a", "b")
        },
        "rivals": {
            "other": {
                "values": {k: deepcopy(proof) for k in ("a", "b")},
                "requirements": {"a": "600", "b": "600"},
            }
        },
    }
    before = deepcopy(s)
    change(
        s,
        [SimpleNamespace(key="a", field="requirement", value="600 кг")],
        "Менеджер",
        False,
    )
    sync(s)
    assert s["edition"] == 4 and s["rows"]["a"]["original"] == "600"
    assert s["rows"]["b"] == before["rows"]["b"]
    assert not set(s["rows"]["a"]).intersection(
        {"answer", "decision", "tracking", "requirement_zh"}
    )
    assert s["rivals"]["other"]["values"] == {"a": {"hint": "600"}, "b": proof}


def test_plan(client):  # noqa: F811
    h = H(MGR)
    cust = _ok(client.get("/api/refs/clients", headers=h))[0]
    f = _ok(client.get("/api/refs/factories", headers=h))[0]
    did = _ok(
        client.post(
            "/api/deals",
            headers=h,
            json={"client_id": cust["id"], "site": "Учебная сборка"},
        ),
        201,
    )["id"]
    root = "/api/deals/" + did
    pid = _ok(
        client.post(
            root + "/positions",
            headers=h,
            json={
                "machine_type": "ПДМ",
                "model": "ПДМ на АКБ",
                "qty": 1,
                "unit_price": 1,
                "currency": "CNY",
                "factory_id": f["id"],
            },
        ),
        201,
    )["id"]
    api = root + "/technical/" + pid
    _ok(client.put(root + "/positions/" + pid + "/tech-params", headers=H(CD), json=[]))
    with SessionLocal() as db:
        for no, (name, unit, req, hint) in enumerate(
            [
                ("Ширина", "мм", "не более 2,45 м", "2400 мм"),
                ("Масса", "", "600", ""),
                ("Серия", "", "", "TEST-2"),
                ("Статус поставщика", "", "Дилер", ""),
                ("Кузов", "", "сталь", ""),
                ("Дизель", "", "", "TEST-3"),
                ("Бренд", "", "400", ""),
            ],
            1,
        ):
            db.add(
                PositionTechParam(
                    position_id=pid,
                    no=no,
                    name_ru=name,
                    unit=unit,
                    customer_requirement_ru=req,
                    value_ru=hint,
                )
            )
        db.commit()
    settings = {
        "revision": 0,
        "mode": "setup",
        "profile": "lhd-bev",
        "recipient": f["id"],
        "details": {
            "brand": "Test",
            "maker": "Test",
            "country": "CN",
            "site": "Site A",
        },
    }

    def post(data, status=200):
        res = client.post(api + "/assembly", headers=h, json=data)
        assert res.status_code == status, res.text[:400]
        return res.json()

    plan = post(settings)
    assert plan == post(settings)
    print("ASSEMBLY", did, pid)
    lines = {n: r for r in plan["rows"] for n in r["numbers"]}
    assert plan["sourceCount"] == 7 and [x["no"] for x in plan["omitted"]] == [6]
    assert lines[1]["suggestion"] == "не более 2450 мм"
    assert lines[3]["hint"] == "TEST-2" and not lines[3]["requirement"]
    assert lines[4]["route"] == "internal" and lines[5]["route"] == "blocked"

    def edit(n, v, field="requirement"):
        return {"key": lines[n]["key"], "field": field, "value": v}

    for edits in [
        [edit(4, "x")],
        [edit(5, "x")],
        [edit(1, "x")] * 2,
        [edit(1, " ")],
        [edit(1, "Статус поставщика")],
    ]:
        post({**settings, "edits": edits}, 422)
    edits = [
        edit(1, lines[1]["suggestion"]),
        edit(2, "600 кг"),
        edit(3, "TEST-4", "hint"),
    ]
    request = {**settings, "edits": edits}
    checked = post(request)
    assert len(checked["changes"]) == 3
    post({**request, "token": plan["token"], "terms": True}, 409)
    post({**request, "token": checked["token"]}, 422)
    with SessionLocal() as db:
        assert not db.scalar(
            select(TechnicalRevision).where(TechnicalRevision.position_id == pid)
        )
        only = db.scalar(
            select(PositionTechParam).where(
                PositionTechParam.position_id == pid, PositionTechParam.no == 3
            )
        )
        assert only.value_ru == "TEST-2"
        only.value_ru = "TEST-NEW"
        db.commit()
    apply = {**request, "token": checked["token"], "terms": True}
    post(apply, 409)
    apply["token"] = post(request)["token"]
    assert post(apply)["revision"] == 1
    post(apply, 409)
    first = _ok(client.get(api + "/history?version=1", headers=h))
    assert first["assembly"]["changes"][-1]["before"] == "TEST-NEW"
    assert not any(r.get("answer") for r in first["rows"])
    correct = {"mode": "correct", "revision": 1, "edits": [edit(2, "605 кг")]}
    second = post(correct)
    assert second["changes"][0]["before"] == "600 кг"
    assert post({**correct, "token": second["token"], "terms": True})["revision"] == 2
    assert first == _ok(client.get(api + "/history?version=1", headers=h))
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(PositionTechParam).where(
                    PositionTechParam.position_id == pid, PositionTechParam.no == 2
                )
            ).customer_requirement_ru
            == "600"
        )
        db.get(Deal, did).status = DealStatus.GD_VISA
        db.commit()
    post({**correct, "revision": 2}, 403)
    post(apply, 403)
