from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.services import tech_facts as facts, tech_pilot_queue as pilot, tech_bridge


def pair(soc):
    a = dict(
        key="common.model", name="Модель машины", unit="", answer=dict(value="ZZ-101")
    )
    b = dict(key="b", name="Тип машины", unit="", answer=dict(value="ПДМ (LHD) ZZ-101"))
    if soc:
        a.update(
            key="battery.soc",
            name="Пределы SOC",
            unit="%",
            answer=dict(value="5–95 % (рекомендуемое окно)"),
        )
        b.update(
            name="Полезная энергия / рекомендуемое окно SOC",
            unit="кВт·ч / %",
            answer=dict(value="5-95"),
        )
    a["answer"]["file"] = "Demo.xlsx · Sheet · H12"
    b["answer"]["file"] = "Demo.xlsx · Sheet · B12 → H12"
    return [a, b]


@pytest.mark.parametrize("soc", [True, False])
def test_ask_only_same_source(soc, monkeypatch):
    group = pair(soc)
    before = deepcopy(group)
    a, b = group
    lane, note = facts.classify(group, b["name"], b["answer"]["value"], [])
    assert lane == "ask" and note
    assert facts.clarification(group[::-1]) == note
    assert not facts.clarification(group + [a])
    rows = {r["key"]: r for r in group}
    fact = dict(lane=lane, links=group, id="x", reason=note)
    fields = [dict(fact=fact)] * 2
    monkeypatch.setattr(tech_bridge, "plan", lambda *args: dict(fields=fields))
    rev = SimpleNamespace(snapshot=dict(rows=rows))
    data = dict(decisions=[dict(kind="conflict", resolved=False, members=list(rows))])
    assert pilot.legacy_checks(None, None, rev, data) == [
        dict(members=list(rows), reason=note)
    ]
    data.update(
        items=[
            dict(key=k, kind="conflict", route="conflict", question="Old") for k in rows
        ],
        packets=[dict(keys=list(rows), question="Old", route="conflict")],
        cache={"secret": "test"},
        base="test",
    )
    saved = deepcopy(data)
    report = pilot.presentation(None, None, rev, data)
    assert report["counts"] == {"partial": 2} and not report["decisions"]
    assert report["packets"][0]["question"] != "Old"
    assert report["packets"][0]["question"] == report["items"][0]["question"]
    assert "cache" not in report and "base" not in report and data == saved
    fact.update(lane="conflict")
    assert not pilot.legacy_checks(None, None, rev, data)
    assert group == before
    for prop in [
        dict(file="Demo.xlsx · Sheet · H13"),
        dict(round=2),
        dict(upload="other"),
        dict(confirmation="Нет / 否"),
        dict(value="5–90" if soc else "ПДМ ZZ-101A"),
    ]:
        changed = deepcopy(group)
        changed[1]["answer"].update(prop)
        assert not facts.clarification(changed)
    for prop in ["decision", "dependency_review", "blocked", "requirement", "internal"]:
        changed = deepcopy(group)
        changed[0][prop] = True
        assert not facts.clarification(changed)


@pytest.mark.parametrize(
    "value", ["5–95 кВт·ч", "95–5", "5–100", "5–95 % до 20°C", "5–95 / 200"]
)
def test_ambiguous_range_remains_distinct(value):
    group = pair(True)
    group[1]["answer"]["value"] = value
    assert not facts.clarification(group)
