from io import BytesIO
from docx import Document
from tests.test_api_flow import client, _ok, H, MGR, CD, LOG  # noqa: F401


def test_multi_model_kp(client, monkeypatch, tmp_path):
    def get(path, who=MGR):
        return _ok(client.get(path, headers=H(who)))
    def post(path, body, who=CD, code=200):
        return _ok(client.post(path, headers=H(who), json=body), code)
    customer = get("/api/refs/clients?q=7701234567")[0]["id"]
    factory = get("/api/refs/factories")[0]["id"]
    deal = post("/api/deals", {"client_id":customer,"site":"Проверка построчного КП"}, MGR, 201)
    root = "/api/deals/" + deal["id"]
    ids = []
    for model, qty in [("ACY307G",7),("AJK320C",3),("AJK315H",4)]:
        ids.append(post(root+"/positions", {"factory_id":factory,"model":model,"qty":qty,"machine_type":"ПДМ",
                        "unit_price":10000,"currency":"CNY"}, MGR, 201)["id"])
    # Приёмка на настоящем дубликате API: источник остаётся в черновике без цены.
    source_root = root
    deal = post(root+"/duplicate",{"copy_calcs":True,"comment":"Контрольный дубликат на изолированном стенде"},CD,201)
    assert deal["number"] == get(source_root)["number"] + "-1"   # первая копия заявки — «-1»
    root = "/api/deals/"+deal["id"]
    price_order=["ACY307G","AJK320C","AJK315H"]
    ids = [next(p["id"] for p in deal["positions"] if p["model"]==m) for m in price_order]
    vid = get(root)["offer"]["id"]
    post(root+"/send-to-calc",{},MGR)
    post(root+"/logistics/batches", {"position_ids":ids, "items":{"broker_rub":3000,"door_to_door":{"amount":10000,"currency":"CNY"},
                                      "comments":{"broker_rub":"подтверждено","door_to_door":"подтверждено"}}},LOG,201)
    for pid in ids:
        _ok(client.put(root+"/logistics/positions/"+pid,headers=H(LOG),json={"hs_code":"8429519000","util_applies":False}))
    post(root+"/logistics/complete",{},LOG)
    url = root+"/variants/"+vid+"/model-prices"
    p = {"prices":{pid:{"unit":unit} for pid,unit in zip(ids,[30000,40000,50000])}}
    assert client.post(url,headers=H(MGR),json=p).status_code == 403
    assert post(url,p)["amount"] == 530000
    assert get(root,CD)["offer"]["price_rub"] is None
    assert post(url+"?preview=false",p)["amount"] == 530000
    schemes = get("/api/refs/payment-schemes",CD)
    calc = get(root+"/calc",CD)
    post(root+"/payment-terms", {"client_payments":schemes[0]["lines"],"factory_payments":{i:calc["payment_terms"]["default_factory"] for i in ids}})
    assert post(root+"/submit",{})["status"] == "approved"
    p["prices"][ids[1]].update(count=1,discount={"kind":"amount","value":1000})
    before = post(url,p)
    assert before["amount"] == 529000
    r1 = post(url+"?preview=false",p)
    assert r1["no"] == 1
    p["discount"] = {"kind":"amount","value":1400}
    after = post(url,p)
    assert after["amount"] == 527600 and after["margin"] < before["margin"]
    assert all(after["models"][k]["margin"] < before["models"][k]["margin"] for k in ids)
    r2 = post(url+"?preview=false",p)
    assert r2["no"] == 2
    for rev,expected in [(r1,"39 000.00"),(r2,"38 900.00")]:
        f = client.get(root+"/kp/revisions/"+rev["id"]+"/file",headers=H(CD))
        assert f.status_code == 200
        text = " ".join(c.text for t in Document(BytesIO(f.content)).tables for row in t.rows for c in row.cells)
        assert expected in text and all(m in text for m in ["ACY307G","AJK320C","AJK315H"])

    def history():
        return get(root+"/kp/revisions", CD)["rows"]

    original = client.get(root+"/kp/revisions/"+r1["id"]+"/file", headers=H(CD)).content
    # Profit includes the client FX effect. The default 530k schedule reproduces the approved calculation.
    initial = {"prices": {i: {"unit": n} for i, n in zip(ids, [30000, 40000, 50000])}}
    assert history()[0]["margin_pct"] == post(url, initial)["margin"]
    rate = after["rate"]
    extra = round(rate * 10000, 2)
    post(root+"/kp/revisions", {"changes": {vid: {"extras": [{"name": "Обучение", "price_rub": extra}]}},
                               "description": "Отдельная услуга"}, CD, 201)
    assert client.post(url+"?preview=false&expected_revision=2", headers=H(CD), json=p).status_code == 409
    before_history = history()
    pv = post(url, p)
    q = pv["quote"]
    assert pv["amount"] == 527600 and q["extras"] == 10000 and q["net"] == 537600
    assert before_history[-1]["margin_pct"] == q["margin"]
    assert q["gross"] == round(q["net"] * (1 + q["vat_pct"] / 100), 2)
    assert history() == before_history
    issued = post(url+f"?preview=false&expected_revision={q['revision']}", p)
    assert issued["margin_pct"] == q["margin"] and history()[-1]["price"] == q["net"]
    assert history()[-1]["sent_at"] is None
    file = client.get(root+"/kp/revisions/"+issued["id"]+"/file", headers=H(CD))
    rows = {r.cells[0].text: r.cells[-1].text for t in Document(BytesIO(file.content)).tables for r in t.rows}
    assert not any("с НДС" in label for label in rows)
    for label, amount in [("Стоимость оборудования, CNY без НДС", pv["amount"]), ("Обучение", q["extras"]),
                          ("Итого, CNY без НДС", q["net"])]:
        assert rows[label] == f"{amount:,.2f}".replace(",", " ")
    assert client.get(root+"/kp/revisions/"+r1["id"]+"/file", headers=H(CD)).content == original

    # Перевыпуск не создаёт коммерческую редакцию. Только подтверждение сохраняет копии.
    import shutil
    if not shutil.which("soffice") and not shutil.which("libreoffice"):
        def fake_pdf(path, directory):
            out = tmp_path / "preview.pdf"
            out.write_bytes(b"%PDF-test")
            return str(out)
        monkeypatch.setattr("app.api.pricing._to_pdf", fake_pdf)
    source_doc = Document(BytesIO(file.content))
    assert source_doc._element.xml.count("Волохов Сергей") == 2
    reissue = root + "/kp/reissue"
    assert client.post(reissue, headers=H(LOG), json={}).status_code in (403, 404)
    preview = post(reissue, {})
    assert preview["pdf"].startswith("JVBER") and preview["active"] and preview["verified"]
    assert preview["prices"][0]["amount"] == q["net"] and preview["prices"][0]["currency"] == "CNY"
    assert get(reissue+"s") == []
    other = {"contact": "Тестов Иван", "contact_title": "Менеджер", "contacts": "test@example.org",
             "signer": "Примерова Анна", "signer_title": "Директор"}
    assert client.post(reissue, headers=H(CD), json={"people":{"contact":" "}}).status_code == 422
    assert client.post(reissue, headers=H(CD), json={"preview_hash":preview["preview_hash"],"people":other}).status_code == 409
    preview = post(reissue, {"people":other})
    assert client.post(reissue, headers=H(CD), json={"preview_hash":"obsolete"}).status_code == 409
    confirm = {"preview_hash":preview["preview_hash"],"people":other}
    saved = post(reissue, confirm)["history"][0]
    assert client.get(saved["old"],headers=H(CD)).content == file.content
    assert client.get(saved["pdf"],headers=H(CD)).content.startswith(b"%PDF")
    new_word = client.get(saved["word"],headers=H(CD)).content
    assert new_word == client.get(root+"/kp/file",headers=H(CD)).content
    xml = Document(BytesIO(new_word))._element.xml
    assert all(value in xml for value in other.values()) and "Волохов Сергей" not in xml and "cd@example.com" not in xml
    assert client.post(reissue, headers=H(CD), json=confirm).status_code == 409
    assert history()[-1]["id"] == issued["id"]

    # Duplicate through the real workflow, then try bad data only on the duplicate.
    clone = post(root+"/duplicate", {"copy_calcs": True, "comment": "ТЕСТ. Ошибочные данные. Не отправлять."}, CD, 201)
    dup = "/api/deals/"+clone["id"]
    assert clone["number"] == get(source_root)["number"] + "-2"  # следующая копия той же заявки — «-2»
    assert clone["id"] != deal["id"] and clone["status"] == "draft" and clone["offer"]["price_rub"] is None
    assert sorted((x["model"],x["qty"]) for x in clone["positions"]) == [("ACY307G",7),("AJK315H",4),("AJK320C",3)]
    post(dup+"/send-to-calc",{},MGR)
    post(dup+"/logistics/complete",{},LOG)
    new_url = dup+"/variants/"+clone["offer"]["id"]+"/model-prices"
    clean = {x["id"]: {"unit": 30000} for x in clone["positions"]}
    first = next(iter(clean))
    for prices in [{}, {**clean, first: {"unit": -1}}, {**clean, first: {"unit": 0}},
                   {**clean, first: {"unit": 1, "count": 15}}, {**clean, first: {"unit": 123, "count": 1, "discount": {"value": 100}}}]:
        r = client.post(new_url+"?preview=false", headers=H(CD), json={"prices": prices})
        assert r.status_code == 422, r.text
    assert get(dup, CD)["offer"]["price_rub"] is None and get(dup+"/kp/revisions",CD)["rows"] == []
    assert get(root, CD)["status"] == "approved" and history()[-1]["id"] == issued["id"]

    # Только тестовая БД: ручная отправка через Outlook, писем не отправляем.
    from app.db import SessionLocal  # noqa: F811
    from app.models import Deal
    from app.services.legal_contracts import deal_client_terms
    from app.services.legal_sale import build_sale_context, SaleChoice, render_sale_documents
    monkeypatch.setenv("ACCEPTED_KP_PILOT",deal["id"])
    info=get(root+"/kp/recipients")
    receipt={"recipients":[info["recipients"][0]["email"]],"sent_file_hash":info["candidate_file"]["hash"]}
    assert client.post(root+"/kp-sent",headers=H(MGR),json={**receipt,"sent_file_hash":"bad"}).status_code==409
    assert post(root+"/kp-sent",receipt,MGR)["status"]=="kp_sent"
    # Выпустили более поздний черновик с иной ценой. Клиент его не принимал.
    post(root+"/kp/revisions",{"changes":{vid:{"extras":[{"name":"Черновой вариант","price_rub":extra*2}]}},"description":"Не отправлять"},CD,201)
    choices=get(root+"/handover-options")["options"]
    assert len(choices)==1 and choices[0]["id"]==issued["id"] and choices[0]["total"]==655872
    body=dict(outcome="won",reason="Условия",won_variant_id=vid,offer_id=issued["id"],offer_hash=choices[0]["hash"],acceptance_basis="Учебный протокол № 1",full_scope=True)
    for bad,code in [({"full_scope":False},422),({"acceptance_basis":""},422),({"offer_hash":"wrong"},409),({"offer_id":r1["id"]},409),({"won_variant_id":clone["offer"]["id"]},409)]:
        assert client.post(root+"/outcome",headers=H(CD),json={**body,**bad}).status_code==code
    assert post(root+"/outcome",body)["status"]=="contract"
    preview = post(reissue, {})
    assert not preview["active"] and "принято клиентом" in preview["source"]
    assert preview["prices"][0]["amount"] == q["net"]
    assert not post(reissue, {"preview_hash":preview["preview_hash"]})["active"]
    assert get(root)["status"] == "contract"
    plan_path=root+"/execution/machine-groups"
    plan=get(root+"/execution/stages")["machine_groups"]
    assert plan["revision"]==0 and plan["groups"]==[]
    allocations=[]
    for l in plan["lines"]:
        subsets=[(3,4000,"2027-04-15"),(4,8000,"2027-06-15")] if l["qty"]==7 else [(l["qty"],5000,"2027-05-15")]
        for i,(qty,hours,day) in enumerate(subsets,1):
            allocations.append(dict(line=l["n"],qty=qty,label=f"Партия {i}",service_hours=hours,planned_delivery=day))
    payload=dict(snapshot=plan["snapshot"],revision=0,reason="Тест: раздельная поставка",groups=allocations)
    def put(p,who=CD):
        return client.put(plan_path,headers=H(who),json=p)
    assert put(payload,LOG).status_code==403
    assert put({**payload,"snapshot":"чужое КП"}).status_code==409
    for bad in [allocations[:-1],[{**allocations[0],"qty":allocations[0]["qty"]+1},*allocations[1:]],
                [{**allocations[0],"price":1},*allocations[1:]]]:
        assert put({**payload,"groups":bad}).status_code==422
    assert _ok(put(payload))["revision"]==1
    assert put(payload).status_code==409
    assert get(root+"/execution/stages")["machine_groups"]["groups"]==allocations
    # Этап 3: доукомплектование в РФ — группа машин, договор поставщика, НДС, срок не позже поставки группы.
    rf_path=root+"/execution/rf-addons"
    o_acy=post(root+"/positions/"+ids[0]+"/local-options",{"name":"Пожаротушение","qty":1,"supplier":"ООО Тест","cost":100000,"supplier_lead_days":30,"param_name_ru":"Система пожаротушения","param_value_ru":"автоматическая"},CD,201)
    o_ajk=post(root+"/positions/"+ids[1]+"/local-options",{"name":"Видеорегистратор","qty":1,"supplier":"ООО Тест","cost":20000,"supplier_lead_days":20,"param_name_ru":"Видеорегистратор","param_value_ru":"4 камеры"},CD,201)
    rf=get(rf_path,CD)
    by={r["id"]:r for r in rf["rows"]}
    assert by[o_acy["id"]]["groups"]==["Партия 1","Партия 2"] and "Выберите группу машин" in by[o_acy["id"]]["issues"]
    assert by[o_ajk["id"]]["group_label"]=="Партия 1" and by[o_ajk["id"]]["deadline"]=="2027-05-15"   # одна группа — привязка сама
    assert get(root+"/execution/stages")["rf_addons"]["summary"]["total"]==2
    def patch_rf(oid,body,who=CD):
        return client.patch(rf_path+"/"+oid,headers=H(who),json=body)
    assert patch_rf(o_acy["id"],{"group_label":"Партия 9"}).status_code==422
    assert patch_rf(o_acy["id"],{"group_label":"Партия 1"},LOG).status_code==403
    with SessionLocal() as db:
        from app.models import Contract
        alien=Contract(direction="expense",kind="supplier",number="П-ЧУЖОЙ",cp_name="ООО Другое",vat_mode="included",vat_rate=22)
        own=Contract(direction="expense",kind="supplier",number="П-РФ-1",cp_name="ООО Тест",deal_id=deal["id"],vat_mode="included",vat_rate=22)
        db.add_all([alien,own]);db.commit();alien_id,own_id=alien.id,own.id
    assert patch_rf(o_acy["id"],{"contract_id":alien_id}).status_code==422
    assert patch_rf(o_acy["id"],{"vat_rate":18}).status_code==422
    rf=_ok(patch_rf(o_acy["id"],{"group_label":"Партия 1","contract_id":own_id,"site_planned_on":"2027-04-20"}))
    r=next(x for x in rf["rows"] if x["id"]==o_acy["id"])
    assert r["state"]=="late" and r["late_days"]==5 and r["vat_rate"]==22 and r["vat_from_contract"] and r["contract"]["number"]=="П-РФ-1"
    exc=rf_path+"/"+o_acy["id"]+"/exception"
    assert client.post(exc,headers=H(MGR),json={"basis":"Протокол разногласий п. 3"}).status_code==403
    rf=post(exc,{"basis":"Протокол разногласий п. 3: комплект — до 30.04.2027"})
    r=next(x for x in rf["rows"] if x["id"]==o_acy["id"])
    assert r["state"]=="exception" and r["exception"]["basis"].startswith("Протокол") and rf["summary"]["late"]==0
    rf=_ok(patch_rf(o_ajk["id"],{"contract_id":own_id,"vat_rate":20,"site_planned_on":"2027-05-10"}))
    r=next(x for x in rf["rows"] if x["id"]==o_ajk["id"])
    assert r["state"]=="ok" and r["vat_rate"]==20 and not r["vat_from_contract"] and r["issues"]==[]
    rf=_ok(patch_rf(o_ajk["id"],{"clear":["contract_id"]}))
    assert "Нет договора с поставщиком" in next(x for x in rf["rows"] if x["id"]==o_ajk["id"])["issues"]
    assert patch_rf(o_ajk["id"],{"clear":["name"]}).status_code==422
    rf=_ok(client.delete(exc,headers=H(CD)))
    assert next(x for x in rf["rows"] if x["id"]==o_acy["id"])["state"]=="late"
    with SessionLocal() as db:   # договор клиенту: доукомплектование в РФ отдельным разделом не показываем
        ctx_rf=build_sale_context(db,db.get(Deal,deal["id"]),SaleChoice())
        assert ctx_rf["options"]==[] and not any("РФ" in (p_.get("comment") or "") for p_ in ctx_rf["params"])
    tp_rows=get(root+"/positions/"+ids[0]+"/tech-params",CD)["rows"]
    assert any(r["name_ru"]=="Система пожаротушения" and r["value_ru"]=="автоматическая" and r["local_ru"] for r in tp_rows)
    for o in (o_acy,o_ajk):   # общая БД тестов: опции РФ открывают сделку закупкам (а наблюдателю с ролью закупок в других тестах)
        assert client.delete(root+"/positions/"+o["position_id"]+"/local-options/"+o["id"],headers=H(CD)).status_code==204
    source_after = get(source_root,CD)
    assert source_after["offer"]["price_rub"] is None
    assert source_after["status"]=="lost"  # штатное закрытие альтернатив: дубликат не песочница
    assert client.post(root+"/outcome",headers=H(CD),json=body).status_code==409
    with SessionLocal() as db:
        d=db.get(Deal,deal["id"]);saved=d.accepted_kp
        assert saved["offer"]["net"]==537600 and saved["offer"]["base"]==527600
        assert saved["offer"]["extras"]==[["Обучение",10000]]
        assert saved["offer"]["schedule"]["currency"]=="CNY" and len(saved["offer"]["schedule"]["rows"])==4
        assert deal_client_terms(d,db)[1:]==(655872,"CNY")
        ctx=build_sale_context(db,d,SaleChoice())
        assert ctx["totals"]["amount"]==655872 and ctx["totals"]["vat_amount"]==118272
        assert sum(r["qty"] for r in ctx["items"])==14
        from app.services import legal_rules
        source=tmp_path/"test_contract.docx"
        doc=Document();doc.add_paragraph("4.2. Итого с НДС: 643 672 CNY");doc.save(source)
        findings=legal_rules.analyze(legal_rules.parse_clauses(str(source)),ctx["rule_ctx"])
        mismatch=next(f for f in findings if f.rule=="KP-TOTAL")
        assert mismatch.clause=="4.2" and "655872.00 CNY" in mismatch.our_text
        files=render_sale_documents(db,ctx,findings,{},str(source),[],set(),str(tmp_path),"Тест",1)
        comm=next(f["path"] for f in files if f["kind"]=="commercial_spec_client")
        words=" ".join(p.text for p in Document(comm).paragraphs)
        assert "Обучение: 10000.00 CNY" in words and "655872.00 CNY" in words
        from app.models import ExecutionStage
        from sqlalchemy import select
        payments=list(db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id==d.id,ExecutionStage.code.in_(("client_advance","client_final")))))
        assert all(s.currency=="CNY" for s in payments) and sum(float(s.amount) for s in payments)==655872
        tech=next(f["path"] for f in files if f["kind"]=="tech_spec_client")
        for model in price_order:
            assert model in " ".join(c.text for t in Document(tech).tables for r in t.rows for c in r.cells)
        from datetime import date
        d.contract_number="TEST-001";d.contract_signed_at=date.today();db.commit()
    assert put({**payload,"revision":1}).status_code==409
