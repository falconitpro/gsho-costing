"""Пакет 2 «Техники» (CCXXV–CCXLIV): входящий пакет клиента без ручного ввода — на обезличенных запросах.
Письмо без файла, запрос только с моделью, опросный лист, закупочная документация; исполнение, поля карты,
дубли, вопросы клиенту, работа без ИИ, пакетное принятие однозначных отличий."""
from app.services import client_intake as ci
from app.services import technical_case as tc
from tests.test_api_flow import H, MGR, _ok, client  # noqa: F401
from tests.test_client_request_d316 import _LLM
from sqlalchemy import select


def _seg(text, file="ТЗ.docx"):
    return {"file": file, "page": None, "sheet": "", "text": text}


def test_profile_by_description_and_requirements():
    assert ci.profile({"client_text": "ПДМ 14 т на АКБ"}) == "lhd-bev"
    assert ci.profile({"client_text": "Самосвал шахтный дизельный 30 т"}) == "truck-diesel"
    # привод назван только в требованиях
    assert ci.profile({"client_text": "Погрузочно-доставочная машина", "requirements": [{"name": "Ёмкость тяговой батареи"}]}) == "lhd-bev"
    assert ci.profile({"client_text": "Погрузочно-доставочная машина"}) == ""                 # привод неизвестен — не угадываем
    assert ci.profile({"client_text": "Погрузочно-доставочная машина"}, "lhd-cable") == "lhd-cable"   # предложение ИИ — только из списка
    assert ci.profile({"client_text": "Погрузочно-доставочная машина"}, "выдумка") == ""
    assert ci.profile({"client_text": "Зарядная станция 400 кВт"}) == "station"
    assert ci.profile({"client_text": "ПДМ дизельная с выключателем АКБ"}) == ""              # два признака привода — на выбор человека


def test_canon_links_only_unambiguous_fields():
    reqs = [{"key": "a", "name": "Грузоподъёмность", "unit": "т", "value": "не менее 14 т"},
            {"key": "b", "name": "Клиренс", "unit": "мм", "value": "не менее 300"},
            {"key": "c", "name": "Тип", "unit": "", "value": "шарнирно-сочленённая"},
            {"key": "d", "name": "Грузоподъёмность", "unit": "мм", "value": "14"}]
    ci.canon(reqs, "lhd-bev")
    assert reqs[0]["field"] == "common.payload" and reqs[0]["field_name"]
    assert reqs[1]["field"] == "common.clearance" and reqs[1]["hint"].startswith("Единица не указана")
    assert reqs[2]["field"] == ""                                # короткое общее название не привязываем
    assert reqs[3]["field"] == ""                                # другая физическая величина — не то поле
    assert reqs[0]["value"] == "не менее 14 т"                    # текст требования не меняется
    ci.canon(reqs, "")                                           # исполнение не выбрано — привязок нет
    assert not any(r["field"] for r in reqs)


def test_duplicates_become_conflicts_not_choices():
    items = [{"client_text": "ПДМ 14 т", "requirements": [
        {"key": "грузоподъемность", "name": "Грузоподъёмность", "value": "не менее 14 т", "quote": "г/п не менее 14 т", "verified": True},
        {"key": "полезная нагрузка", "name": "Полезная нагрузка", "value": "не менее 12 т", "quote": "нагрузка 12 т", "verified": True},
        {"key": "ширина", "name": "Ширина", "value": "2300", "quote": "ширина 2300"}]}]
    ci.canon(items[0]["requirements"], "lhd-bev")
    found = ci.duplicates(items)
    assert len(found) == 1 and found[0]["auto"] == "dup" and "12 т" in found[0]["text"] and len(found[0]["quotes"]) == 2
    assert [r["disputed"] for r in items[0]["requirements"][:2]] == [True, True] and not items[0]["requirements"][2].get("disputed")


def test_kind_and_journal():
    segs = [_seg("Прошу дать цену и срок на ПДМ ABC-14", ci.TEXT_FILE)]
    assert ci.kind(segs, [{"proposed_model": "ABC-14", "requirements": []}]) == "model"
    assert ci.kind(segs, [{"proposed_model": "", "requirements": [{}]}]) == "letter"
    assert ci.kind([_seg("Опросный лист на поставку самосвала", "опросник.xlsx")], []) == "form"
    assert ci.kind([_seg("Документация о закупке. Лот № 3", "док.pdf")], []) == "tender"
    assert ci.kind([_seg("Техническое задание на поставку", "файл.doc")], []) == "spec"
    files = [{"name": "a.pdf", "pages": 3}, {"name": "b.xlsx", "sheets": 1}]
    segs = [{"file": "a.pdf", "page": 1, "sheet": "", "text": "x" * 100, "ocr": True}, {"file": "a.pdf", "page": 2, "sheet": "", "text": "y" * 50}]
    log = ci.journal(files, segs, [{"file": "a.pdf", "page": 3, "sheet": "", "reason": "скан не прочитан"}])
    assert log[0]["status"] == "прочитан частично" and log[0]["chars"] == 150 and log[0]["ocr"] == 1 and log[0]["unread"] == 1
    assert log[1]["status"] == "не прочитан"


def test_local_parse_without_ai():
    types = ["Погрузочно-доставочная машина", "Самосвал подземный"]
    one = ci.local_parse([_seg("Просим предложить:\nПогрузочно-доставочная машина — 2 шт.\nГрузоподъёмность: не менее 14 т\nШирина | мм | не более 2600\nСрок поставки")], types)
    assert len(one["items"]) == 1 and one["items"][0]["qty"] == 2 and one["items"][0]["machine_type"] == types[0]
    assert [r["name"] for r in one["items"][0]["requirements"]] == ["Грузоподъёмность", "Ширина"] and one["items"][0]["requirements"][1]["unit"] == "мм"
    two = ci.local_parse([_seg("ПДМ 14 т - 3 ед\nСамосвал подземный 30 т, 2 шт.\nГрузоподъёмность: не менее 14 т")], types)
    assert [i["qty"] for i in two["items"]] == [3, 2] and two["common"] == []
    assert not two["items"][0]["requirements"] and [r["name"] for r in two["items"][1]["requirements"]] == ["Грузоподъёмность"]
    assert two["items"][1]["_flags"] == [ci.FLAG_ORDER] and "_flags" not in two["items"][0]      # требование отнесено к машине, названной выше
    head = ci.local_parse([_seg("Высота: не более 2500 мм\n1. ПДМ 14 т - 3 ед\n2) Самосвал подземный 30 т, 2 шт.")], types)
    assert [i["client_text"] for i in head["items"]] == ["ПДМ 14 т", "Самосвал подземный 30 т"]                # нумерация снята
    assert [c["name"] for c in head["common"]] == ["Высота"] and not any(i["requirements"] for i in head["items"])    # названо до машин — общее условие
    none = ci.local_parse([_seg("Добрый день, интересует техника для рудника.")], types)
    assert len(none["items"]) == 1 and none["items"][0]["qty"] is None


def test_machine_type_by_client_wording():
    types = ["Подземная погрузочно-доставочная машина", "Дизельная ПДМ", "Аккумуляторная ПДМ", "Подземный шахтный самосвал", "Шахтный самосвал на АКБ", "Сервисная машина"]
    assert ci.machine_type("Погрузочно-доставочная машина на аккумуляторной батарее грузоподъёмностью 14 т", types) == "Аккумуляторная ПДМ"
    assert ci.machine_type("Шахтный автосамосвал на АКБ грузоподъёмностью 45 т", types) == "Шахтный самосвал на АКБ"
    assert ci.machine_type("ПДМ 14 т", types) == ""                      # дизель или АКБ — неизвестно, выбирает человек
    assert ci.machine_type("Буровая установка", types) == ""


def test_field_from_confirmed_request_merges_into_profile_row():
    rows = {"common.payload": {"key": "common.payload", "name": "Номинальная грузоподъёмность", "unit": "т", "requirement": "", "required": False},
            "position.1": {"key": "position.1", "name": "Г/п машины по паспорту", "unit": "т", "requirement": "не менее 14 т", "required": True,
                           "source": {"quote": "г/п 14"}, "original": "не менее 14 т", "hint": ""},
            "position.2": {"key": "position.2", "name": "Г/п в килограммах", "unit": "кг", "requirement": "14000", "required": False,
                           "source": {}, "original": "14000", "hint": ""}}
    raw = {"position.1": {"ref": {"field": "common.payload"}}, "position.2": {"ref": {"field": "common.payload"}}}
    tc.merge_profile(rows, raw)
    assert "position.1" not in rows and rows["common.payload"]["requirement"] == "не менее 14 т" and rows["common.payload"]["required"]
    assert rows["position.2"].get("blocked") or "position.2" in rows      # второе значение не затирает первое


def _answer(types):
    return {"items": [
        {"client_text": "ПДМ 14 т на АКБ", "machine_type": types[0], "model": "", "qty": 2, "qty_quote": "ПДМ 14 т на АКБ — 2 шт.", "quote": "ПДМ 14 т на АКБ",
         "profile": "lhd-bev",
         "requirements": [{"name": "Грузоподъёмность", "unit": "т", "requirement": "не менее 14 т", "quote": "Грузоподъёмность: не менее 14 т", "required": True},
                          {"name": "Грузоподъёмность", "unit": "т", "requirement": "не менее 12 т", "quote": "грузоподъёмность не менее 12 т"},
                          {"name": "Клиренс", "unit": "мм", "requirement": "не менее 300", "quote": "Клиренс не менее 300"}]},
        {"client_text": "Погрузочно-доставочная машина малая", "machine_type": types[0], "model": "", "qty": None, "qty_quote": "",
         "quote": "Погрузочно-доставочная машина малая", "profile": "", "requirements": []}],
        "total_qty": None, "total_quote": "", "conflicts": [], "summary": "две машины"}


LETTER = ("Добрый день! Просим предложить ПДМ 14 т на АКБ — 2 шт.\nГрузоподъёмность: не менее 14 т\n"
          "В приложении указано: грузоподъёмность не менее 12 т\nКлиренс не менее 300\nТакже нужна Погрузочно-доставочная машина малая.")


def test_letter_without_files_end_to_end(client, monkeypatch):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Position
    from app.services import ai_gateway, settings_service
    monkeypatch.setattr(ai_gateway, "llm_for", lambda db, uid, task: _LLM())
    with SessionLocal() as db:
        settings_service.set_value(db, "client_request_cd_approval", False, None, "тест")
        db.commit()
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)
    base = f"/api/deals/{deal['id']}/client-requests"
    lst = _ok(client.get(base, headers=H(MGR)))
    types = lst["machine_types"][:3]
    assert "lhd-bev" in lst["profiles"]
    assert client.post(f"{base}/parse", headers=H(MGR), data={"text": "ок"}).status_code == 422       # ни файлов, ни текста
    _LLM.answer = _answer(types)
    r = _ok(client.post(f"{base}/parse", headers=H(MGR), data={"text": LETTER}), 201)
    assert "[[Файл: Текст письма]]" in _LLM.calls[-1] and "lhd-bev — " in _LLM.calls[-1]
    assert r["analysis"]["ai"] and r["kind_title"] == "Письмо" and r["analysis"]["journal"][0]["status"] == "прочитан"
    pdm, small = r["items"]
    assert pdm["profile"] == "lhd-bev" and small["profile"] == "" and ci.FLAG_PROFILE in small["flags"]
    by = {x["value"]: x for x in pdm["requirements"]}
    assert by["не менее 14 т"]["field"] == "common.payload" and by["не менее 12 т"]["disputed"] and len(pdm["requirements"]) == 3
    assert [c["auto"] for c in r["conflicts"]] == ["dup"]
    rv = r["review"]
    assert rv["machines"] == 2 and rv["conflicts"] == 1 and rv["check"] >= 2 and rv["attention"] == 1 and rv["linked"] == 3
    assert rv["items"][small["id"]]["check"]
    q = _ok(client.get(f"{base}/{r['id']}/questions", headers=H(MGR)))
    kinds = [x["kind"] for x in q["items"]]
    assert {"conflict", "qty", "profile", "unit"} <= set(kinds) and q["letter"].startswith("Добрый день") and "1. " in q["letter"]
    # менеджер закрывает исключения: исполнение, количество, противоречие
    assert client.patch(f"{base}/{r['id']}/items/{small['id']}", headers=H(MGR), json={"profile": "нет такого"}).status_code == 422
    r = _ok(client.patch(f"{base}/{r['id']}/items/{small['id']}", headers=H(MGR), json={"profile": "lhd-diesel", "qty": 1}))
    assert not next(i for i in r["items"] if i["id"] == small["id"])["flags"]
    dup = f"{base}/{r['id']}/conflicts/{r['conflicts'][0]['id']}"
    assert r["conflicts"][0]["options"] == ["не менее 14 т", "не менее 12 т"]
    assert client.post(dup, headers=H(MGR), json={"value": "не менее 99 т"}).status_code == 422
    assert client.post(dup, headers=H(MGR), json={"comment": ""}).status_code == 422
    r = _ok(client.post(dup, headers=H(MGR), json={"value": "не менее 14 т"}))                # одно нажатие: значение выбрано, второе убрано
    c = r["conflicts"][0]
    assert c["resolved"] and c["comment"] == "берём «не менее 14 т»" and [g["value"] for g in c["dropped"]] == ["не менее 12 т"]
    assert client.post(dup, headers=H(MGR), json={"value": "не менее 14 т"}).status_code == 409
    keep = next(i for i in r["items"] if i["id"] == pdm["id"])["requirements"]
    assert len(keep) == 2 and not any(x["disputed"] for x in keep) and r["review"]["conflicts"] == 0
    keep[-1] = {**keep[-1], "unlinked": True}                                       # снять привязку «Клиренс» к полю карты
    r = _ok(client.patch(f"{base}/{r['id']}/items/{pdm['id']}", headers=H(MGR), json={"requirements": keep}))
    reqs = next(i for i in r["items"] if i["id"] == pdm["id"])["requirements"]
    assert [x["field"] for x in reqs] == ["common.payload", ""] and reqs[1]["unlinked"] and len(r["conflicts"]) == 1
    r = _ok(client.post(f"{base}/{r['id']}/submit", headers=H(MGR)))
    assert r["status"] == "confirmed" and len(r["result"]["created"]) == 2
    models = _ok(client.get(f"{base}/{r['id']}/items/{pdm['id']}/models", headers=H(MGR)))
    assert isinstance(models, list)
    with SessionLocal() as db:
        ps = db.query(Position).filter(Position.deal_id == deal["id"]).all()
        assert sorted(p.tech_params["_profile"] for p in ps) == ["lhd-bev", "lhd-diesel"]
        main = next(p for p in ps if p.tech_params["_profile"] == "lhd-bev")
        row = next(x for x in main.tech_param_rows if x.customer_requirement_ru == "не менее 14 т")
        assert row.source_ref["field"] == "common.payload" and row.source_ref["file"] == "Текст письма"
        from app.services import tech_preflight
        assert tech_preflight.summary(main, tc.source(main))["profile"] == "lhd-bev"
        assert any(x["ref"].get("field") == "common.payload" for x in tc.source(main))

    # новая редакция письма: количество 3 и новое требование — однозначные отличия принимаются разом
    a = _answer(types)
    a["items"] = a["items"][:1]
    a["items"][0].update(qty=3, qty_quote="ПДМ 14 т на АКБ — 3 шт.")
    a["items"][0]["requirements"] = [a["items"][0]["requirements"][0],
                                     {"name": "Ширина машины", "unit": "мм", "requirement": "не более 2600 мм", "quote": "Ширина машины не более 2600 мм"}]
    _LLM.answer = a
    v2 = _ok(client.post(f"{base}/parse", headers=H(MGR), data={"text": LETTER.replace("2 шт", "3 шт") + "\nШирина машины не более 2600 мм"}), 201)
    kinds = sorted(c["kind"] for c in v2["changes"])
    assert "field" in kinds and "req_add" in kinds and "remove" in kinds and v2["review"]["simple"] == 2
    v2 = _ok(client.post(f"{base}/{v2['id']}/changes", headers=H(MGR)))
    assert v2["accepted"] == 2 and v2["review"]["simple"] == 0
    left = [c for c in v2["changes"] if c["decision"] == "pending"]
    assert left and all(c["kind"] in ("remove", "req_remove") for c in left)          # удаление — только по одному
    assert client.post(f"{base}/{v2['id']}/changes", headers=H(MGR)).status_code == 409
    item = next(i for i in v2["items"] if i["profile"] == "lhd-bev")
    assert item["qty"] == 3 and any(x["field"] == "common.width" for x in item["requirements"])
    _ok(client.delete(f"{base}/{v2['id']}", headers=H(MGR)))


def test_draft_is_built_when_ai_is_off(client, monkeypatch):  # noqa: F811
    from app.services import ai_gateway
    from app.adapters.llm import LLMNotConfigured

    def off(db, uid, task):
        raise LLMNotConfigured("нет ключа")
    monkeypatch.setattr(ai_gateway, "llm_for", off)
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)
    base = f"/api/deals/{deal['id']}/client-requests"
    mt = _ok(client.get(base, headers=H(MGR)))["machine_types"][0]
    r = _ok(client.post(f"{base}/parse", headers=H(MGR), data={"text": f"{mt} дизельная — 2 шт.\nШирина машины: не более 2600 мм"}), 201)
    assert not r["analysis"]["ai"] and "ИИ не подключён" in r["analysis"]["note"] and r["model"] == ""
    assert len(r["items"]) == 1 and r["items"][0]["qty"] == 2 and r["items"][0]["machine_type"] == mt
    assert r["items"][0]["requirements"][0]["verified"]
    _ok(client.delete(f"{base}/{r['id']}", headers=H(MGR)))


def test_client_wording_links_to_card_fields_by_unit():
    reqs = [{"name": "Ёмкость батареи", "value": "не менее 350 кВт·ч", "unit": ""}, {"name": "Ёмкость АКБ", "value": "600 А·ч", "unit": ""},
            {"name": "Напряжение батареи", "value": "650", "unit": "В"}, {"name": "Время зарядки", "value": "не более 2 ч", "unit": ""},
            {"name": "Преодолеваемый уклон", "value": "14 град", "unit": ""}, {"name": "Температура эксплуатации", "value": "от -20 до +40 °C", "unit": ""},
            {"name": "Мощность двигателя", "value": "200 кВт", "unit": ""}, {"name": "Ёмкость батареи", "value": "большая", "unit": ""}]
    ci.canon(reqs, "lhd-bev")
    assert [r["field"] for r in reqs] == ["battery.energy", "battery.capacity", "battery.voltage", "charger.duration", "common.grade", "common.ambient", "", ""]
    assert reqs[3]["hint"] == "В единицах карты: не более 120 мин" and reqs[4]["hint"].startswith("В единицах карты: 24,9 %") and reqs[5]["hint"] == ""
    assert reqs[0]["value"] == "не менее 350 кВт·ч"                      # текст клиента не переписывается
    diesel = [{"name": "Мощность двигателя", "value": "200 кВт", "unit": ""}]
    assert ci.canon(diesel, "lhd-diesel")[0]["field"] == "diesel.power"
    assert ci._hint("от 5 до 3 °C", "°C") == "Проверьте границы диапазона" and ci._hint("-20…+40 °С", "°C") == ""


def test_commercial_terms_are_not_requirements():
    seg = _seg("ПДМ на АКБ 14 т — 2 шт.\nГрузоподъёмность: 14 т\nСрок поставки — 180 дней\nГарантия: 12 месяцев\n2. Самосвал подземный 30 т, 1 шт.\nОбъём кузова: 15 м3")
    raw = ci.local_parse([seg], ["Самосвал подземный"])
    assert [[r["name"] for r in i["requirements"]] for i in raw["items"]] == [["Грузоподъёмность"], ["Объём кузова"]]
    assert [t["quote"] for t in ci.terms([seg])] == ["Срок поставки — 180 дней", "Гарантия: 12 месяцев"]


def test_disputes_follow_edits_and_one_click_choice():
    from types import SimpleNamespace as NS
    row = lambda v: {"key": "грузоподъемность" + ("" if v == "14 т" else " ·1"), "name": "Грузоподъёмность", "value": v, "field": "common.payload",
                     "field_name": "Номинальная полезная нагрузка", "quote": f"Грузоподъёмность: {v}", "verified": True}
    it = NS(id="i1", client_text="ПДМ", removed=False, requirements=[row("14 т"), row("15 т"), {"key": "ширина", "name": "Ширина", "value": "2600 мм"}])
    req = NS(items=[it], conflicts=[{"id": "ai1", "text": "от модели", "resolved": False}])
    ci.sync_disputes(req)
    dup = req.conflicts[1]
    assert [c.get("auto") for c in req.conflicts] == [None, "dup"] and dup["options"] == ["14 т", "15 т"] and not dup["resolved"]
    assert [r["disputed"] for r in it.requirements] == [True, True, False]
    ci.sync_disputes(req)
    assert req.conflicts[1]["id"] == dup["id"]                             # повторный пересчёт не плодит противоречия
    assert not ci.choose(req, dup, "16 т")                                 # чужое значение выбрать нельзя
    gone = ci.choose(req, req.conflicts[1], "14 т")
    assert [g["value"] for g in gone] == ["15 т"] and len(it.requirements) == 2
    req.conflicts[1].update(resolved=True, comment="берём «14 т»")
    ci.sync_disputes(req)
    assert not any(r["disputed"] for r in it.requirements) and req.conflicts[1]["resolved"] and len(req.conflicts) == 2   # решение осталось в истории
    it.requirements = it.requirements + [row("16 т")]                      # менеджер снова внёс другое значение — новый спор
    ci.sync_disputes(req)
    assert sum(not c.get("resolved") for c in req.conflicts if c.get("auto") == "dup") == 1
    it.removed = True
    ci.sync_disputes(req)
    assert not any(r["disputed"] for r in it.requirements)


def test_preflight_shows_ready_conversion_for_convertible_units():
    from app.services import tech_preflight as pre
    rows = {"a": {"name": "Грузоподъёмность", "unit": "кг", "requirement": "не менее 14 т"},
            "b": {"name": "Ширина", "unit": "мм", "requirement": "не более 2,6 м"},
            "c": {"name": "Мощность", "unit": "кВт", "requirement": "200 кг"}}
    found = pre.issues(rows)
    # Условие клиента не переписывается: предупреждение остаётся, но пересчёт уже посчитан — менеджер только сверяет.
    assert found["a"]["reason"] == "Единица поля: кг, в тексте: т. В единицах карты: не менее 14000 кг. Сверьте пересчёт"
    assert "В единицах карты: не более 2600 мм" in found["b"]["reason"] and found["c"]["reason"].endswith("Проверьте пересчёт")
    legacy = pre.issues({"a": {**rows["a"], "checked": {"stamp": found["a"]["stamp"]}}})
    assert "a" not in legacy                                                          # отметка о проверке действует
    import json
    from hashlib import sha256
    old = sha256(json.dumps(["Единица поля: кг, в тексте: т. Проверьте пересчёт", [("a", "не менее 14 т", "кг")]], ensure_ascii=False).encode()).hexdigest()
    assert found["a"]["stamp"] == old                                                 # отпечаток прежний: отмеченное раньше не всплывает заново
    from app.services.tech_bounds import compare
    assert compare("14000", "не менее 14 т", "кг")[0] == "match" and compare("13", "не менее 14 т", "т")[0] == "mismatch"


def test_common_site_conditions_spread_in_one_decision(client, monkeypatch):  # noqa: F811
    from app.services import ai_gateway

    def off(db, uid, task):   # ИИ отключён — работа не останавливается
        raise ai_gateway.AiBlocked("ИИ не подключён — ключ задаёт владелец")
    monkeypatch.setattr(ai_gateway, "llm_for", off)
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)
    base = f"/api/deals/{deal['id']}/client-requests"
    text = ("Условия рудника:\nТемпература эксплуатации: от -20 до +40 °C\nВысота выработки: не более 4500 мм\n"
            "1. ПДМ на АКБ 14 т — 2 шт.\nГрузоподъёмность: не менее 14 т\nТемпература эксплуатации: от -10 до +35 °C\n"
            "2. Шахтный самосвал на АКБ 45 т — 1 шт.\nГрузоподъёмность: 45 т")
    r = _ok(client.post(f"{base}/parse", headers=H(MGR), data={"text": text}), 201)
    shared = r["analysis"]["common"]
    assert not r["analysis"]["ai"] and r["analysis"]["note"] == "ИИ не подключён"
    assert [x["name"] for x in shared["rows"]] == ["Температура эксплуатации", "Высота выработки"] and all(x["verified"] for x in shared["rows"])
    assert r["review"]["common"] == 2 and any("общие условия" in b for b in r["blockers"])
    assert client.post(f"{base}/{r['id']}/common", headers=H(MGR), json={"action": "иначе"}).status_code == 422
    r = _ok(client.post(f"{base}/{r['id']}/common", headers=H(MGR), json={"action": "apply"}))
    first, second = r["items"]
    assert [x["name"] for x in first["requirements"]] == ["Грузоподъёмность", "Температура эксплуатации", "Высота выработки"]   # своё значение машины не затёрто
    assert first["requirements"][1]["value"] == "от -10 до +35 °C" and first["requirements"][2]["shared"]
    assert [x["value"] for x in second["requirements"]] == ["45 т", "от -20 до +40 °C", "не более 4500 мм"]
    assert r["analysis"]["common"]["state"] == "applied" and r["analysis"]["common"]["added"] == 3 and r["review"]["common"] == 0
    assert not any("общие условия" in b for b in r["blockers"])
    assert client.post(f"{base}/{r['id']}/common", headers=H(MGR), json={"action": "skip"}).status_code == 409


def test_model_fit_and_unconfirmed_prefill(client):  # noqa: F811
    """Подбор модели показывает соответствие требованиям; известные значения переносятся только как подсказка заводу."""
    from app.db import SessionLocal
    from app.models import Deal, EquipmentExecution, EquipmentModel, Factory, MachineType, MachineSection, Position
    from app.services import settings_service, tech_assembly, technical_case
    import uuid
    A, B = f"BH-14E-{uuid.uuid4().hex[:6]}", f"BH-10E-{uuid.uuid4().hex[:6]}"
    with SessionLocal() as db:
        settings_service.set_value(db, "client_request_cd_approval", False, None, "тест")
        kind = f"Учебная ПДМ на АКБ {uuid.uuid4().hex[:8]}"
        db.add(MachineType(name=kind, status="approved", section_id=db.scalar(select(MachineSection.id).limit(1))))
        fac = db.scalars(select(Factory)).first()
        good = EquipmentModel(factory_id=fac.id, machine_type=kind, model=A, trademark="DEMO", status="approved")
        weak = EquipmentModel(factory_id=fac.id, machine_type=kind, model=B, status="approved")
        db.add_all([good, weak])
        db.flush()
        rows = lambda load, gap: [{"no": 1, "code": "2.1", "name_ru": "Грузоподъёмность", "unit": "т", "value_ru": load},   # noqa: E731
                                  {"no": 2, "code": "2.2", "name_ru": "Клиренс", "unit": "мм", "value_ru": gap},
                                  {"no": 4, "code": "2.4", "name_ru": "Ёмкость батареи", "unit": "кВт·ч", "value_ru": "360"},
                                  {"no": 3, "code": "9.9", "name_ru": "Закупочная цена", "unit": "", "value_ru": "100", "local_ru": True}]
        db.add_all([EquipmentExecution(model_id=good.id, name="базовое", tech_params=rows("14", "320"), status="approved"),
                    EquipmentExecution(model_id=weak.id, name="базовое", tech_params=rows("10", "320"), status="approved"),
                    EquipmentExecution(model_id=good.id, name="черновик", tech_params=rows("99", "1") + rows("99", "1"), status="pending")])
        db.commit()
        refs = {"good": f"m:{good.id}", "weak": f"m:{weak.id}"}
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)
    base = f"/api/deals/{deal['id']}/client-requests"
    r = _ok(client.post(f"{base}/parse", headers=H(MGR), data={"text": "1. ПДМ на АКБ 14 т — 1 шт.\nГрузоподъёмность: не менее 14 т\nКлиренс: не менее 300 мм\nШирина: не более 2600 мм"}), 201)
    it = r["items"][0]
    if it["machine_type"] != kind:
        it = _ok(client.patch(f"{base}/{r['id']}/items/{it['id']}", headers=H(MGR), json={"machine_type": kind}))["items"][0]
    found = {m["model"]: m for m in _ok(client.get(f"{base}/{r['id']}/items/{it['id']}/models", headers=H(MGR)))}
    assert found[A]["fit"] == {"ok": 2, "off": 0, "none": 1, "total": 3} and found[A]["carry"] == 3   # внутренняя строка и черновое исполнение не участвуют
    assert found[B]["fit"]["off"] == 1 and found[B]["deviations"] == [{"name": "Грузоподъёмность", "requirement": "не менее 14 т", "value": "10 т"}]
    assert list(found).index(A) < list(found).index(B)                                           # без отклонений — выше
    assert client.patch(f"{base}/{r['id']}/items/{it['id']}", headers=H(MGR), json={"pick": "m:нет"}).status_code == 422
    it = _ok(client.patch(f"{base}/{r['id']}/items/{it['id']}", headers=H(MGR), json={"pick": refs["good"]}))["items"][0]
    assert it["proposed_model"] == A and it["source"]["pick"]["carry"] == 3 and "каталог" in it["source"]["pick"]["origin"]
    it = _ok(client.patch(f"{base}/{r['id']}/items/{it['id']}", headers=H(MGR), json={"machine_type": ""}))["items"][0]
    assert "pick" not in it["source"] and not it["proposed_model"]
    it = _ok(client.patch(f"{base}/{r['id']}/items/{it['id']}", headers=H(MGR), json={"machine_type": kind, "pick": refs["good"]}))["items"][0]
    it = _ok(client.patch(f"{base}/{r['id']}/items/{it['id']}", headers=H(MGR), json={"proposed_model": "Другая"}))["items"][0]
    assert "pick" not in it["source"]                                                                          # модель изменена вручную — выбор снят
    it = _ok(client.patch(f"{base}/{r['id']}/items/{it['id']}", headers=H(MGR), json={"pick": refs["good"]}))["items"][0]
    for c in [c for c in _ok(client.get(base, headers=H(MGR)))["versions"][0]["conflicts"] if not c["resolved"]]:
        _ok(client.post(f"{base}/{r['id']}/conflicts/{c['id']}", headers=H(MGR), json={"comment": "оба условия действуют"}))
    done = _ok(client.post(f"{base}/{r['id']}/submit", headers=H(MGR)))
    assert done["status"] == "confirmed", done
    with SessionLocal() as db:
        pos = db.scalars(select(Position).where(Position.deal_id == deal["id"])).one()
        by = {x.name_ru: x for x in pos.tech_param_rows}
        assert not any((x.value_ru or "").strip() for x in pos.tech_param_rows if x.code not in ("1.1", "1.2"))   # в строки позиции значения не пишутся
        assert by["Грузоподъёмность"].source_ref["prefill"] == {"value": "14 т", "origin": "каталог · исполнение «базовое»", "model": A, "confirmed": False}
        assert by["Клиренс"].source_ref["prefill"]["value"] == "320 мм" and pos.factory_id is None
        assert pos.tech_params["_pick"]["carried"] == 3 and pos.model == A
        extra = by["Ёмкость батареи"]                                                                           # клиент не спрашивал, но поле карты известно — строка-подсказка
        assert extra.source_ref["field"] == "battery.energy" and extra.source_ref["prefill"]["value"] == "360" and not extra.customer_requirement_ru
        hints = {x["name_ru"]: x["value"] for x in tech_assembly.inputs(pos)}
        assert hints["Грузоподъёмность"] == "14 т" and hints["Клиренс"] == "320 мм"                                  # в карте это подсказка заводу
        assert db.get(Deal, deal["id"]) is not None and technical_case.latest(db, pos.id) is None                 # карта не собрана, ответов нет


def test_requirement_is_not_glued_to_a_similar_row():
    """«Высота выработки» — условие объекта, а не высота машины: к строке шаблона относится только уточнение."""
    from app.services import client_request as cr

    class Row:
        def __init__(self, name):
            self.name_ru, self.source_ref = name, {}
    rows = [Row("Высота"), Row("Грузоподъёмность номинальная"), Row("Ширина машины")]
    find = lambda name: getattr(cr._find_row(rows, {"key": cr._key(name)}), "name_ru", None)   # noqa: E731
    assert find("Высота выработки") is None and find("Ширина") is None
    assert find("Грузоподъёмность") == "Грузоподъёмность номинальная" and find("Высота") == "Высота"


def test_models_without_data_go_last():
    rows = [{"name": "Грузоподъёмность", "unit": "т", "value": "14", "code": ""}, {"name": "Время зарядки", "unit": "ч", "value": "3", "code": ""}]
    reqs = ci.canon([{"key": "a", "name": "Грузоподъёмность", "unit": "", "value": "не менее 14 т"}, {"key": "b", "name": "Время зарядки", "unit": "", "value": "не более 2 ч"},
                     {"key": "c", "name": "Влажность воздуха", "unit": "", "value": "до 95 %"}], "lhd-bev")
    got = ci.fit(reqs, rows, "lhd-bev")
    assert got["ok"] == 1 and [d["name"] for d in got["off"]] == ["Время зарядки"] and got["none"] == ["Влажность воздуха"]
    assert got["off"][0]["value"] == "3 ч"                                                   # единица видна рядом со значением
    assert ci.fit(reqs, [], "lhd-bev") == {"ok": 0, "off": [], "none": ["Грузоподъёмность", "Время зарядки", "Влажность воздуха"], "total": 3}


def test_local_parse_reads_tables_word_quantities_and_units_in_names():
    """Испытания CCXLI–CCXLIV: строка состава таблицы и лист машины — одна машина; количество словами; единица в названии; свободный текст."""
    types = ["Аккумуляторная ПДМ", "Шахтный самосвал на АКБ", "Дизельная ПДМ"]
    raw = ci.local_parse([_seg("№ | Наименование | Количество\n1 | Шахтный самосвал на АКБ 45 т | 3 шт.", "т.xlsx"),
                          _seg("Шахтный самосвал на АКБ 45 т — 3 шт.\nПараметр | Ед. изм. | Требование\nГрузоподъёмность | т | не менее 45 т", "т.xlsx")], types)
    assert [(i["client_text"], i["qty"], len(i["requirements"])) for i in raw["items"]] == [("Шахтный самосвал на АКБ 45 т", 3, 1)]
    raw = ci.local_parse([_seg("Дизельная ПДМ — 1 шт.\nВопрос | Ответ заказчика\nГрузоподъёмность, т | 10\nШирина машины (мм) | не более 2300\nСистема пожаротушения | наличие")], types)
    rows = raw["items"][0]["requirements"]
    assert [(r["name"], r["unit"]) for r in rows] == [("Грузоподъёмность", "т"), ("Ширина машины", "мм"), ("Система пожаротушения", "")]
    assert rows[0]["quote"] == "Грузоподъёмность, т | 10"                      # исходная строка клиента сохранена
    prose = ("Коллеги, добрый день. Нам на рудник нужна погрузочно-доставочная машина на аккумуляторах, две единицы. Машина должна возить "
             "не меньше четырнадцати тонн и проходить в узкую выработку. Ковш кубов на шесть. Зарядка желательно не дольше двух часов, прошу дать предложение.")
    raw = ci.local_parse([_seg(prose, ci.TEXT_FILE)], types)
    it = raw["items"][0]
    assert it["qty"] == 2 and it["client_text"].startswith("Нам на рудник нужна") and it["_flags"] == [ci.FLAG_PROSE] and not it["requirements"]
    short = ci.local_parse([_seg("Здравствуйте. Просим КП на аккумуляторную ПДМ УЧ-14E — 1 шт.", ci.TEXT_FILE)], types)["items"][0]
    assert short["client_text"] == "Просим КП на аккумуляторную ПДМ УЧ-14E" and not short.get("_flags")


def test_pdf_table_is_read_by_rows_and_docx_in_document_order(tmp_path):
    import pymupdf
    from docx import Document
    from app.services import client_request as cr
    from app.services.contract_recognize import file_text
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 80), "1. Дизельная ПДМ 10 т — 1 шт.", fontname="helv", fontsize=11)   # кириллица в PDF не важна: проверяется сборка строк
    y = 110
    for name, unit, value in (("Payload", "t", "min 10 t"), ("Bucket volume", "m3", "min 4 m3"), ("Engine power", "kW", "min 200 kW"),
                              ("Width", "mm", "max 2300 mm"), ("Height", "mm", "max 2400 mm"), ("Clearance", "mm", "min 300 mm")):
        for x, t in ((72, name), (250, unit), (330, value)):
            page.insert_text((x, y), t, fontname="helv", fontsize=11)
        y += 22
    assert "Payload | t | min 10 t" in cr._page_text(page) and "Clearance | mm | min 300 mm" in cr._page_text(page)
    text = pdf.new_page()
    text.insert_textbox((72, 72, 520, 400), "This page is ordinary prose without any table. " * 12, fontname="helv", fontsize=11)
    assert " | " not in cr._page_text(text)                                   # обычный текст не трогаем
    d = Document()
    d.add_paragraph("1. Первая машина — 2 шт.")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Ширина", "не более 2600 мм"
    d.add_paragraph("2. Вторая машина — 3 шт.")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Ширина", "не более 3200 мм"
    d.add_paragraph("")
    path = str(tmp_path / "tz.docx")
    d.save(path)
    assert file_text(path).splitlines() == ["1. Первая машина — 2 шт.", "Ширина | не более 2600 мм", "2. Вторая машина — 3 шт.", "Ширина | не более 3200 мм"]


def test_named_catalog_model_is_spotted_without_ai(client, monkeypatch):  # noqa: F811
    from app.adapters.llm import LLMNotConfigured
    from app.db import SessionLocal
    from app.models import EquipmentModel
    from app.services import ai_gateway

    def off(db, uid, task):
        raise LLMNotConfigured("нет ключа")
    monkeypatch.setattr(ai_gateway, "llm_for", off)
    with SessionLocal() as db:
        m = db.scalars(select(EquipmentModel).where(EquipmentModel.status == "approved")).first()
        name, kind = f"SPOT-{uuid_tail()}", m.machine_type
        db.add(EquipmentModel(machine_type=kind, model=name, factory_id=m.factory_id, trademark=m.trademark, status="approved"))
        db.commit()
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)
    base = f"/api/deals/{deal['id']}/client-requests"
    r = _ok(client.post(f"{base}/parse", headers=H(MGR), data={"text": f"Здравствуйте. Просим КП на машину {name} — 1 шт."}), 201)
    assert r["items"][0]["proposed_model"] == name and r["items"][0]["machine_type"] == kind and r["items"][0]["qty"] == 1
    _ok(client.delete(f"{base}/{r['id']}", headers=H(MGR)))


def uuid_tail() -> str:
    import uuid
    return uuid.uuid4().hex[:6].upper() + "7"


def test_past_model_requires_visible_deal(client):
    from app.db import SessionLocal
    from app.models import Factory, Position
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "стенд"}), 201)
    with SessionLocal() as db:
        kind = "Тест " + uuid_tail()
        pos = Position(deal_id=deal["id"], factory_id=db.scalar(select(Factory.id)), machine_type=kind, model="Тест", unit_price=0, type_from_catalog=False)
        db.add(pos)
        db.flush()
        ref = "p:" + pos.id
        assert not ci.models(db, "other", kind, visible=lambda d: False)
        assert not ci.pick(db, "other", kind, "", ref, lambda d: False)
        assert ci.pick(db, "other", kind, "", ref, lambda d: d.id == deal["id"])["model"] == "Тест"
