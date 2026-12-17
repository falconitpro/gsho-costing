"""Only synthetic positions. The preview is never a confirmation."""

from tests.test_api_flow import GD, MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_bridge_empty_and_undo(client):  # noqa: F811
    h = H(MGR)
    api, _, a, _ = fixture(client)
    root = api.removesuffix("/technical")
    pid = _ok(
        client.post(
            root + "/positions",
            headers=h,
            json={
                "machine_type": "ПДМ",
                "qty": 1,
                "model": "",
                "unit_price": 0,
                "currency": "CNY",
            },
        ),
        201,
    )["id"]
    url = api + "/" + pid
    _ok(
        client.post(
            url,
            headers=h,
            json=dict(
                action="setup",
                profile="lhd-bev",
                revision=0,
                recipient=a["id"],
                details=dict(brand="Demo", country="CN", site="A"),
            ),
        )
    )
    _ok(
        client.post(
            url,
            headers=h,
            json=dict(
                action="draft",
                revision=1,
                items=[dict(key="common.model", value="Test-42", file="answer.xlsx")],
            ),
        )
    )

    def check():
        return _ok(client.get(url + "/calculation", headers=h))

    def write(p, undo=False):
        return client.post(
            url + "/calculation",
            headers=h,
            json=dict(token=p["token"], revision=p["revision"], undo=undo),
        )

    p = check()
    assert p == check() and p["revision"] == 2
    assert p["count"] == 1 and "Цена за единицу" in p["missing"]
    assert not p["undo"]
    assert p["fields"][1]["state"] == "review"
    assert not p["canTrial"]
    body = dict(revision=2, price=50000, token=p["token"])
    assert (
        client.post(url + "/calculation/trial", headers=h, json=body).status_code == 403
    )
    assert (
        client.post(
            url + "/calculation/trial", headers=H(GD), json={**body, "price": -1}
        ).status_code
        == 422
    )
    trial = _ok(client.post(url + "/calculation/trial", headers=H(GD), json=body))
    assert trial["results"][0]["cost"] > 0
    assert p == check()
    assert write(p, True).status_code == 409
    assert _ok(write(p))["revision"] == 3
    assert write(p).status_code == 409
    q = check()
    assert q["undo"] and q["count"] == 0
    data = next(
        x for x in _ok(client.get(api, headers=h))["positions"] if x["id"] == pid
    )
    assert (
        not data["stale"]
        and data["factory"] == a["id"]
        and "_transfer" not in data["data"]
    )
    assert not next(r for r in data["data"]["rows"] if r["key"] == "common.model")[
        "answer"
    ]["confirmed"]
    assert write(q).status_code == 409
    assert _ok(write(q, True))["revision"] == 4
    assert check()["count"] == 1
    assert not check()["undo"]
    again = check()
    assert again["candidate"]
    _ok(
        client.post(
            url + "/calculation",
            headers=h,
            json={"revision": 4, "use_model": True, "identity_only": True, "token": again["token"]},
        )
    )
    final = check()
    assert final["fields"][1]["before"] == "Test-42"
    assert final["missing"] == ["Цена за единицу"]
    assert not final["candidate"]


def test_numeric_units():
    from app.services.tech_bridge import scalar

    assert scalar("2 200 мм", "мм") and scalar("2,2 м", "м")
    for v in ("2,2 м", "2200 ± 10", "≥2200", "2200–2300", "2×1100"):
        assert not scalar(v, "мм")


def test_model_from_type_only_with_unique_origin():
    from app.services.tech_reply import checks

    base = {
        "name": "Тип машины",
        "value": "ПДМ (LHD) SYN-123",
        "file": "sample.xlsx H16",
        "key": "",
    }
    rows = {"common.model": {"key": "common.model", "name": "Модель"}}
    for name, expected in [
        ("ПДМ (LHD) SYN-123", True),
        ("ПДМ SYN-123 или ABC99", False),
        ("Самосвал SYN-123", False),
    ]:
        item = {**base, "value": name}
        checks([item], rows, "", "lhd-bev")
        assert bool(item["key"]) == expected
        if expected:
            assert item["value"] == "SYN-123" and item["quote"] == name
    both = [base.copy(), base.copy()]
    checks(both, rows, "", "lhd-bev")
    assert not any(x["key"] for x in both)


def test_structured_components_only():
    from app.services.tech_bridge import components
    from app.services.tech_composite import AXLES

    row = dict(
        key="axles.model",
        name="Обозначения мостов",
        decision={"kind": "accept"},
        answer={
            "file": "test.xlsx",
            "confirmed": True,
            "value": "; ".join(
                k + ": " + v
                for k, v in zip(AXLES, ["Kessler", "D106", "Kessler", "D107"])
            ),
        },
    )
    result = components({"axles.model": row})
    assert [result[k]["answer"]["value"] for k in AXLES] == [
        "Kessler",
        "D106",
        "Kessler",
        "D107",
    ]
    row["answer"]["confirmed"] = False
    assert not components({"axles.model": row})
    row["answer"].update(
        confirmed=True, value="Передний мост: Kessler D106; задний мост: Kessler D107"
    )
    assert not components({"axles.model": row})


def test_required_param_projection_and_change(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import PositionTechParam
    from app.services.tech_params_service import _general_fields

    api, _, a, _ = fixture(client)
    h = H(MGR)
    root = api.removesuffix("/technical")
    pid = _ok(
        client.post(
            root + "/positions",
            headers=h,
            json={
                "machine_type": "ПДМ",
                "model": "Test-13",
                "factory_id": a["id"],
                "qty": 1,
                "unit_price": 10,
                "currency": "CNY",
            },
        ),
        201,
    )["id"]
    code = next(
        f["code"]
        for f in _general_fields()
        if f.get("is_l") and "ширина" in f["name"].lower()
    )
    with SessionLocal() as db:
        t = db.query(PositionTechParam).filter_by(
            position_id=pid, code=code
        ).first() or PositionTechParam(position_id=pid, code=code)
        t.name_ru, t.unit, t.required = "Габаритная ширина", "мм", True
        db.add(t)
        db.commit()
    url = api + "/" + pid
    _ok(
        client.post(
            url,
            headers=h,
            json={
                "action": "setup",
                "revision": 0,
                "recipient": a["id"],
                "profile": "lhd-bev",
                "details": {"brand": "Test", "country": "CN", "site": "A"},
            },
        )
    )
    _ok(
        client.post(
            api + "/batch/grid",
            headers=h,
            json=[
                {
                    "pid": pid,
                    "revision": 1,
                    "edits": [
                        {"key": "common.width", "factory": "2200", "confirm": "phone"}
                    ],
                }
            ],
        )
    )
    _ok(
        client.post(
            url,
            headers=h,
            json={
                "revision": 2,
                "action": "decision",
                "kind": "accept",
                "keys": ["common.width"],
            },
        )
    )
    path = url + "/calculation"
    x = _ok(client.get(path, headers=h))
    assert x["count"] == 1 and x["pending"] >= 1, [
        i for i in x["fields"] if i["title"] == "Габаритная ширина"
    ]
    assert client.post(path, headers=h, json={
        "revision": 3, "token": x["token"], "identity_only": True
    }).status_code == 409
    assert _ok(client.get(path, headers=h)) == x
    _ok(client.post(path, headers=h, json={"revision": 3, "token": x["token"]}))
    assert _ok(client.get(path, headers=h))["pending"] == x["pending"] - 1
    with SessionLocal() as db:
        from app.models import Position

        p = db.get(Position, pid)
        assert str(p.logistics_params[code]["value"]).startswith("2200")
        assert p.tech_params[code]["value"] == p.logistics_params[code]["value"]
    _ok(
        client.post(
            url,
            headers=h,
            json={
                "revision": 4,
                "action": "draft",
                "terms": True,
                "items": [
                    {"key": "common.width", "value": "2300", "file": "update.xlsx"}
                ],
            },
        )
    )
    x = _ok(client.get(path, headers=h))
    assert not x["undo"] and any("изменился источник" in msg for msg in x["impacts"])


def test_working_selection_isolated(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import PositionTechParam

    api, _, a, _ = fixture(client)
    h = H(MGR)
    pid = _ok(
        client.post(
            api.removesuffix("/technical") + "/positions",
            headers=h,
            json={
                "machine_type": "ПДМ",
                "model": "",
                "qty": 1,
                "unit_price": 0,
                "currency": "CNY",
            },
        ),
        201,
    )["id"]
    with SessionLocal() as db:
        db.add(
            PositionTechParam(
                position_id=pid,
                no=1,
                name_ru="Ширина",
                section="Размеры",
                unit="мм",
                required=True,
            )
        )
        db.commit()
    url = api + "/" + pid
    path = url + "/calculation"

    def post(**data):
        return _ok(client.post(url, headers=h, json=data))

    def read():
        return _ok(client.get(path, headers=h))

    def save(p, **data):
        return client.post(
            path,
            headers=h,
            json={"revision": p["revision"], "token": p["token"], **data},
        )

    post(
        action="setup",
        revision=0,
        profile="lhd-bev",
        recipient=a["id"],
        details=dict(brand="Test", country="CN", site="A"),
    )

    def draft(rev, value):
        post(
            action="draft",
            terms=rev > 1,
            revision=rev,
            items=[
                dict(
                    key="common.width",
                    value=value,
                    file="Demo.xlsx · H8",
                    quote="Ширина | " + value,
                )
            ],
        )

    draft(1, "2200 мм")
    p = read()
    assert p["drafts"] == 1 and p["working"] == 0
    key = next(i["key"] for i in p["fields"] if i["state"] == "draft")
    for invalid in [[], [key, key], [key, "model"], ["factory_id"], None]:
        assert save(p, work_keys=invalid).status_code in (409, 422)
    assert read() == p
    _ok(save(p, work_keys=[key]))
    assert save(p, work_keys=[key]).status_code == 409
    q = read()
    assert (
        q["working"] == 1
        and q["pending"] == p["pending"]
        and q["missing"] == p["missing"]
    )
    data = next(
        x for x in _ok(client.get(api, headers=h))["positions"] if x["id"] == pid
    )["data"]
    assert "_work_set" not in data
    row = next(x for x in data["rows"] if x["key"] == "common.width")
    assert not row["offer"] and not row["contract"] and not row["answer"]["confirmed"]
    _ok(save(q, undo=True))
    assert read()["fields"] == p["fields"]
    _ok(save(read(), work_keys=[key]))
    draft(read()["revision"], "2300 мм")
    assert read()["working"] == 0


def test_price_change_blocks_old_preview(client):  # noqa: F811
    api, url, _, _ = fixture(client)
    h = H(MGR)
    path = url + "/calculation"
    p = _ok(client.get(path, headers=h))
    root = api.removesuffix("/technical")
    _ok(
        client.patch(
            root + "/positions/" + url.split("/")[-1],
            headers=h,
            json=dict(unit_price=17),
        )
    )
    assert (
        client.post(
            path, headers=h, json={"token": p["token"], "revision": p["revision"]}
        ).status_code
        == 409
    )
    assert _ok(client.get(path, headers=h))["token"] != p["token"]


def test_quote_only_for_own_machine_and_no_selection(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import FactoryOffer

    api, url, a, b = fixture(client)
    pid = url.split("/")[-1]
    deal_id = api.split("/")[-2]
    path = url + "/calculation"
    with SessionLocal() as db:
        offers = []
        for fields in [
            {},
            {"factory_id": b["id"]},
            {"source_position_id": None},
            {"model": "Alpha2"},
            {"basis": "EXW"},
            {"status": "rejected"},
        ]:
            data = {
                "deal_id": deal_id,
                "source_position_id": pid,
                "factory_id": a["id"],
                "model": "Alpha",
                "currency": "CNY",
                "basis": "FCA",
                "status": "answered",
                "unit_price": 1920,
            }
            offers.append(FactoryOffer(**{**data, **fields}))
        db.add_all(offers)
        db.commit()
        ids = [x.id for x in offers]
    assert not _ok(client.get(path, headers=H(MGR)))["quotes"]
    p = _ok(client.get(path, headers=H(GD)))
    quotes = {q["id"]: q for q in p["quotes"]}
    assert set(ids).intersection(quotes) == {ids[0], ids[4]}

    def trial(i):
        return client.post(
            path + "/trial",
            headers=H(GD),
            json={
                "revision": p["revision"],
                "token": p["token"],
                "offer": ids[i],
                "updated": quotes[ids[i]]["updated"],
                "price": 1920,
            },
        )

    assert trial(0).status_code == 200
    assert trial(4).status_code == 409
    with SessionLocal() as db:
        offer = db.get(FactoryOffer, ids[0])
        assert (
            offer.status == "answered"
            and db.get(FactoryOffer, ids[1]).status == "answered"
        )
        offer.unit_price = 2000
        db.commit()
    assert trial(0).status_code == 409
