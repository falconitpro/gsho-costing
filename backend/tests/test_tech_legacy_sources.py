from copy import deepcopy

import pytest
from app.db import SessionLocal
from app.models import TechnicalRevision as Rev
from app.services import tech_legacy_sources as legacy

from tests.test_api_flow import MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


@pytest.mark.parametrize(
    "change",
    [
        {"revision": 1},
        {"series": "other"},
        {"manufacturer": "other"},
        {"recipient": "other"},
        {"profile": "other"},
    ],
)
def test_no_bridge(change):
    scope = {"series": "s", "recipient": "r", "manufacturer": "m", "profile": "p"}
    head = dict(scope, revision=3, action="draft", matching=["a"])
    prior = dict(scope, revision=2, action="setup", matching=[])
    assert legacy.trace(scope, 3, ["a"], [head, prior]) == {"a": 3}
    assert not legacy.trace(scope, 3, ["a"], [head, dict(prior, **change)])
    assert not legacy.trace(scope, 3, ["a"], [dict(head, action="grid"), prior])
    assert not legacy.trace(scope, 3, ["a"], [head])


def test_legacy_read_and_write(client):  # noqa: F811
    api, url, *_ = fixture(client)
    pid = url.split("/")[-1]
    h = H(MGR)

    def rows():
        pos = _ok(client.get(api, headers=h))["positions"][0]
        return {r["key"]: r for r in pos["data"]["rows"]}

    with SessionLocal() as db:
        start = db.get(Rev, (pid, 2))
        s = deepcopy(start.snapshot)
        for version in range(3, 37):
            if version in (3, 5):
                key = "common.width" if version == 3 else "common.clearance"
                s["rows"][key]["answer"] = {
                    "value": "2300 мм" if version == 3 else "400 мм",
                    "evidence": "Лист 1",
                    "file": "demo.xlsx · Техника 参数 · B7 → H7 · Размеры",
                    "by": "Test",
                    "origin": "draft",
                    "confirmed": False,
                }
            db.add(
                Rev(
                    position_id=pid,
                    revision=version,
                    actor=start.actor,
                    author="Test",
                    action="draft" if version in (3, 5) else "decision",
                    snapshot=deepcopy(s),
                )
            )
        db.commit()
    data = rows()
    a, b = data["common.width"], data["common.clearance"]
    assert (
        a["source_group"]
        and b["source_group"]
        and a["source_group"] != b["source_group"]
    )
    assert a["document"].endswith("v3") and b["document"].endswith("v5")
    assert rows()["common.width"]["source_group"] == a["source_group"]
    with SessionLocal() as db:
        assert db.get(Rev, (pid, 36)).snapshot == s
        assert db.get(Rev, (pid, 37)) is None
    body = {
        "pid": pid,
        "revision": 36,
        "bulk": True,
        "reviewed": True,
        "document": a["document"],
        "source_id": a["source_group"],
        "edits": [{"key": r["key"], "confirm": "document"} for r in (a, b)],
    }

    def send(payload, expected):
        res = client.post(api + "/batch/grid", headers=h, json=[payload])
        assert res.status_code == expected, res.text

    send(body, 409)
    body["edits"] = body["edits"][:1]
    send(dict(body, source_id=""), 409)
    send(dict(body, source_id=b["source_group"]), 409)
    send(dict(body, document=b["document"]), 409)
    send(body, 200)
    send(body, 409)
    now = rows()
    assert (
        now["common.width"]["answer"]["confirmed"] and not now["common.width"]["offer"]
    )
    assert not now["common.clearance"]["answer"]["confirmed"]
    assert now["common.clearance"]["source_group"] == b["source_group"]


def test_projection_rejects_incomplete_or_risky(monkeypatch):
    s = {"series": "demo", "manufacturer": "a", "recipient": "b", "profile": "p"}
    row = {
        "key": "a",
        "name": "Размер",
        "requirement": "",
        "unit": "мм",
        "document": "demo.xlsx",
        "bulk_reason": "",
        "answer": {
            "origin": "draft",
            "file": "demo.xlsx · Лист · H2, H3",
            "value": "200 мм",
        },
    }

    def history(db, pid, revision, keys):
        yield dict(s, revision=3, action="draft", matching=keys)
        yield dict(s, revision=2, action="setup", matching=[])

    monkeypatch.setattr(legacy, "history_pages", history)
    for change in [
        {"bulk_reason": "Оговорка"},
        {"previous": {"value": "1"}},
        {"insight": "review"},
        {"answer": dict(row["answer"], file="demo.xlsx")},
        {"answer": dict(row["answer"], file="demo.xlsx · Лист · ?")},
        {"answer": dict(row["answer"], confirmed=True)},
        {"answer": dict(row["answer"], upload="actual")},
        {"preliminary": {"result": "mismatch"}},
        {"key": "id.site"},
    ]:
        view = dict(s, rows=[dict(row, **change)])
        assert not legacy.project(None, "p", 3, view)["rows"][0].get("source_group")
    view = dict(
        s,
        rows=[
            row,
            dict(
                row,
                key="b",
                answer=dict(row["answer"], file="demo.xlsx · Другой · H2, H3"),
            ),
        ],
    )
    legacy.project(None, "p", 3, view)
    assert row["source_group"] != view["rows"][1]["source_group"]
