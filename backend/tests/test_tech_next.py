from io import BytesIO

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from app.services import technical_case as tc
from app.services.tech_next import recommend


def row(k, **kwargs):
    return dict(
        key=k,
        name="Ширина",
        section="Размеры",
        zh="宽度",
        unit="мм",
        requirement="≤ 2100 мм",
        **kwargs,
    )


def test_follow_reasons():
    assert tc.clarification(row("a"))[0] == "Нет значения"
    assert tc.clarification(row("a", hint="2100"))[0] == "Проверить подсказку"
    assert (
        tc.clarification(row("a", answer={"confirmation": "Нет / 否"}))[0]
        == "Завод не подтвердил"
    )
    assert tc.clarification(row("a", answer={"value": "2000"}))[0] == "Нет источника"
    assert (
        tc.clarification(row("a", answer={"value": "2000", "evidence": "Паспорт"}))[0]
        == "Нет подтверждения"
    )
    assert (
        tc.clarification(
            row("a", decision={"kind": "alternative", "note": "Исполнение?"})
        )[1]
        == "Исполнение?"
    )
    for item in [
        row("a", internal=True),
        row("a", blocked=True),
        row("b", answer={"confirmed": True, "value": "2400"}),
        *[
            row("c", decision={"kind": k})
            for k in ("local", "reject", "offer", "agreed", "accept")
        ],
    ]:
        assert not tc.needs_follow_up(item)
        assert tc.clarification(item) == ("", "")


def test_priorities_and_keys():
    rows = [
        row("one"),
        row("two", critical=True),
        row("three", internal=True),
        row("four", answer=dict(value="2200", confirmed=True)),
    ]
    tasks = recommend([tc.view(x) for x in rows], {}, 0)
    assert [(t["code"], t["keys"]) for t in tasks] == [
        ("diff", ["four"]),
        ("follow", ["two", "one"]),
    ]
    assert tasks[0]["owner"] == "КД / ЗГД"
    rows[3]["decision"] = dict(kind="offer")
    assert recommend([tc.view(rows[3])], {}, 0)[0]["code"] == "release"
    assert recommend([tc.view(rows[0])], {}, 0)[0]["code"] == "request"
    assert (
        recommend([dict(tc.view(rows[0]), warning="Проверить")], {}, 0)[0]["code"]
        == "warning"
    )


def test_follow_integrity_and_older_files():
    s = dict(
        profile="lhd-bev",
        model="Q",
        qty=1,
        recipient_name="Plant",
        series="s",
        edition=1,
        round=1,
        rows={
            "one": row("one", answer={"value": "2000", "evidence": "private text"}),
            "two": row("two", internal=True),
        },
    )
    book = load_workbook(BytesIO(tc.rfq(s, "p", True)))
    ws = book.active
    assert (
        ws.max_row == 3
        and "确认" in ws["L3"].value
        and "private text" not in str(list(ws.values))
    )
    assert not any(ws[c + "3"].value for c in "HIJ")
    ws["H3"] = "2000"
    ws["I3"] = "Паспорт"
    ws["J3"] = "Да / 是"
    assert tc.inspect(s, "p", True, tc.save(book))[0]["answer"]["confirmed"]
    ws["L3"] = "Подмена"
    with pytest.raises(HTTPException):
        tc.inspect(s, "p", True, tc.save(book))
    ws["L3"] = None
    ws["E1"] = tc.profiles.token(tc.questionnaire(s, True, previous=True), "p")
    assert tc.inspect(s, "p", True, tc.save(book))[0]["answer"]["confirmed"]
    with pytest.raises(HTTPException):
        tc.inspect(s, "different", True, tc.save(book))
