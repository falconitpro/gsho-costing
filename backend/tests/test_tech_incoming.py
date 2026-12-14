from app.services import (
    tech_reply as reply,
    tech_sources as source,
    technical_case as tc,
)
from tests.test_api_flow import H, MGR, LOG, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_model_and_type():
    for raw in ("Модель: AAA101", "Тип машины: Самосвал AAA101"):
        items = tc.classify([("Ответ", raw)], {})
        assert reply.checks(items, {}, "BBB202", "lhd-bev")["warning"]
        assert not reply.checks(items, {}, "AAA-101", "truck-bev")["warning"]
    assert reply.checks(
        [dict(name="Тип машины", value="LHD A123")], {}, "", "truck-bev"
    )["warning"]


def test_paste_and_notes():
    data = [
        "Параметр\tТЗ\tДанные завода\tПримечание",
        "Ширина\t2100\t2200\tс кабиной",
        "Высота\t2300\t\t",
    ]
    meta = {}
    rows, errors = reply.pasted(
        [("Текст · " + str(i), v) for i, v in enumerate(data)], source.table, meta
    )
    assert len(rows) == len(errors) == 1 and rows[0][1] == "Ширина | 2200"
    assert meta[rows[0][0]]["note"] == "с кабиной"
    for value in [
        "Ширина составляет 2200 мм.",
        "Overall width is 2200 mm",
        "车宽为2200毫米",
        "车宽2200毫米",
    ]:
        prepared, original = source.prepare([("x", value)], reply=True)
        assert original["x"] == value and " | 2200" in prepared[0][1]


def test_models_of_components_do_not_switch_machine():
    from tests.test_tech_foreign_answers import HEADER

    def row(name, value):
        return [1, name, "型号", "", None, None, value, value]

    lines, _ = source.table(
        [
            HEADER,
            ["Общие данные"],
            row("Тип машины", "ПДМ A101"),
            ["Зарядная станция"],
            row("Модель", "Z202"),
            ["Двигатель"],
            row("Модель", "E303"),
        ],
        "Лист",
        False,
    )
    items = tc.classify(lines, {})
    source.factory(items, {})
    result = reply.checks(items, {}, "A101", "lhd-bev")
    assert not result["warning"] and result["declared"] == ["A101"]
    assert [i.get("method") for i in items[1:]] == ["component", "component"]


def test_archive_and_additional(client):  # noqa: F811
    api, url, _, _ = fixture(client)
    h = H(MGR)
    args = dict(
        files={"files": ("input.txt", b"Overall width is 2300 mm")},
        data={"revision": 2},
    )
    assert client.post(url + "/incoming", headers=H(LOG), **args).status_code in (
        403,
        404,
    )
    assert _ok(client.post(url + "/incoming", headers=h, **args))["saved"] == 1
    assert _ok(client.post(url + "/incoming", headers=h, **args))["duplicates"] == 1
    assert len(_ok(client.get(url + "/incoming", headers=h))) == 1
    args["data"]["requirements"] = "false"
    preview = _ok(client.post(url + "/intake", headers=h, **args))
    width = preview["items"][0]
    assert width["key"] == "common.width" and width["comparison"] == "match"
    extra = dict(
        supplemental=True,
        name="Форма окна кабины",
        value="Круглое",
        file="x",
        quote="Окно круглое",
    )
    request = dict(action="draft", revision=2, items=[width, extra])
    assert _ok(client.post(url, headers=h, json=request))["revision"] == 3
    data = _ok(client.get(api, headers=h))["positions"][0]["data"]
    assert len(data["supplemental"]) == 1 and not data["supplemental"][0]["confirmed"]
    row = next(x for x in data["rows"] if x["key"] == "common.width")
    assert row["answer"]["value"] == "2300 мм" and not row["answer"]["confirmed"]
    assert row["requirement"] == "не более 2500 мм"
    assert client.post(url + "/incoming", headers=h, **args).status_code == 409
    request.update(revision=3, items=[extra])
    assert client.post(url, headers=h, json=request).status_code == 422


def test_returned_forms(client):  # noqa: F811
    from io import BytesIO
    from openpyxl import load_workbook

    api, url, _, _ = fixture(client)
    h = H(MGR)
    for follow in (False, True):
        result = client.get(
            url + "/rfq?revision=2&follow=" + str(follow).lower(), headers=h
        )
        assert result.status_code == 200
        book = load_workbook(BytesIO(result.content))
        ws = book["Опросник"]
        n = next(r[0].row for r in list(ws.rows)[2:] if r[0].value == "common.width")
        ws[f"H{n}"] = "2400 мм"
        ws[f"I{n}"] = "Паспорт"
        ws[f"J{n}"] = "Да / 是"

        def upload():
            data = BytesIO()
            book.save(data)
            return {"file": ("renamed.xlsx", data.getvalue())}

        args = dict(revision=2, detect=True)
        preview = _ok(
            client.post(url + "/answer", files=upload(), data=args, headers=h)
        )
        assert (
            preview["follow"] == follow and preview["changes"][0]["answer"]["confirmed"]
        )
        ws.delete_rows(3 if n != 3 else 4)
        assert (
            client.post(
                url + "/answer", files=upload(), data=args, headers=h
            ).status_code
            == 422
        )

        def fallback():
            return _ok(
                client.post(
                    url + "/intake",
                    files={"files": upload()["file"]},
                    data=dict(revision=2, requirements=False),
                    headers=h,
                )
            )

        partial = fallback()
        assert len(partial["items"]) == 1, partial["unread"]
        item = partial["items"][0]
        assert (
            item["key"] == "common.width"
            and item["method"] == "partial"
            and not item.get("confirmed")
        )
        ws["E1"] = "a" * 64
        assert fallback()["items"] == []
        book.close()
    assert _ok(client.get(api, headers=h))["positions"][0]["revision"] == 2
