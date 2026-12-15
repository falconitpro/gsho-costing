from openpyxl import Workbook

from app.services import tech_archive as arc


def test_legacy(tmp_path):
    book = Workbook()
    book.active.title = "Data"
    book.active.append(["Параметр", "Ответ завода"])
    book.active.append(["Ширина", "2200 мм"])
    book.active.append(["Длина", "4200 мм", "=2+3"])
    path = tmp_path / "A.xlsx"
    book.save(path)
    record = arc.workbook(path, path.name, "sha")
    archive = {path.name: record}
    ans = {
        "file": "A.xlsx · Data · A2 → B2",
        "value": "2200 мм",
        "origin": "draft",
        "evidence": "Ширина | 2200 мм",
    }
    row = {"key": "w", "name": "Ширина", "unit": "мм", "answer": ans}

    def check(files, other=None):
        group = arc.addresses({"w": row, "x": other or {}})
        return arc.recover(row, files, group, set())[1]

    assert check(archive)["kind"] == "archive"
    assert check({})["kind"] == "quote"
    assert not check({path.name: "Недоступен"})
    other = dict(row, key="x", answer=dict(ans, file="A.xlsx · Data · B2"))
    assert check(archive, other)["links"] == 2
    assert not check({}, other)
    assert not check(archive, dict(other, unit="кг"))
    assert not check(archive, dict(other, critical=True))
    assert not check(archive, dict(other, requirement="не более 2000 мм"))
    ans["evidence"] = "Ширина | 2300 мм"
    assert not check({}) and not check(archive)
    ans["evidence"] = ""
    assert not check({}) and check(archive)
    ans["file"] = "A.xlsx · Data · A1 → B2"
    assert not check(archive)
    ans.update(file="A.xlsx · Data · A3 → B3", value="4200 мм")
    row["name"] = "Длина"
    assert not check(archive)


def test_reservations():
    from app.services.tech_working import reservation

    for text in [
        "Согласовывается с заказчиком",
        "Производитель, назначенный заводом",
        "Ключи и пр.",
        "12/24 В",
    ]:
        assert reservation("Ответ", text, False)
    assert reservation("Количество мест", "1 шт", True)
    assert not reservation("Количество мест", "1 шт", False)
    assert not reservation("Обороты номинальные / пиковые", "350/700", False)


def test_storage_checks(tmp_path, monkeypatch):
    from shutil import copyfile
    from types import SimpleNamespace

    path = tmp_path / "Demo.xlsx"
    book = Workbook()
    book.active.append(["Параметр", "Ответ завода"])
    book.active.append(["Ширина", "100 мм"])
    book.save(path)
    att = SimpleNamespace(
        file_name=path.name,
        size=path.stat().st_size,
        sha256=arc.sha256(path.read_bytes()).hexdigest(),
        storage_path=path,
        scan_status="legacy_unscanned",
    )
    files = [att]
    db = SimpleNamespace(scalars=lambda _: files)
    monkeypatch.setattr(
        arc.adapters, "storage", lambda: SimpleNamespace(download=copyfile)
    )

    def read():
        return arc.collect(
            db,
            SimpleNamespace(id="m", deal_id="d"),
            {
                "w": {
                    "answer": {"origin": "draft", "file": "Demo.xlsx · Sheet · A2 → B2"}
                }
            },
        )[path.name]

    assert "проверки" in read()
    att.scan_status = "clean"
    assert read()[0] == att.sha256
    files.append(SimpleNamespace(file_name=path.name, sha256="other"))
    assert "версии" in read()
    files.pop()
    att.sha256 = "wrong"
    assert "сумма" in read()


def create_machine(client, api, h, a):  # noqa: F811
    from app.db import SessionLocal
    from app.models import PositionTechParam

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

    def post(**data):
        return _ok(client.post(url, headers=h, json=data))

    post(
        action="setup",
        revision=0,
        profile="lhd-bev",
        recipient=a["id"],
        details={"brand": "Test", "country": "CN", "site": "A"},
    )

    def draft(rev, value):
        post(
            action="draft",
            terms=rev > 1,
            revision=rev,
            items=[
                {
                    "key": "common.width",
                    "value": value,
                    "file": "Demo.xlsx · H8",
                    "quote": "Ширина | " + value,
                }
            ],
        )

    draft(1, "2200 мм")
    return pid


from tests.test_api_flow import LOG, MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_two_machines(client):  # noqa: F811
    api, _, a, _ = fixture(client)
    h = H(MGR)
    ids = sorted(create_machine(client, api, h, a) for _ in range(2))

    def read():
        return [
            _ok(client.get(api + "/" + pid + "/calculation", headers=h)) for pid in ids
        ]

    def parts(plans):
        return [
            {
                "pid": pid,
                "revision": p["revision"],
                "token": p["token"],
                "keys": [x["key"] for x in p["fields"] if x["state"] == "draft"],
            }
            for pid, p in zip(ids, plans, strict=True)
        ]

    def send(items, undo=False, user=MGR):
        return client.post(
            api + "/batch/working", headers=H(user), json={"parts": items, "undo": undo}
        )

    before = read()
    x, y = parts(before)
    assert x["keys"] and y["keys"]
    assert send([x, y], user=LOG).status_code in (403, 404)
    for bad in [
        x,
        dict(y, keys=[]),
        dict(y, keys=["model"]),
        dict(y, token="0" * 64),
        dict(y, revision=1),
    ]:
        assert send([x, bad]).status_code in (400, 409, 422)
    assert read() == before
    assert _ok(send([y, x]))["fields"] == 2
    after = read()
    assert all(p["working"] == 1 and p["batch"]["positions"] == ids for p in after)
    q = after[0]
    assert (
        client.post(
            api + "/" + ids[0] + "/calculation",
            headers=h,
            json={"undo": True, "token": q["token"], "revision": q["revision"]},
        ).status_code
        == 409
    )
    assert read() == after
    _ok(send(parts(after), True))
    assert [p["fields"] for p in read()] == [p["fields"] for p in before]
