from io import BytesIO
from types import SimpleNamespace

from openpyxl import load_workbook

from app.services import tech_language as lang
from app.services import tech_preflight as pre
from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401


def test_machine_and_conflicts():
    assert pre.suggest("Дизельный шахтный самосвал") == "truck-diesel"
    assert pre.suggest("ПДМ на АКБ или дизельная") == ""
    assert not pre.suggest("оборудование")
    pos = SimpleNamespace(machine_type="ПДМ на АКБ", model="", designation="")
    raw = [
        {
            "id": "1",
            "name_ru": "Тип машины",
            "customer_requirement_ru": "ПДМ для работы с самосвалом",
            "unit": "",
            "section": "",
            "local_ru": False,
        }
    ]
    assert pre.summary(pos, raw)["profile"] == "lhd-bev"
    a = {"name": "Колея", "section": "Ходовая", "unit": "мм", "requirement": "2350"}
    b = {**a, "name": "Ширина колеи", "requirement": "2400"}
    rows = {
        "a": a,
        "b": b,
        "c": {**a, "section": "Другая ось"},
        "d": {**a, "internal": True},
    }
    assert set(pre.issues(rows)) == {"a", "b"}
    a["checked"] = pre.issues(rows)["a"]
    assert set(pre.issues(rows)) == {"b"}
    b["requirement"] = "2350"
    assert pre.issues(rows)["a"]["reason"] == "Возможный дубль"


def test_component_is_not_a_parameter():
    rows = {
        str(i): {"name": "Кабина оператора", "unit": "", "requirement": v}
        for i, v in enumerate(("Утепление", "Обогрев стекла", "Кондиционер"))
    }
    assert not pre.issues(rows)
    rows["3"] = rows["1"].copy()
    assert set(pre.issues(rows)) == {"1", "3"}


def test_local_language():
    assert lang.auto("не менее 14 т") == "≥ 14 t"
    assert lang.auto("не более 2350 мм") == "≤ 2350 mm"
    assert lang.auto("Уточнить после согласования") == ""
    assert not lang.valid("≤ 23,5 ± 1 %", "≥ 23,5 ± 1 %")
    assert not lang.valid("−20 °C", "20 °C")
    assert not lang.valid("35 кВт", "350 kW")
    assert lang.translate({"name": "Колея", "requirement": "указать"}) == (
        "轮距",
        "请填写",
    )


def test_legacy_return_and_units():
    from app.services import technical_case as tc

    row = {
        "key": "x",
        "name": "Колея",
        "section": "Рама",
        "zh": "",
        "unit": "мм",
        "requirement": "не более 2100 мм",
    }
    s = {
        "profile": "lhd-bev",
        "rows": {"x": row},
        "series": "s",
        "edition": 1,
        "round": 0,
    }
    original = tc.questionnaire(s, False, legacy=True)
    book = load_workbook(BytesIO(tc.profiles.workbook(original, "p")))
    book.active["H3"] = "2100"
    book.active["J3"] = "Да / 是"
    assert not tc.inspect(s, "p", False, tc.save(book))[0]["answer"]["confirmed"]
    book.active["I3"] = "Паспорт"
    assert tc.inspect(s, "p", False, tc.save(book))[0]["answer"]["confirmed"]
    assert pre.issues({"x": {**row, "requirement": "2 м"}})
    assert (
        len(
            pre.issues(
                {
                    "x": {**row, "name": "бренд", "requirement": "А"},
                    "y": {
                        **row,
                        "section": "ТЗ",
                        "name": "Торговая марка",
                        "requirement": "Б",
                    },
                }
            )
        )
        == 2
    )


def test_guard_and_language(client):  # noqa: F811
    h = H(MGR)
    customer = _ok(client.get("/api/refs/clients", headers=h))[0]
    deal = _ok(
        client.post(
            "/api/deals",
            headers=h,
            json={"client_id": customer["id"], "site": "Проверка"},
        ),
        201,
    )
    root = "/api/deals/" + deal["id"]
    api = root + "/technical"

    def overview():
        return _ok(client.get(api, headers=h))

    factory = overview()["factories"][0]["id"]
    pid = _ok(
        client.post(
            root + "/positions",
            headers=h,
            json={
                "factory_id": factory,
                "machine_type": "ПДМ на АКБ",
                "model": "M",
                "qty": 1,
                "unit_price": 1,
                "currency": "CNY",
            },
        ),
        201,
    )["id"]
    url = api + "/" + pid
    assert overview()["positions"][0]["intake"]["profile"] == "lhd-bev"

    def submit(rev, action, code=200, actor=MGR, **kwargs):
        res = client.post(
            url, headers=H(actor), json={"action": action, "revision": rev, **kwargs}
        )
        assert res.status_code == code, res.text

    submit(
        0,
        "setup",
        profile="lhd-bev",
        recipient=factory,
        details={"brand": "Example", "site": "A", "country": "CN"},
    )
    submit(
        1,
        "requirements",
        items=[
            {"name": "Бренд", "value": "400"},
            {"name": "Колея", "unit": "мм", "value": "≈10 (угол наклона оси)"},
            {"name": "Пробный узел", "value": "проверить 15 %"},
        ],
    )
    data = overview()["positions"][0]["data"]
    alerts = [r for r in data["rows"] if r["warning"]]
    assert len(alerts) == 2
    for extra in ("", "&follow=true", "&factory=" + factory):
        assert client.get(url + "/rfq?revision=2" + extra, headers=h).status_code == 409
    submit(
        2,
        "preflight",
        items=[
            {
                "key": r["key"],
                "value": "указать" if r["name"] == "Бренд" else "не более 2350 мм",
            }
            for r in alerts
        ],
    )
    item = next(r for r in data["rows"] if r["name"] == "Пробный узел")
    args = [
        {"key": item["key"], "value": "检查 16 %", "name": "测试组件", "remember": True}
    ]
    submit(3, "language", 403, terms=True, items=args)
    submit(3, "language", 422, CD, terms=True, items=args)
    args[0]["value"] = "检查 15 %"
    submit(3, "language", actor=CD, terms=True, items=args)
    submit(3, "language", 409, CD, terms=True, items=args)
    book = load_workbook(
        BytesIO(client.get(url + "/rfq?revision=4", headers=h).content)
    )
    values = {row[2]: row for row in list(book.active.values)[2:]}
    assert values["Колея"][3] == "轮距"
    assert values["Колея"][5] == "не более 2350 мм\n≤ 2350 mm"
    assert values["Пробный узел"][5].endswith("检查 15 %")
    assert all(not any(r[7:10]) for r in values.values())
    args[0]["remember"] = False
    submit(4,"language",items=args)
    assert client.get(url + "/rfq?revision=5", headers=h).status_code == 409
    review=dict(keys=[item["key"]],kind="approve",terms=True)
    submit(5,"translate_review",403,**review)
    submit(5,"translate_review",actor=CD,**review)
    assert client.get(url + "/rfq?revision=6", headers=h).status_code == 200
    resp=_ok(client.post(url+"/intake",headers=h,data={"text":"宽度：2350毫米；额定载荷：14吨","revision":6,"requirements":"false"}))
    assert [r["key"] for r in resp["items"]]==["common.width","common.payload"]
    submit(6,"draft",items=resp["items"])
    width=next(r for r in overview()["positions"][0]["data"]["rows"] if r["key"]=="common.width")
    assert not width["answer"]["confirmed"] and width["answer"]["value"]=="2350 мм"
    submit(7,"draft",409,items=resp["items"])
    submit(7,"draft",terms=True,items=resp["items"])
