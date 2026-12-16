"""CLIII–CLVII. Synthetic inputs only, no real provider."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.services import tech_pilot as pilot, tech_semantics as sem
from app.services.tech_choices import Traced
from app.services.ai_gateway import AiBlocked, Metered
from app.services.tech_validation import Recovery, strict_json, validate, DuplicateKey
from app.adapters.llm import LLMBadAnswer


def codes(n):
    return [[i, 0, 1, 2] for i in range(n)]


def check(rows, n=3):
    return validate({"rows": rows}, [[[0, 5]]] * n, "codes")


@pytest.mark.parametrize(
    "defect,reason",
    [
        ([1, "0", 0, 0], "VALUE_TYPE"),
        ([1, True, 0, 0], "VALUE_TYPE"),
        ([1, 0, 1.0, 0], "VALUE_TYPE"),
        ([1, 4, 1, 1], "QUESTION_FORBIDDEN"),
        ([1, 0, -1, 1], "COMMERCIAL_RANGE"),
        ([1, 0, 4, 1], "COMMERCIAL_RANGE"),
        ([1, 0, 0, 5], "CHECK_RANGE"),
        ([1], "ROW_SHAPE"),
        ([-1, 0, 0, 0], "INDEX_INVALID"),
        ([None, 0, 0, 0], "INDEX_INVALID"),
    ],
)
def test_t06_invalid_codes(defect, reason):
    data = codes(3)
    data[1] = defect
    result = check(data)
    assert list(result.good) == [0, 2] and result.violations[reason] == 1


def test_t04_t05_duplicates_shift():
    data = codes(40)
    data[12] = [7]
    result = check(data, 40)
    assert len(result.good) == 38
    assert result.bad == {7: "INDEX_DUPLICATE", 12: "INDEX_MISSING"}
    assert len(check(codes(3)[::-1]).good) == 3
    assert check(codes(4)[1:]).unsafe
    assert check(codes(3) + [[80, 1, 2, 3]]).good == check(codes(3)).good


def test_t07_json():
    with pytest.raises(DuplicateKey):
        strict_json('{"rows":[],"rows":[]}')
    with pytest.raises(LLMBadAnswer):
        strict_json("SENSITIVE")
    for v in ({"rows": [], "extra": 1}, {}, {"rows": None}, []):
        assert validate(v, [[]], "codes").unsafe


@pytest.mark.parametrize(
    "mode,sizes,ok",
    [
        ("normal", [40, 5], 45),
        ("once", [40, 5, 1], 45),
        ("always", [40, 5, 1, 1], 44),
        ("off", [40, 5], 44),
    ],
)
def test_t01_t02_t03_t18_t19_t22_truck(monkeypatch, mode, sizes, ok):
    rows = {
        str(i): dict(
            key=str(i),
            name="PRIVATE",
            unit="",
            requirement="",
            answer=dict(value="PRIVATE", file="PRIVATE"),
            group=i % 45,
        )
        for i in range(246)
    }
    original = deepcopy(rows)
    monkeypatch.setattr(
        pilot, "review", lambda r, l: ("fact", "other", str(r["group"]), [0, 5], "")
    )
    calls = []

    class Fake:
        def complete_json(self, system, user, **kw):
            assert "PRIVATE" not in user + system
            groups = [int(x[3]) for x in json.loads(user)]
            calls.append(groups)
            data = codes(len(groups))
            if 19 in groups and (
                mode == "always" or mode != "normal" and len(calls) == 1
            ):
                data[groups.index(19)][1] = 4
            return {"rows": data}

    r = pilot.build(rows, {}, Fake, recovery=Recovery(mode != "off"))
    assert rows == original and "PRIVATE" not in json.dumps(r["validation"])
    assert list(map(len, calls)) == sizes and all(x == [19] for x in calls[2:])
    assert r["newGroups"] == ok and r["pendingGroups"] == 45 - ok
    assert r["ai"] == sum(ok == 45 or row["group"] != 19 for row in rows.values())
    assert r["failed"] == (ok != 45)
    s = r["validation"]["stages"]["codes"]
    assert s["fresh"] == ok and s["recovered"] == int(mode == "once")
    if mode == "always":
        assert s["finalReasons"] == {"RETRY_EXHAUSTED": 1}
        assert s["initialReasons"] == {"QUESTION_FORBIDDEN": 1}


@pytest.mark.parametrize("case", ["short", "range", "second", "disagree", "cap", "off"])
def test_t08_to_t11_t17_loader(monkeypatch, case):
    count = 129 if case == "cap" else 116
    rows = {str(i): i % count for i in range(147)}
    r = dict(
        items=[dict(key=k, route="review") for k in rows],
        cache={},
        packets=[],
        failed=False,
        ai=393,
    )
    monkeypatch.setattr(sem, "context", lambda x: [[x], [], [], []])
    calls = [[], []]

    class Fake:
        def __init__(self, second):
            self.side = second

        def complete_json(self, system, user, **kw):
            groups = [x[0][0] for x in json.loads(user).values()]
            side = self.side
            calls[side].append(groups)
            vals = [int(side and case == "disagree")] * len(groups)
            if len(calls[side]) == 1:
                if not side and case in ("short", "off"):
                    vals.pop()
                elif case in ("range", "second") and side == (case == "second"):
                    vals[14] = 7
            return {
                "choices": [
                    [tag, v] for tag, v in zip(json.loads(user), vals, strict=False)
                ]
            }

    sem.analyze(r, rows, Fake, ["a", "b"], Recovery(case != "off"))
    assert r["ai"] == 393
    if case == "short":
        assert list(map(len, calls[0])) == [32, 32, 32, 20, 1]
        assert calls[0][-1] == [31]
    if case in ("range", "second"):
        assert calls[case == "second"][-1] == [14]
        assert len(calls[case != "second"]) == 4
    if case == "off":
        assert r["semanticGroups"]["missing"] == 1
        assert sum(map(len, calls[1])) == 115
    elif case == "cap":
        assert r["validation"]["stages"]["terms"]["finalReasons"] == {"STAGE_CAP": 1}
        assert r["semanticGroups"]["missing"] == 1
    else:
        assert (
            r["semanticStats"]["contested" if case == "disagree" else "accepted"] == 147
        )
        assert not r["failed"]
    assert all(len(pair) == 2 for pair in r["cache"].values())
    assert sum(r["semanticStats"].values()) == 147
    for stage in r["validation"]["stages"].values():
        assert stage["eligible"] == sum(
            stage[k] for k in ("fresh", "cached", "unresolved", "notAttempted")
        )


def test_t12_split_again():
    calls = []

    def fake(data, timeout):
        calls.append(data)
        return {"choices": [0] * (len(data) - int(len(calls) in (1, 3)))}

    pending = {i: i for i in range(32)}
    assert len(Recovery(True).run("terms", pending, 0, fake)) == 32
    assert list(map(len, calls)) == [32, 16, 16, 8, 8]
    assert calls[3] + calls[4] == calls[2]
    calls.clear()
    Recovery(True).run("terms", dict(list(pending.items())[:3]), 0, fake)
    assert calls[1] + calls[2] == [0, 1, 2] and len(calls[1]) == 2


def test_t13_budget():
    r = Recovery(True)
    pending = {i: i for i in range(128)}
    for stage in ("terms", "second"):
        r.run(stage, pending, 0, lambda data, t: {"choices": []})
        s = r.report["stages"][stage]
        assert s["primaryCalls"] == 4 and s["unresolved"] == 128
    assert r.extra == 8 and s["extraCalls"] == 0
    now = [0]
    r = Recovery(True, lambda: now[0])

    def slow(data, t):
        if t:
            assert t == 90
            now[0] += 90
        return {}

    r.run("terms", pending, 0, slow)
    assert r.extra == 1 and r.report["stages"]["terms"]["finalReasons"] == {
        "DEADLINE": 128
    }


@pytest.mark.parametrize(
    "exc,reason", [(AiBlocked, "PROVIDER_BLOCKED"), (TimeoutError, "TRANSPORT_ERROR")]
)
def test_t14_t21_stop(exc, reason):
    r = Recovery(True)

    def fail(*args):
        raise exc("PRIVATE")

    r.run("terms", dict.fromkeys(range(60)), 0, fail)
    assert len(r.report["events"]) == 1 and r.extra == 0
    stats = r.report["stages"]["terms"]
    assert stats["finalReasons"] == {reason: 60}
    assert stats["primaryCalls"] == int(exc is TimeoutError)
    assert "PRIVATE" not in json.dumps(r.report)
    with pytest.raises(RuntimeError):
        Recovery(True).run(
            "terms", {1: 1}, 0, lambda *a: (_ for _ in ()).throw(RuntimeError())
        )


def test_t16_cache(monkeypatch):
    rows = {"a": dict(key="a", name="test", answer={"value": "test"})}

    class Fake:
        def complete_json(self, system, user, **kw):
            return {"rows": [[0, json.loads(user)[0][-1][0], 1, 1]]}

    first = pilot.build(rows, {}, Fake)
    assert first["ai"] == 1
    assert pilot.build(rows, first["cache"], Fake)["reused"] == 1
    assert (
        pilot.build(rows, dict.fromkeys(first["cache"], [True, 1, 1]), Fake)[
            "newGroups"
        ]
        == 1
    )
    monkeypatch.setattr(sem, "context", lambda r: [["a"]])
    r = dict(cache={}, items=[dict(key="a", route="review")], packets=[])
    valid = lambda s: SimpleNamespace(
        complete_json=lambda p, u, **k: {"choices": [[tag, 0] for tag in json.loads(u)]}
    )
    sem.analyze(r, rows, valid, [])
    r["cache"] = dict.fromkeys(r["cache"], [0, False])
    sem.analyze(r, rows, valid, [])
    assert r["semanticGroups"] == dict(fresh=1, reused=0, missing=0)


def test_t07_metered_no_hidden_retry(monkeypatch):
    calls = []
    gateway = Metered(SimpleNamespace(timeout=180), None, None, "mock")

    def complete(*a, **kw):
        calls.append(gateway._inner.timeout)
        return SimpleNamespace(text="not json")

    monkeypatch.setattr(gateway, "complete", complete)
    trace = {}

    def invoke(data, t):
        model = Traced(lambda: gateway, trace, "terms")
        model.timeout = t
        return model.complete_json("system", "[]")

    r = Recovery(True)
    r.run("terms", {1: 1}, 0, invoke)
    assert len(calls) == 3 and calls[0] == 180 and calls[2] <= calls[1] <= 90
    assert trace["terms"]["replies"] == 3
    assert r.report["stages"]["terms"]["violations"] == {"JSON_INVALID": 3}
