from io import BytesIO
from zipfile import ZipFile
from openpyxl import load_workbook
from tests.test_api_flow import CD, GD, H, MGR, _ok, client  # noqa: F401


def test_comparison_sheet_separates_bid(tmp_path):
    from openpyxl import Workbook
    from app.services.technical_case import comparison_sheet, classify
    wb = Workbook()
    ws = wb.active
    ws.merge_cells("B2:C3")
    ws["B2"], ws["D2"] = "Требования заказчика", "Предложение поставщика"
    ws["A3"] = "№"
    ws.append([1, "Ширина", "не более 3000 мм", "2500 мм"])
    ws.append([2, None, "Условие без названия", "Да"])
    ws.append([3, "Масса", 0, "125"])
    ws.append(["4 Размеры выработок", None, None, None])
    ws.append([4.1, "Ширина", "5000 мм", "Ответ"])
    path = tmp_path / "sample.xlsx"
    wb.save(path)
    lines = comparison_sheet(path, path.name)
    items = classify(lines, {"common.width": dict(name="Ширина")})
    assert len(items) == 4 and "2500" not in str(items)
    assert not items[3]["key"] and "выработок" in items[3]["name"]
    assert items[0]["key"] == "common.width" and items[0]["value"] == "не более 3000 мм"
    assert items[1]["value"] == "Условие без названия" and items[2]["value"] == "0"
    wb.create_sheet()
    wb.save(path)
    assert comparison_sheet(path, path.name) is None


def test_profile_legacy_units_and_identity():
    from app.services.technical_case import merge_profile, classify, status
    def field(name, unit="", requirement="", hint=""):
        return dict(name=name, unit=unit, requirement=requirement, original=requirement,
                    hint=hint, required=True, source={})
    rows = {"common.payload": field("Нагрузка", "т"), "id.country": field("Страна производства", hint="CN"),
            "position.1": field("Грузоподъёмность", "кг", "не более 10000"),
            "position.2": field("Страна производства", "—", "CN", "XX"),
            "position.3": field("Инвертор", "", "А"), "position.4": field("Инвертор", "", "Б")}
    merge_profile(rows, {})
    assert set(rows) == {"common.payload", "id.country", "position.3", "position.4"}
    assert rows["id.country"]["hint"] == "CN" and rows["id.country"]["legacy"] == ["position.2"]
    assert rows["common.payload"]["unit"] == "кг"
    assert status(dict(rows["common.payload"], answer=dict(value="8 т", confirmed=True))) == "match"
    assert classify([("A", "Условие поставки: DDP")], rows)[0]["internal"]
    assert not classify([("A", "Инвертор: В")], rows)[0]["key"]


def test_end_to_end(client):  # noqa: F811
    h = H(MGR)
    customer = _ok(client.get("/api/refs/clients", headers=h))[0]
    deal = _ok(client.post("/api/deals", headers=h, json={"client_id": customer["id"], "site": "Техника"}), 201)
    root = "/api/deals/" + deal["id"]
    api = root + "/technical"
    def get():
        return _ok(client.get(api, headers=h))
    f = get()["factories"][0]
    def create():
        return _ok(client.post(root + "/positions", headers=h, json=dict(
            factory_id=f["id"], machine_type="ПДМ", model="XYZ14", qty=2, unit_price=1, currency="CNY")), 201)["id"]
    pid = create()
    proposed = "Production B " + pid
    url = api + "/" + pid
    setup = dict(action="setup", revision=0, profile="lhd-bev", recipient=f["id"],
                 details=dict(brand="Test", site="Production A", country="CN"))
    def act(data, who=MGR, code=200):
        res = client.post(url, headers=H(who), json=data)
        assert res.status_code == code, res.text
    act(setup)
    act(setup, code=409)
    intake = _ok(client.post(url + "/intake", headers=h, data={"revision": 1, "text":
        "Ширина: не более 2350 мм\nШирина: не более 2350 мм\nГрузоподъёмность: не менее 14 т\nСтатус поставщика: дилер"}))
    assert intake["total"] == 4 and len(intake["items"]) == 3
    assert intake["items"][0]["key"] == "common.width" and intake["items"][1]["key"] == "common.payload"
    assert intake["items"][2]["internal"]
    act(dict(action="requirements", revision=1, items=[intake["items"][0]] * 2), code=422)
    act(dict(action="requirements", revision=1, items=[
        dict(key="common.width", value="не более 2350 мм", quote="Ширина", file="ТЗ"),
        dict(key="common.payload", value="не менее 14 т"),
        dict(name="Статус поставщика", value="Только БХ")]))
    def book(v):
        res = client.get(url + "/rfq?revision=" + str(v), headers=h)
        assert res.status_code == 200, res.text
        assert "filename*=UTF-8''" in res.headers["content-disposition"] and "XYZ14" in res.headers["content-disposition"]
        return load_workbook(BytesIO(res.content))
    wb = book(2)
    overview = _ok(client.get(url + "/rfq-preview?revision=2", headers=h))
    assert overview["internal"] and "Только БХ" not in str(overview)
    assert [x["key"] for x in overview["fields"]] == [cell.value for cell in wb.active["A"][2:]]
    assert wb.active.column_dimensions["A"].hidden and wb.active.freeze_panes == "D3"
    assert "Инструкция 说明" in wb.sheetnames
    assert all(not cell.value for row in list(wb.active.rows)[2:] for cell in row[7:10])
    values = {"common.width": "2400 мм", "common.payload": "14000 кг", "common.model": "XYZ14",
              "id.maker": f["name"], "id.country": "CN", "id.site": proposed, "id.brand": "Test"}
    values["lhd.volume"] = "6 м³"
    for row in list(wb.active.rows)[2:]:
        assert row[5].value != "Только БХ"
        if row[0].value in values:
            row[7].value = values[row[0].value]
            row[8].value = "Паспорт 1"
            row[9].value = "Да / 是"
    buf = BytesIO()
    wb.save(buf)
    def send(v, token=""):
        return client.post(url + "/answer", headers=h, data=dict(revision=v, apply=token),
                           files={"file": ("answers.xlsx", buf.getvalue())})
    preview = _ok(send(2))
    assert len(preview["changes"]) == 8 and get()["positions"][0]["revision"] == 2
    assert send(2, "bad").status_code == 409
    _ok(send(2, preview["token"]))
    assert send(2).status_code == 409
    assert send(3).status_code == 422
    card = get()["positions"][0]["data"]
    assert any(x["state"] == "fact" and x["label"] for x in card["rows"])
    assert card["candidate"]["site"] == proposed
    assert any(x["state"] == "diff" and x["key"] == "common.width" for x in card["rows"])
    assert _ok(client.get("/api/technical-sites/" + f["id"], headers=H(GD)))["pending"]
    action = dict(action="decision", revision=3, keys=["common.width"], kind="offer", terms=True)
    act(action, code=403)
    act(action, CD)
    act(dict(action="decision", revision=4, keys=["common.payload"], kind="accept"))
    for k in ("contract", "offer", "register", "factory", "internal"):
        res = client.get(api + "/documents/" + k, headers=h)
        assert res.status_code == 200, res.text
        sheet = load_workbook(BytesIO(res.content)).active
        contents = str(list(sheet.values))
        assert ("2400 мм" in contents) == (k in ("offer", "register", "internal"))
        assert ("Только БХ" in contents) == (k == "internal")
    act(dict(action="site", revision=5, kind="approve"), CD, 403)
    act(dict(action="site", revision=5, kind="approve"), GD)
    assert _ok(client.get(api + "/factory/" + f["id"], headers=h))["site"] == proposed
    assert not get()["positions"][0]["data"]["candidate"]
    act(dict(action="requirements", revision=6, items=[dict(key="common.width", value="≤ 2300 мм")]))
    card = get()["positions"][0]["data"]
    assert next(x for x in card["rows"] if x["key"] == "common.payload")["contract"]
    assert not next(x for x in card["rows"] if x["key"] == "common.width").get("answer")
    assert len(_ok(client.get(url + "/history", headers=h))) == 7
    follow = client.get(url + "/rfq?revision=7&follow=true", headers=h)
    assert follow.status_code == 200
    overview = _ok(client.get(url + "/rfq-preview?revision=7", headers=h))
    assert [x["key"] for x in overview["fields"] if x["follow"]] == [
        cell.value for cell in load_workbook(BytesIO(follow.content)).active["A"][2:]]
    follow_book=load_workbook(BytesIO(follow.content))
    assert all(r[11].value for r in list(follow_book.active.rows)[2:])
    follow_book.active["H3"]="2000"
    follow_book.active["I3"]="Test"
    follow_book.active["J3"]="Да / 是"
    test_buf=BytesIO()
    follow_book.save(test_buf)
    detected=_ok(client.post(url+"/answer",headers=h,data=dict(revision=7,detect=True),
                             files={"file":("renamed.xlsx",test_buf.getvalue())}))
    assert detected["follow"] and len(detected["changes"])==1
    assert get()["positions"][0]["revision"]==7
    assert client.get(url + "/rfq-preview?revision=2", headers=h).status_code == 409
    pid2 = create()
    url = api + "/" + pid2
    act(setup)
    passports = _ok(client.get(url + "/passports", headers=h))
    passport = next(x for x in passports if x["origin"] == pid + ":7")
    assert passport["values"]["common.payload"]["decision"] == "accept"
    assert "common.width" not in passport["values"]
    act(dict(action="passport", revision=1, origin=passport["origin"], keys=["id.maker"]),code=422)
    assert "common.payload" in passport["safe"]
    act(dict(action="passport", revision=1, kind="safe", origin=passport["origin"], keys=["common.payload"]))
    wb = book(2)
    line = next(r for r in wb.active.rows if r[0].value == "common.payload")
    assert line[10].value == "14000 кг" and line[7].value is None and line[9].value is None
    assert send(2).status_code == 422
    act(dict(action="draft", revision=2, items=[dict(key="common.width", value="2,4 м", file="Ответ поставщика")]))
    act(dict(action="decision", revision=3, keys=["common.width"], kind="accept"), CD, 403)
    act(dict(action="confirm", revision=3, keys=["common.width"], terms=True, note="Ответ завода · стр. 2"))
    act(dict(action="decision", revision=4, keys=["common.width"], kind="accept"), CD)
    act(dict(action="site", revision=5, kind="approve"), GD, 422)
    assert client.get(api + "/documents/offer", headers=h).status_code == 200
    packet = client.get(api + "/documents/packet?fmt=zip", headers=h)
    assert packet.status_code == 200
    with ZipFile(BytesIO(packet.content)) as archive:
        assert len(archive.namelist()) == 12
        assert len([n for n in archive.namelist() if n.endswith("factory.docx")]) == 2
        from docx import Document
        doc = Document(BytesIO(archive.read("Внутренние/contract.docx")))
        assert len(doc.tables) == 2
        assert "Только БХ" not in doc._element.xml
    opt_url = root + "/positions/" + pid2 + "/local-options"
    opt = _ok(client.post(opt_url, headers=h, json=dict(name="Комплект", cost=1500, param_name_ru="Ширина",
                                                       param_unit="мм", param_value_ru="2200 мм")), 201)
    decision = dict(action="decision", revision=5, keys=["common.width"], kind="local",
                    option=opt["id"], final="2200 мм", note="Замена навесного оборудования")
    act(decision, CD, 422)
    _ok(client.patch(opt_url + "/" + opt["id"], headers=H(CD), json={"approve": True}))
    act(decision, CD)
    def contract():
        res = client.get(api + "/documents/contract?pid=" + pid2, headers=h)
        assert res.status_code == 200
        return str(list(load_workbook(BytesIO(res.content)).active.values))
    assert "2200 мм" in contract() and "2,4 м" not in contract()
    _ok(client.patch(opt_url + "/" + opt["id"], headers=H(CD), json={"cost": 1600}))
    assert "2200 мм" not in contract()
    batch = [dict(pid=pid, revision=7, keys=["id.maker"]), dict(pid=pid2, revision=6, keys=["common.width"])]
    assert client.post(api + "/batch/accept", headers=h, json=batch).status_code == 409
    assert len(_ok(client.get(api + "/" + pid + "/history", headers=h))) == 7
    assert _ok(client.post(api + "/batch/accept", headers=h, json=batch[:1]))["accepted"] == 1
