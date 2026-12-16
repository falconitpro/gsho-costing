import json
from copy import deepcopy
import pytest
from app.services import (
    tech_pilot as pilot,
    tech_pilot_queue as queue,
    tech_neighbors as neighbors,
)
from tests.test_api_flow import GD, CD, MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


class Model:
    def __init__(self):
        self.calls = []

    def complete_json(self, system, data, **kw):
        batch = json.loads(data)
        self.calls.append(batch)
        assert not any(
            x in data + system
            for x in ["12345", "SECRET", "mine.xlsx", "alpha@", "common.width"]
        )
        return {"rows": [[i, x[-1][0], 2, 1] for i, x in enumerate(batch)]}


def row(value):
    return dict(
        key="common.width",
        name="SECRET",
        unit="мм",
        requirement="",
        answer=dict(value=value, file="mine.xlsx"),
    )


def test_privacy_reuse_and_audit():
    rows = {
        "common.width": row("12345 мм"),
        "b": row("12345 мм"),
        "secret": dict(internal=True),
    }
    orig = deepcopy(rows)
    model = Model()
    result = pilot.build(rows, {}, lambda: model)
    assert result["ai"] == 2 and len(model.calls[0]) == 1
    cached = pilot.build(rows, result["cache"], lambda: model)
    assert cached["reused"] == 1 and cached["newGroups"] == 0
    assert {x["aiOrigin"] for x in cached["items"]} == {"cache"}
    assert {x["aiOrigin"] for x in result["items"]} == {"model"}
    assert rows == orig and len(model.calls) == 1
    result["items"][0]["draft"] = "injected"
    assert pilot.audit_draft(rows, result["items"])
    rows["b"] = row("")
    result = pilot.build(rows, result["cache"], lambda: model)
    assert (
        len(model.calls) == 2
        and len(model.calls[-1]) == 1
        and result["counts"]["missing"] == 1
    )


@pytest.mark.parametrize(
    "bad",
    [
        {},
        None,
        {"rows": [[False, 0, 1, 1]]},
        {"rows": [[0, 3, 2, 2]]},
        {"rows": [[0, 0, 1, 0], [0, 0, 1, 0]]},
        {"rows": [[0, 0, -1, 0]]},
        {"rows": [], "value": "injected"},
    ],
)
def test_fallback(bad):
    class Invalid:
        def complete_json(self, *args, **kw):
            return bad

    result = pilot.build({"a": row("12345 мм")}, {}, Invalid)
    assert (
        result["failed"]
        and result["ai"] == 0
        and result["items"][0]["draft"] == "12345 мм"
    )
    assert not result["items"][0]["offer"]


def test_numbers_and_versions():
    rows = {
        k: row(v)
        for k, v in zip(
            ["battery.voltage", "battery.capacity", "battery.energy"],
            ["500 В", "400 А·ч", "199 кВт·ч"],
            strict=True,
        )
    }
    assert "200.000" in pilot.engineering(rows)[0]
    rows["battery.capacity"]["answer"]["round"] = 2
    assert not pilot.engineering(rows)
    assert "доля" in pilot.explain("КПД", "0,95 %")
    assert "граница" in pilot.explain("Температура", "от −20 до +50")
    assert "Составной" in pilot.explain("Момент", "500 Н·м / 30 с")


def test_profile_only():
    name = "Поперечный габарит"
    items = [dict(name=name)]
    rows = {"common.width": dict(name="Ширина")}
    memory = {neighbors.alias_id("truck", name): "common.width"}
    neighbors.proposals(items, rows, "lhd", memory)
    assert not items[0].get("suggestions")
    neighbors.proposals(items, rows, "truck", memory)
    assert items[0]["suggestions"][0]["key"] == "common.width" and not items[0].get(
        "key"
    )


def test_queue_and_policy(client, monkeypatch):  # noqa: F811
    from app.db import SessionLocal
    from app.services.technical_case import latest

    api, url, _, _ = fixture(client)
    pid = url.split("/")[-1]
    model = Model()
    monkeypatch.setattr(queue.ai_gateway, "llm_for", lambda *args: model)

    def read():
        return _ok(client.get(url + "/pilot?revision=2", headers=H(MGR)))

    def change(mode, user):
        return client.post(
            url + "/pilot-config",
            headers=H(user),
            json=dict(version=read()["version"], revision=2, mode=mode),
        )

    def run():
        with SessionLocal() as db:
            j = db.get(queue.Job, pid)
            assert j.revision == 2
            return queue.analyze(db, j)

    with SessionLocal() as db:
        before = deepcopy(latest(db, pid).snapshot)
    assert read()["state"] == "pending" and not run()["ai"]
    assert change("ai", CD).status_code == 403
    assert (
        client.post(url + "/pilot", headers=H(MGR), json={"revision": 1}).status_code
        == 409
    )
    _ok(change("ai", GD))
    try:
        assert not run()["ai"] and not model.calls
        _ok(client.post(url + "/pilot", headers=H(MGR), json={"revision": 2}))
        assert run()["ai"] and model.calls
        _ok(change("off", GD))
        assert not run()["ai"]
        _ok(client.post(url + "/pilot", headers=H(MGR), json={"revision": 2}))
        assert not run()["ai"]
    finally:
        _ok(change("local", GD))
    with SessionLocal() as db:
        assert latest(db, pid).snapshot == before


def test_t15_t19_t20_worker_and_status(client, monkeypatch):  # noqa: F811
    """Interrupt a synthetic run between physical calls, and before publication."""
    from app.db import SessionLocal
    from app.services.technical_case import latest, fingerprint

    api, url, _, _ = fixture(client)
    pid = url.split("/")[-1]
    h = H(MGR)

    def status():
        return _ok(client.get(url + "/pilot?revision=2", headers=h))

    def change(mode):
        _ok(
            client.post(
                url + "/pilot-config",
                headers=H(GD),
                json={"revision": 2, "version": status()["version"], "mode": mode},
            )
        )

    def schedule():
        _ok(client.post(url + "/pilot", headers=h, json={"revision": 2}))

    with SessionLocal() as db:
        before = deepcopy(latest(db, pid).snapshot)
        pos = db.get(queue.Position, pid)
        price = pos.unit_price
        base = fingerprint(pos)
    model = Model()
    monkeypatch.delenv("TECH_PILOT_RECOVERY", raising=False)
    change("semantic")
    try:
        schedule()
        with SessionLocal() as db:
            job = db.get(queue.Job, pid)
            args = [pid, job.ticket, 2, job.actor, queue.policy(db)["version"], base]
            for index, invalid in (
                (1, "changed"),
                (2, 1),
                (3, "invalid"),
                (4, "old"),
                (5, "changed"),
            ):
                altered = list(args)
                altered[index] = invalid
                with pytest.raises(queue.Cancelled):
                    queue.ensure_current(db, *altered)
            with monkeypatch.context() as m:
                m.setattr(queue, "actor", lambda *a: None)
                with pytest.raises(queue.Cancelled):
                    queue.ensure_current(db, *args)

        class Replace:
            def complete_json(self, *args, **kw):
                schedule()
                return model.complete_json(*args, **kw)

        monkeypatch.setattr(queue.ai_gateway, "llm_for", lambda *a: Replace())
        queue.process_ticket(pid, args[1])
        assert len(model.calls) == 1 and status()["state"] == "pending"

        class Bad:
            def complete_json(self, *args, **kw):
                return {"rows": []}

        monkeypatch.setattr(queue.ai_gateway, "llm_for", lambda *a: Bad())
        with SessionLocal() as db:
            ticket = db.get(queue.Job, pid).ticket
        queue.process_ticket(pid, ticket)
        data = status()
        assert data["state"] == "done" and data["failed"] and "cache" not in data
        report = data["validation"]
        assert report["outcome"] == "fallback"
        assert "terms" in report["stages"] and "second" in report["stages"]
        assert report["stages"]["codes"]["extraCalls"] == 0
        with SessionLocal() as db:
            assert (
                latest(db, pid).snapshot == before
                and db.get(queue.Position, pid).unit_price == price
            )
            job = db.get(queue.Job, pid)
            job.result = {k: v for k, v in job.result.items() if k != "validation"}
            db.commit()
        assert "validation" not in status() and status()["state"] == "done"
        monkeypatch.setenv("TECH_PILOT_RECOVERY", "1")

        class Recover(Model):
            def complete_json(self, system, user, **kw):
                if "choices" in system:
                    return {"choices": [[k, 0] for k in json.loads(user)]}
                result = super().complete_json(system, user, **kw)
                if len(self.calls) == 1:
                    result["rows"][0][1] = 99
                return result

        model = Recover()
        monkeypatch.setattr(queue.ai_gateway, "llm_for", lambda *a: model)
        schedule()
        with SessionLocal() as db:
            ticket = db.get(queue.Job, pid).ticket
        queue.process_ticket(pid, ticket)
        data = status()
        assert data["state"] == "done" and not data["failed"] and data["ai"] > 0
        codes = data["validation"]["stages"]["codes"]
        assert codes["extraCalls"] == codes["recovered"] == 1
        assert model.calls[-1] == [model.calls[0][0]]
        with SessionLocal() as db:
            assert latest(db, pid).snapshot == before
        assert _ok(client.get(api, headers=h))["positions"][0]["revision"] == 2
    finally:
        change("local")


def test_independent_passes_and_interrupted_worker(client, monkeypatch):  # noqa: F811
    from app.db import SessionLocal
    from app.services import tech_semantics as sem, tech_resolution as resolution

    _, url, _, _ = fixture(client)
    pid = url.split("/")[-1]
    h = H(MGR)

    def status():
        return _ok(client.get(url + "/pilot?revision=2", headers=h))

    def config(user, **kwargs):
        return client.post(
            url + "/pilot-config",
            headers=H(user),
            json=dict(version=status()["version"], revision=2, **kwargs),
        )

    def post(**kwargs):
        return client.post(url + "/pilot", headers=h, json=dict(revision=2, **kwargs))

    def work():
        with SessionLocal() as db:
            ticket = db.get(queue.Job, pid).ticket
        queue.process_ticket(pid, ticket)
        return status()

    calls = []
    failure = ["codes"]

    class Mock:
        def complete_json(self, system, user, **kw):
            data = json.loads(user)
            if isinstance(data, list):
                calls.append("codes")
                return dict(
                    rows=[]
                    if failure[0] == "codes"
                    else [[i, r[-1][0], 0, 0] for i, r in enumerate(data)]
                )
            stage = "first" if next(iter(data)).startswith("A") else "second"
            calls.append(stage)
            if failure[0] == stage:
                raise RuntimeError("SENSITIVE")
            return dict(choices=[[tag, 0] for tag in data])

    monkeypatch.delenv("TECH_PILOT_RECOVERY", raising=False)
    monkeypatch.setattr(queue.ai_gateway, "llm_for", lambda *a: Mock())
    actual = resolution.resolve

    def force_review(result, *args):
        actual(result, *args)
        for item in result["items"]:
            item["route"] = "review"

    monkeypatch.setattr(resolution, "resolve", force_review)
    monkeypatch.setattr(sem, "context", lambda row: [["масса"], [], [], []])
    assert config(CD, reserve=True).status_code == 403
    _ok(config(GD, mode="semantic"))
    try:
        _ok(post())
        d = work()
        assert d["failed"] and not d["ai"] and d["semanticStats"]["accepted"] > 0
        assert calls[-2:] == ["first", "second"] and d["continuation"]
        token = d["continuation"]
        calls.clear()
        failure[0] = None
        _ok(post(continuation=token))
        assert post(continuation=token).status_code == 409
        d = work()
        assert not d["failed"] and set(calls) == {"codes"} and "continuation" not in d
        assert post(continuation=token).status_code == 409
        # Invalidate scope and break the second pass after the first checkpoint commits.
        _ok(config(GD, mode="semantic"))
        failure[0] = "second"
        _ok(post())
        d = work()
        assert d["state"] == "error" and "SENSITIVE" not in str(d)
        assert "_carry" not in d and "cache" not in d
        calls.clear()
        failure[0] = None
        _ok(post(continuation=d["continuation"]))
        d = work()
        assert calls == ["second"] and d["page"]["resumed"] == 1
        assert (
            d["validation"]["outcome"] == "complete"
            and "_scope" not in d
            and "_carry" not in d
        )
        assert config(GD, reserve=True).status_code == 409
        monkeypatch.setenv("TECH_PILOT_RECOVERY", "1")
        _ok(config(GD, reserve=True))
        assert _ok(client.get(url + "/pilot?revision=2", headers=H(GD)))[
            "reserveApproved"
        ]
        _ok(config(GD, reserve=False))
        calls.clear()
        _ok(post())
        with SessionLocal() as db:
            job = db.get(queue.Job, pid)
            job.result = dict(job.result, _started=True)
            db.commit()
        interrupted = work()
        assert (
            interrupted["reason"] == "INTERRUPTED"
            and not calls
            and interrupted["continuation"]
        )
    finally:
        _ok(config(GD, mode="local"))
