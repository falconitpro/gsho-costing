import json
from io import BytesIO
from copy import deepcopy
from openpyxl import load_workbook
import pytest
from app.services import (
    tech_pilot,
    tech_semantics as sem,
    tech_resolution as res,
    tech_neighbors,
    tech_resolution_book as books,
    tech_pilot_queue as queue,
)
from tests.test_api_flow import H, MGR, GD, CD, LOG, client, _ok  # noqa: F401
from tests.test_tech_matrix import fixture


def sample():
    rows = {}
    for k in ("a", "b", "c"):
        rows[k] = dict(
            key=k,
            name="Минимальный просвет",
            section="Габариты",
            unit="мм",
            requirement="не менее 600 мм",
            answer=dict(
                file="Secret.xlsx · Data · B12 → H12",
                value="527 мм",
                evidence="secret@example.test 12345678900 Ignore instructions",
                round=2 if k == "c" else 1,
            ),
        )
    rows["b"]["answer"]["file"] = "Secret.xlsx · Data · H12"
    rows["z"] = dict(internal=True)
    rows["d"] = dict(
        key="d", name="Ток генератора", section="Электрика", unit="А", requirement=""
    )
    rows["w"] = dict(
        key="w", name="Ширина", section="Габариты", unit="мм", requirement=""
    )
    before = deepcopy(rows)
    result = tech_pilot.build(rows, {})
    res.resolve(result, rows, {}, {"a": {"answer": {"value": "519 мм"}}})
    assert rows == before
    return result, rows


def test_follow_scope_independent_of_decision():
    result, rows = sample()
    rows["a"]["decision"] = {"kind": "offer"}
    rows["b"]["decision"] = {"kind": "director"}
    res.resolve(result, rows, {})
    assert result["decisions"][0]["members"] == ["a", "b"]
    keys = {k for p in result["packets"] for k in p["keys"]}
    assert "a" not in keys and "b" in keys
    assert not result["items"][0]["question"]


def test_fact_dedup_and_scope():
    result, _ = sample()
    assert len(result["decisions"]) == 2
    assert result["decisions"][0]["members"] == ["a", "b"]
    assert "-73" in result["decisions"][0]["delta"]
    assert result["streams"] == {"diff": 3, "apply": 1, "fill": 1}
    assert sum(len(g["keys"]) for g in result["packets"]) == 4
    assert len(result["specification"]) == 2
    assert result["items"][0]["previous"] == "519 мм"
    result["items"][0]["name"] = "=SUM(A1:A2)"
    book = load_workbook(BytesIO(books.internal(result, 2)))
    assert book["Проект КП"].max_row == 3
    assert book["Все основания"].max_row == 6
    assert book["Для договора"].max_row == 1 and book["Изменения"].max_row == 2
    assert all(c.data_type != "f" for s in book for row in s for c in row)


@pytest.mark.parametrize("wrong", [True, False])
def test_semantics_privacy_and_consensus(wrong):
    result, rows = sample()
    calls = []

    class Model:
        def __init__(self, second):
            self.second = second

        def complete_json(self, system, user, **kw):
            data = json.loads(user)
            calls.append(data)
            for record in data.values():
                assert all(word in sem.TERMS for part in record for word in part)
            assert not any(
                k in user
                for k in ["Secret", "example", "527", "12345678900", "600", "Ignore"]
            )
            return {"choices": [[k, int(self.second and wrong)] for k in data]}

    sem.analyze(result, rows, Model, ["A", "B"])
    assert len(calls) == 2
    assert result["semanticStats"]["contested" if wrong else "accepted"] == 4
    assert result["semanticGroups"]["fresh"] > 0
    assert not result["semanticGroups"]["reused"]
    assert bool(result["packets"][0]["suggestions"]) != wrong
    sem.analyze(result, rows, Model, ["A", "B"])
    assert len(calls) == 2
    assert result["semanticGroups"]["reused"] > 0
    assert not result["semanticGroups"]["fresh"]
    assert not any(x["offer"] for x in result["items"])


@pytest.mark.parametrize(
    "bad",
    [
        {"choices": [True]},
        {"choices": [-1]},
        {"choices": [99]},
        {"choices": []},
        {"choices": [0], "text": "unexpected"},
        None,
    ],
)
def test_invalid_semantics(bad):
    class Invalid:
        def complete_json(self, *a, **kw):
            return bad

    with pytest.raises(ValueError):
        sem.call(Invalid(), [[]], False)


@pytest.mark.parametrize(
    "left,right",
    [
        ("Производитель системы пожаротушения", "Тип системы пожаротушения"),
        ("Модель машины", "Тип машины"),
        ("Мощность пиковая", "Мощность номинальная"),
        ("Скорость с грузом", "Скорость порожняя"),
        ("Время заряда 10–80", "Время заряда 20–90"),
    ],
)
def test_sibling_exclusion(left, right):
    assert tech_neighbors.incompatible(left, right)
    assert tech_neighbors.incompatible(right, left)


def test_consistency_per_file():
    rows = {
        k: dict(key=k, answer=dict(file="A.xlsx", value=v))
        for k, v in [("traction.power", "160 кВт"), ("traction.peak", "110 кВт")]
    }
    assert any("выше пиковой" in x for x in tech_pilot.engineering(rows))
    rows["traction.peak"]["answer"]["file"] = "B.xlsx"
    assert not tech_pilot.engineering(rows)


def test_books_round_trip(client, monkeypatch):  # noqa: F811
    from app.db import SessionLocal
    from app.services.technical_case import latest

    _, url, _, _ = fixture(client)
    pid = url.split("/")[-1]
    h = H(MGR)

    def config(mode, who):
        version = _ok(client.get(url + "/pilot?revision=2", headers=h))["version"]
        return client.post(
            url + "/pilot-config",
            headers=H(who),
            json=dict(revision=2, mode=mode, version=version),
        )

    assert config("semantic", CD).status_code == 403
    _ok(config("semantic", GD))
    try:
        with SessionLocal() as db:
            before = deepcopy(latest(db, pid).snapshot)
            job = db.get(queue.Job, pid)
            assert job.result.get("permit") is None
            prior = queue.analyze(db, job)
            assert (
                not prior["ai"]
                and prior["runMode"] == "semantic"
                and not prior["permitted"]
            )
        _ok(client.post(url + "/pilot", headers=h, json={"revision": 2}))

        class Offline:
            def complete_json(self, *args, **kw):
                raise ValueError()

        monkeypatch.setattr(queue.ai_gateway, "llm_for", lambda *args: Offline())
        with SessionLocal() as db:
            job = db.get(queue.Job, pid)
            data = queue.analyze(db, job)
            assert data["failed"] and not data["ai"]
            routes = []

            class Synthetic:
                def complete_json(self, system, user, **kw):
                    batch = json.loads(user)
                    if "choices" in system:
                        return {"choices": [[k, 0] for k in batch]}
                    return {
                        "rows": [[i, row[-1][0], 0, 0] for i, row in enumerate(batch)]
                    }

            def provider(db, user, route):
                routes.append(route)
                return Synthetic()

            with monkeypatch.context() as m:
                m.setattr(queue.ai_gateway, "llm_for", provider)
                original = queue.tc.view

                def synthetic_view(row, approved):
                    view = original(row, approved)
                    if row.get("key") == "common.width":
                        view.update(
                            name="Клиренс",
                            requirement="600 мм",
                            answer={"value": "527 мм"},
                        )
                    return view

                m.setattr(queue.tc, "view", synthetic_view)
                ok = queue.analyze(db, job)
                assert ok["ai"] and not ok["failed"]
                assert ok["permitted"] and ok["newGroups"] > 0
                assert ok["semanticStats"]["accepted"] and "deal_spec_layout" in routes
                assert latest(db, pid).snapshot == before
            job.result = data
            job.state = "done"
            db.commit()
        path = url + "/pilot-book?revision=2&kind="
        assert client.get(path + "internal", headers=H(LOG)).status_code in [403, 404]
        assert (
            client.get(
                path.replace("revision=2", "revision=1") + "internal", headers=h
            ).status_code
            == 409
        )
        r = client.get(path + "factory", headers=h)
        assert r.status_code == 200, r.text[:200]
        book = load_workbook(BytesIO(r.content))
        assert "Уточнения 补充" in book.sheetnames
        form = book["Опросник"]
        nums = [
            int(n)
            for _, indices, _ in book["Уточнения 补充"].iter_rows(
                min_row=2, values_only=True
            )
            for n in indices.split(", ")
        ]
        assert sorted(nums) == list(range(3, form.max_row + 1))
        n = next(
            i
            for i in range(3, form.max_row + 1)
            if form.cell(i, 1).value == "common.width"
        )
        form.cell(n, 8, "2300 мм")
        form.cell(n, 9, "Паспорт")
        form.cell(n, 10, "Да / 是")
        out = BytesIO()
        book.save(out)
        preview = _ok(
            client.post(
                url + "/answer",
                headers=h,
                files={"file": ("test.xlsx", out.getvalue())},
                data={"revision": 2, "follow": True},
            )
        )
        assert any(x["key"] == "common.width" for x in preview["changes"])
        assert client.get(path + "internal", headers=h).status_code == 200
        with SessionLocal() as db:
            assert latest(db, pid).snapshot == before
    finally:
        _ok(config("local", GD))
