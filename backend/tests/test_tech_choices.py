from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.services import (
    tech_choices as choices,
    tech_grid,
    tech_facts,
    tech_pilot_queue,
    tech_bridge,
)
from app.services.ai_gateway import AiBlocked


def sample():
    rows = {}
    decisions = []
    for n, (key, name, a, b) in enumerate(
        [
            ("common.payload", "Грузоподъёмность", 11000, 12500),
            ("common.curb_mass", "Снаряжённая масса", 19000, 17500),
        ]
    ):
        members = [key, "extra" + str(n)]
        for i, k in enumerate(members):
            value = f"{a} кг (с АКБ 250 кВт·ч)"
            if i:
                value += f"; {b} кг с АКБ 200 кВт·ч"
            rows[k] = dict(
                key=k,
                name=name,
                unit="т" if i else "кг",
                requirement="не менее 12000 кг" if k == "common.payload" else "",
                answer=dict(file=f"Demo.xlsx · X · H{n + 1}", value=value),
            )
        decisions.append(dict(kind="conflict", members=members, resolved=False))
    return rows, decisions


def test_one_review_four_drafts_no_approval():
    rows, ds = sample()
    fields = [
        dict(
            state="review",
            fact=dict(links=[rows[k] for k in d["members"]], variantSource=True),
        )
        for d in ds
    ]
    old = dict(
        items=[dict(key=k, kind="conflict", route="conflict") for k in rows],
        decisions=ds,
    )
    before = deepcopy(old)
    data = dict(old)
    choices.project(data, rows, lambda: fields)
    assert old == before and not data["decisions"]
    a, b = data["choice"]["options"]
    assert (a["battery"], a["delta"], b["delta"]) == ("200", 500, -1000)
    assert a["total"] == b["total"] == 30000
    assert [e["proposal"].split()[0] for e in a["edits"]] == [
        "12500",
        "12,5",
        "17500",
        "17,5",
    ]
    draft = deepcopy(rows)
    tech_grid.apply(
        dict(rows=draft), [tech_grid.Edit(**e) for e in a["edits"]], "tester", False
    )
    for k, r in draft.items():
        assert (
            r["answer"] == rows[k]["answer"]
            and not r.get("decision")
            and r["proposal_draft"]
        )
    for guard in ([], fields[:1], [*fields, dict(fields[0], state="conflict")]):
        data = dict(old)
        choices.project(data, rows, lambda: guard)
        assert not data.get("choice") and data["decisions"] == ds


@pytest.mark.parametrize(
    "changes",
    [
        {"round": 3},
        {"upload": "other"},
        {"confirmation": "Нет / 否"},
        {"value": "12000 кг с АКБ 250 кВт·ч"},
        {"value": "11000 кг с АКБ 250 кВт·ч; опция"},
        {"file": "New.xlsx · X · H1"},
    ],
)
def test_unsafe_editions(changes):
    rows, ds = sample()
    rows["extra0"]["answer"].update(changes)
    assert not choices.bundle(rows, ds)


def test_cached_model_draft(monkeypatch):
    a = dict(
        key="common.model",
        name="Модель",
        proposal_draft=dict(value="AA 123"),
        answer=dict(file="Demo.xlsx · X · H1", value="AA123"),
    )
    b = dict(
        key="type",
        name="Тип машины",
        answer=dict(file="Demo.xlsx · X · H1", value="ПДМ (LHD) AA123"),
    )
    rows = {r["key"]: r for r in [a, b]}
    note = tech_facts.clarification([a, b])
    assert note
    rev = SimpleNamespace(snapshot=dict(rows=rows))
    monkeypatch.setattr(
        tech_bridge,
        "plan",
        lambda *args: dict(
            fields=[dict(fact=dict(id="1", lane="ask", reason=note, links=[a, b]))]
        ),
    )
    stored = dict(
        checks=[],
        items=[dict(key=k, kind="conflict", route="conflict") for k in rows],
        decisions=[dict(kind="conflict", members=list(rows), resolved=False)],
    )
    assert not tech_pilot_queue.presentation(None, None, rev, stored)["decisions"]
    a["proposal_draft"]["value"] = "AA 123B"
    assert tech_pilot_queue.presentation(None, None, rev, stored)["decisions"]


def test_gateway_no_secrets():
    trace = {}

    def denied():
        raise AiBlocked("private")

    with pytest.raises(AiBlocked):
        choices.Traced(denied, trace, "codes").complete_json()
    model = SimpleNamespace(complete_json=lambda: {"private": True})
    assert choices.Traced(lambda: model, trace, "codes").complete_json()
    assert trace == {"codes": {"attempts": 2, "replies": 1, "blocked": 1, "errors": 0}}


def test_brief_does_not_claim_conformity():
    d = dict(title="Просвет", members=["a"], risk="high", delta="-10 мм")
    x = dict(
        requirement="не менее 300 мм",
        value="290 мм",
        ai=True,
        check="Проверить единицы",
    )
    brief = choices.brief(d, {"a": x})
    assert (
        not brief["confirmed"]
        and "290 мм" in brief["offer"]
        and "-10 мм" in brief["offer"]
    )
    assert (
        "Высокий" in brief["level"]
        and "единицы" in brief["review"]
        and "срока" in brief["request"]
    )
    x.update(ai=False, semantic="Выводы ИИ различаются. Проверить вручную.")
    assert not choices.brief(d, {"a": x})["offer"]
    x.update(semantic="Две проверки ИИ: Проверить единицы")
    assert "метод пересчёта" in choices.brief(d, {"a": x})["request"]
    assert (
        "безопасность"
        in choices.brief({**d, "title": "Ремни безопасности"}, {"a": x})["level"]
    )
