"""D-317 (этап 5б): опросник заводу по всем позициям; отклонения ответа завода от ТЗ и решения по ним; предупреждение в КП."""
import io
import zipfile

from tests.test_api_flow import CD, H, LOG, MGR, _ok, client  # noqa: F401


def test_deviation_decisions(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import LocalOption, Position, PositionTechParam, Task
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)
    base = f"/api/deals/{deal['id']}/client-requests"
    types = _ok(client.get(base, headers=H(MGR)))["machine_types"][:2]
    r = _ok(client.post(f"{base}/manual", headers=H(CD)), 201)
    for t, q, reqs in ((types[0], 2, [{"name": "Грузоподъёмность", "value": "не менее 14 т", "required": True},
                                      {"name": "Климатическое исполнение", "value": "до -40 °C", "required": True},
                                      {"name": "Система пожаротушения", "value": "Ansul", "required": True}]),
                       (types[1], 1, [{"name": "Объём кузова", "value": "не менее 15 м3", "required": True}])):
        _ok(client.post(f"{base}/{r['id']}/items", headers=H(CD), json={"client_text": t, "machine_type": t, "qty": q, "requirements": reqs}), 201)
    r = _ok(client.post(f"{base}/{r['id']}/submit", headers=H(CD)))
    assert r["status"] == "confirmed"
    dbase = f"/api/deals/{deal['id']}/deviations"
    d = _ok(client.get(dbase, headers=H(MGR)))
    assert d["items"] == [] and d["pending"] == 0 and d["can_edit"]        # завод ещё не ответил — отклонений нет

    # опросник одному заводу по всем позициям — ZIP с файлом на позицию
    fac = next(f for f in _ok(client.get("/api/refs/factories", headers=H(MGR))) if f["approval_status"] == "approved")
    q = client.get(f"/api/deals/{deal['id']}/questionnaire?factory_id={fac['id']}", headers=H(MGR))
    assert q.status_code == 200, q.text
    names = zipfile.ZipFile(io.BytesIO(q.content)).namelist()
    assert len(names) == 2 and names[0].startswith("01_")

    # ответ завода: грузоподъёмность 12 т (не соответствует), климат — соответствует, пожаротушение — пусто, кузов 16 м3 — ок
    with SessionLocal() as db:
        ps = {p.machine_type: p for p in db.query(Position).filter(Position.deal_id == deal["id"]).all()}
        rows = {x.customer_requirement_ru: x for x in ps[types[0]].tech_param_rows}
        rows["не менее 14 т"].value_ru = "12 т"
        rows["до -40 °C"].value_ru = "до -40 °C"
        for x in ps[types[0]].tech_param_rows:
            x.source = "factory_answer" if x.value_ru else x.source
        next(x for x in ps[types[1]].tech_param_rows if x.customer_requirement_ru == "не менее 15 м3").value_ru = "16 м3"
        db.commit()
    d = _ok(client.get(dbase, headers=H(MGR)))
    st = {x["requirement"]: x for x in d["items"]}
    assert set(st) == {"не менее 14 т", "Ansul"} and d["pending"] == 2
    assert st["не менее 14 т"]["state"] == "mismatch" and st["Ansul"]["state"] == "no_answer"
    assert st["не менее 14 т"]["source_ref"].get("item_id")
    assert any("без решения: 2" in w for w in d["warnings"])

    cap, fire = st["не менее 14 т"]["row_id"], st["Ansul"]["row_id"]
    assert client.post(f"{dbase}/{cap}", headers=H(LOG), json={"decision": "agreed", "comment": "x"}).status_code in (403, 404)
    assert client.post(f"{dbase}/{cap}", headers=H(MGR), json={"decision": "agreed"}).status_code == 422     # без комментария
    x = _ok(client.post(f"{dbase}/{cap}", headers=H(MGR), json={"decision": "alternative"}))
    assert x["decision"] == "alternative" and not x["pending"]
    x = _ok(client.post(f"{dbase}/{fire}", headers=H(MGR), json={"decision": "local_ru", "comment": "ставим Ansul в РФ",
                                                                  "option": {"supplier": "ООО Пожтех", "cost": 850000}}))
    assert x["decision"] == "local_ru" and not x["pending"]
    with SessionLocal() as db:
        assert db.query(Task).filter(Task.block == f"deviation:{cap}", Task.done_at.is_(None)).count() == 1
        opt = db.query(LocalOption).filter(LocalOption.tech_param_id == fire).one()
        assert opt.cost == 850000 and opt.supplier == "ООО Пожтех" and opt.per_unit
        assert db.get(PositionTechParam, fire).local_ru is True                 # строка не идёт заводу
    d = _ok(client.get(dbase, headers=H(MGR)))
    assert d["pending"] == 0 and not any("без решения" in w for w in d["warnings"])

    # завод прислал новое значение — решение «запросили альтернативу» устарело
    with SessionLocal() as db:
        db.get(PositionTechParam, cap).value_ru = "13 т"
        db.commit()
    d = _ok(client.get(dbase, headers=H(MGR)))
    c = next(i for i in d["items"] if i["row_id"] == cap)
    assert c["pending"] and c["stale"] and c["stale_value"] == "12 т" and d["pending"] == 1
    x = _ok(client.post(f"{dbase}/{cap}", headers=H(MGR), json={"decision": "cannot", "comment": "больше 13 т завод не даёт"}))
    d = _ok(client.get(dbase, headers=H(MGR)))
    assert d["pending"] == 0 and any("Не можем выполнить" in w for w in d["warnings"])
    with SessionLocal() as db:
        assert db.query(Task).filter(Task.block == f"deviation:{cap}").count() == 1    # повторной задачи нет

    # снять дооснащение в РФ: опция в смете удаляется, строка возвращается в запрос заводу
    _ok(client.post(f"{dbase}/{fire}", headers=H(MGR), json={"decision": ""}))
    with SessionLocal() as db:
        assert db.query(LocalOption).filter(LocalOption.tech_param_id == fire).count() == 0
        assert db.get(PositionTechParam, fire).local_ru is False
    assert _ok(client.get(dbase, headers=H(MGR)))["pending"] == 1
