"""D-329: итог торгов — победитель из цен конкурентов или вручную, марка и модель, ИНН конкурента, неизменяемая копия в итоге."""
from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401
from tests.test_outcome_d320 import _deal

GD = "evgeniy@dobrov.pro"
INN_A = "7707083893"   # контрольные цифры верные
INN_B = "7736050003"


def _offer(client, did, **kw):  # noqa: F811
    body = {"competitor": "Северная Техника", "on": "2026-12-01", "amount": 61_000_000, "currency": "RUB", "vat_included": True,
            "brand": "Sandvik", "model": "LH410", "source": "протокол торгов", **kw}
    return _ok(client.post(f"/api/deals/{did}/competitors", headers=H(CD), json=body), 201)["id"]


def test_lost_winner_from_offer_is_frozen(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Competitor, CompetitorOffer, Deal, FeedEntry, OtherMachineModel
    did, _ = _deal(client)
    oid = _offer(client, did, competitor_inn=INN_A)
    with SessionLocal() as db:
        o = db.get(CompetitorOffer, oid)
        assert o.brand == "Sandvik" and o.model == "LH410" and o.equipment == "Sandvik LH410" and o.other_model_id
        assert db.get(OtherMachineModel, o.other_model_id).manufacturer == "Sandvik"
        assert db.get(Competitor, o.competitor_id).inn == INN_A
    # менеджер видит, кто и что предлагал, но не цену
    sc = _ok(client.get(f"/api/deals/{did}/outcome-scope", headers=H(MGR)))
    row = next(x for x in sc["offers"] if x["id"] == oid)
    assert row["competitor"] == "Северная Техника" and row["brand"] == "Sandvik" and "amount" not in row and not sc["can_price"]
    assert any(m["brand"] == "Sandvik" and m["model"] == "LH410" for m in sc["models"])
    assert "amount" in next(x for x in _ok(client.get(f"/api/deals/{did}/outcome-scope", headers=H(CD)))["offers"] if x["id"] == oid)
    # менеджер не может ввести итоговую цену, но может выбрать победителя из списка — цена копируется сервером
    bad = {"outcome": "lost", "codes": ["price"], "winner": {"mode": "offer", "offer_id": oid, "final_amount": 59_000_000}}
    assert client.post(f"/api/deals/{did}/outcome", headers=H(MGR), json=bad).status_code == 403
    _ok(client.post(f"/api/deals/{did}/outcome", headers=H(MGR), json={"outcome": "lost", "codes": ["price"], "winner": {"mode": "offer", "offer_id": oid}}))
    with SessionLocal() as db:
        d = db.get(Deal, did)
        w = d.winner
        assert w["mode"] == "offer" and w["offer_id"] == oid and w["inn"] == INN_A and w["brand"] == "Sandvik" and w["amount"] == 61_000_000
        assert w["vat_included"] and round(w["net"]) == 50_000_000
        assert d.competitor == "Северная Техника" and d.competitor_price == 61_000_000 and d.competitor_currency == "RUB"
        feed = db.query(FeedEntry).filter(FeedEntry.deal_id == did, FeedEntry.subject == "Итог торгов").one()
        assert "Sandvik LH410" in feed.body and "61" not in feed.body                     # в ленте — без цены
    # правка цены конкурента итог не меняет
    _ok(client.patch(f"/api/deals/{did}/competitors/{oid}", headers=H(CD), json={"competitor": "Северная Техника", "on": "2026-12-01", "amount": 1_000,
                                                                                   "currency": "RUB", "vat_included": True, "brand": "Sandvik", "model": "LH410"}))
    with SessionLocal() as db:
        assert db.get(Deal, did).winner["amount"] == 61_000_000
    sc = _ok(client.get(f"/api/deals/{did}/outcome-scope", headers=H(MGR)))
    assert sc["winner"]["competitor"] == "Северная Техника" and "amount" not in sc["winner"]
    # история конкурента: где он выиграл
    cid = next(c for c in _ok(client.get("/api/competitors?q=" + INN_A, headers=H(CD))))["id"]
    h = _ok(client.get(f"/api/competitors/{cid}/offers", headers=H(GD)))
    with SessionLocal() as db:
        number = db.get(Deal, did).number
    mine = [x for x in h["wins"] if x["deal_number"] == number]
    assert h["competitor"]["inn"] == INN_A and [x["what"] for x in mine] == ["сделка целиком"] and mine[0]["brand"] == "Sandvik"
    rep = _ok(client.get("/api/reports/outcomes", headers=H(CD)))
    assert "Sandvik LH410" in next(x for x in rep["competitors"] if x["name"] == "Северная Техника")["equipment"]
    # возврат в работу снимает победителя
    _ok(client.post(f"/api/deals/{did}/reopen", headers=H(CD), json={"reason": "ошибка"}))
    with SessionLocal() as db:
        assert db.get(Deal, did).winner == {}


def test_lost_winner_manual_and_final_price(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Competitor, CompetitorOffer, Deal
    did, _ = _deal(client)
    url = f"/api/deals/{did}/outcome"
    w = {"mode": "manual", "competitor": "ООО Горная Сила", "inn": "7707083890", "brand": "Epiroc", "model": "ST14", "amount": 70_000_000, "currency": "RUB"}
    assert client.post(url, headers=H(CD), json={"outcome": "lost", "codes": ["price"], "winner": w}).status_code == 422       # ИНН с ошибкой
    assert client.post(url, headers=H(MGR), json={"outcome": "lost", "codes": ["price"], "winner": {**w, "inn": INN_B}}).status_code == 403   # цена — КД/ЗГД
    assert client.post(url, headers=H(CD), json={"outcome": "lost", "codes": ["price"], "winner": {"mode": "manual"}}).status_code == 422
    _ok(client.post(url, headers=H(CD), json={"outcome": "lost", "codes": ["price"], "winner": {**w, "inn": INN_B, "vat_included": True, "final_amount": 67_100_000}}))
    with SessionLocal() as db:
        d = db.get(Deal, did)
        assert d.winner["mode"] == "manual" and d.winner["inn"] == INN_B and d.winner["final_amount"] == 67_100_000
        assert round(d.winner["final_net"]) == 55_000_000 and d.competitor_price == 67_100_000
        o = db.get(CompetitorOffer, d.winner["offer_id"])
        assert o.source == "итог торгов" and o.amount == 70_000_000 and o.brand == "Epiroc"           # попало в цены конкурентов сделки
        c = db.query(Competitor).filter(Competitor.inn == INN_B).one()
        assert c.name == "ООО Горная Сила"
    # тот же ИНН — тот же конкурент, даже под другим названием; то же название с другим ИНН — конфликт
    did2, _ = _deal(client)
    _ok(client.post(f"/api/deals/{did2}/outcome", headers=H(MGR), json={"outcome": "lost", "codes": ["price"],
                                                                     "winner": {"mode": "manual", "competitor": "Горная сила", "inn": INN_B}}))
    with SessionLocal() as db:
        assert db.get(Deal, did2).winner["competitor"] == "ООО Горная Сила"
    did3, _ = _deal(client)
    r = client.post(f"/api/deals/{did3}/outcome", headers=H(MGR), json={"outcome": "lost", "codes": ["price"],
                                                                     "winner": {"mode": "manual", "competitor": "ООО Горная Сила", "inn": "7702070139"}})
    assert r.status_code == 409


def test_unknown_winner_and_partial_lines(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Deal, DealLostLine, Position
    did, _ = _deal(client)
    _ok(client.post(f"/api/deals/{did}/outcome", headers=H(MGR), json={"outcome": "lost", "codes": ["no_answer"], "winner": {"mode": "unknown"}}))
    with SessionLocal() as db:
        d = db.get(Deal, did)
        assert d.winner == {"mode": "unknown"} and d.competitor == ""
    # частичная победа: по невыигранной позиции — победитель из цен конкурентов
    did, types = _deal(client)
    oid = _offer(client, did, competitor="Бета Майнинг", brand="XCMG", model="XDE240", amount=30_000_000)
    with SessionLocal() as db:
        ps = {p.machine_type: p for p in db.query(Position).filter(Position.deal_id == did).all()}
        drop = ps[types[1]].id
    assert client.delete(f"/api/deals/{did}/positions/{drop}", headers=H(MGR)).status_code == 204
    gaps = _ok(client.get(f"/api/deals/{did}/outcome-scope", headers=H(MGR)))["gaps"]
    lines = [{"name": g["name"], "qty": g["qty"], "reason_code": "competitor", "request_item_id": g["request_item_id"],
              "winner": {"mode": "offer", "offer_id": oid}} for g in gaps]
    _ok(client.post(f"/api/deals/{did}/outcome", headers=H(MGR), json={"outcome": "won", "codes": ["price"], "partial": True, "lost_lines": lines}))
    with SessionLocal() as db:
        ln = db.query(DealLostLine).filter(DealLostLine.deal_id == did).one()
        assert ln.winner["brand"] == "XCMG" and ln.competitor == "Бета Майнинг" and ln.competitor_price == 30_000_000
    sc = _ok(client.get(f"/api/deals/{did}/outcome-scope", headers=H(MGR)))
    assert sc["lost_lines"][0]["winner"]["model"] == "XDE240" and "amount" not in sc["lost_lines"][0]["winner"]
    assert sc["lost_lines"][0]["competitor_price"] is None


def test_competitor_inn_and_registry(client):  # noqa: F811
    c = _ok(client.get("/api/competitors", headers=H(CD)))
    did, _ = _deal(client)
    _offer(client, did, competitor="Гамма Ресурс")
    cid = next(x for x in _ok(client.get("/api/competitors?q=гамма", headers=H(CD))))["id"]
    url = f"/api/competitors/{cid}"
    assert client.patch(url, headers=H(MGR), json={"inn": INN_A}).status_code == 403
    assert client.patch(url, headers=H(CD), json={"inn": "123"}).status_code == 422
    assert client.patch(url, headers=H(CD), json={"inn": "7728168971", "registry": {"inn": "7702070139"}}).status_code == 422   # реквизиты другого ИНН
    r = _ok(client.patch(url, headers=H(CD), json={"inn": "7728168971", "registry": {"inn": "7728168971", "full_name": "ООО «Гамма Ресурс»", "kpp": "772801001",
                                                                                         "ogrn": "1027700000000", "status": "ACTIVE", "director": "ген. директор Иванов И. И."}}))
    assert r["inn"] == "7728168971" and r["kpp"] == "772801001" and r["registry"]["status"] == "ACTIVE" and r["registry_checked_at"]
    assert client.get("/api/competitors/lookup?inn=123", headers=H(CD)).status_code == 422
    assert isinstance(c, list)
