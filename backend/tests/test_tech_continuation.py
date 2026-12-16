"""CLVIII–CLXIV. No provider credentials, customer documents or external calls."""

import json
from collections import Counter
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.services import tech_semantics as sem, tech_pilot_queue as queue
from app.services.tech_validation import Recovery, tagged_choices


def test_keyed_order_duplicates_and_unknowns():
    labels = ["B16", "B9", "B1", "B4"]
    checked = tagged_choices(
        {"choices": [["B4", 3], ["B1", 2], ["A16", 1], ["B9", 0], ["B9"]]}, labels, 7
    )
    assert checked.good == {2: 2, 3: 3}
    assert checked.bad == {0: "INDEX_MISSING", 1: "INDEX_DUPLICATE"}
    assert checked.violations["INDEX_INVALID"] == 1
    for malformed in ([0, 1, 2, 3], [[0, 1]], [[True, 2]], [["B5", 0]]):
        assert tagged_choices({"choices": malformed}, labels, 7).unsafe
    assert tagged_choices({"choices": [["B4", True]]}, labels, 7).bad[3] == "VALUE_TYPE"


def simulate(monkeypatch, count):
    rows = {str(i): i for i in range(count)}
    monkeypatch.setattr(sem, "context", lambda x: [[x], [], [], []])
    result = dict(
        items=[dict(key=k, route="review") for k in rows], cache={}, packets=[], ai=0
    )
    history = [Counter(), Counter()]
    broken = [set(), set()]

    class Mock:
        def __init__(self, second):
            self.side = int(second)

        def complete_json(self, prompt, user, **kw):
            answers = []
            for tag, record in json.loads(user).items():
                assert tag.startswith("B" if self.side else "A")
                assert len(record) == 4
                index = record[0][0]
                history[self.side][index] += 1
                if index not in broken[self.side]:
                    answers.append([tag, index % 7])
            return dict(choices=answers[::-1])

    def run():
        result["failed"] = False
        sem.analyze(result, rows, Mock, ["a", "b"], Recovery(), result.get("_carry"))
        return result

    return history, broken, run


def test_three_pages_and_resume_only_second(monkeypatch):
    history, broken, run = simulate(monkeypatch, 300)
    broken[1].add(7)
    first = run()
    assert first["page"]["waiting"] == 172 and first["semanticStats"]["accepted"] == 127
    assert (
        first["semanticStats"]["skipped"] == 173
        and first["page"]["awaitingSecond"] == 1
    )
    broken[1].clear()
    assert run()["semanticStats"]["accepted"] == 255
    last = run()
    assert last["page"]["resumed"] == 1 and not last["failed"]
    assert last["semanticStats"] == dict(accepted=300, contested=0, skipped=0)
    assert sum(history[0].values()) == 300 and sum(history[1].values()) == 301
    before = deepcopy(history)
    assert run()["semanticGroups"]["reused"] == 300 and history == before


def test_bad_front_does_not_starve_pages(monkeypatch):
    history, broken, run = simulate(monkeypatch, 300)
    broken[0].update(range(256))
    for _ in range(3):
        data = run()
    assert set(history[0]) == set(range(300))
    assert set(history[1]) == set(range(256, 300))
    assert data["semanticStats"]["accepted"] == 44 and data["failed"]


def test_reserve_only_approved_last_attempt(monkeypatch):
    gateway = queue.ai_gateway
    r = Recovery(True)
    cfg = {
        "routing": {
            name: {"provider": "yandex", "model": "yandexgpt/rc"}
            for name in (queue.TASK, queue.SECOND)
        }
    }
    routes = [gateway.route(cfg, t) for t in (queue.TASK, queue.SECOND)]
    approval = queue.tc.digest([routes, queue.RESERVE])
    models = []

    def build(provider, model):
        models.append((provider, model))
        return SimpleNamespace(name=provider, model=model)

    monkeypatch.setattr(gateway, "build", build)
    monkeypatch.setattr(gateway, "guard", lambda *a: cfg)
    monkeypatch.setattr(gateway, "llm_for", lambda *a: "primary")

    def choose(approval):
        return queue.select_model(None, "actor", queue.TASK, r, approval)

    for r.depth in (0, 1):
        assert choose(approval) == "primary"
    r.depth = 2
    assert choose(None) == "primary"
    r.enabled = False
    assert choose(approval) == "primary" and not models
    r.enabled = True
    assert choose(approval).model == queue.RESERVE and r.reserve_used
    cfg["routing"][queue.TASK]["provider"] = "cloudru"
    with pytest.raises(queue.Cancelled):
        choose(approval)
    assert models == [("yandex", queue.RESERVE)]

    def blocked(*a):
        raise gateway.AiBlocked("blocked")

    monkeypatch.setattr(gateway, "guard", blocked)
    with pytest.raises(gateway.AiBlocked):
        choose(approval)
    assert len(models) == 1
