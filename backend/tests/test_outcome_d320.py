"""D-320 (этап 6а): частичная победа (проигранные позиции внутри сделки), причины по справочнику, конкурент, сводка причин."""
from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401


def _deal(client):  # noqa: F811
    from app.core.workflow import DealStatus
    from app.db import SessionLocal
    from app.models import Deal, Position
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)
    base = f"/api/deals/{deal['id']}/client-requests"
    types = _ok(client.get(base, headers=H(MGR)))["machine_types"][:2]
    r = _ok(client.post(f"{base}/manual", headers=H(CD)), 201)
    for t, q in ((types[0], 3), (types[1], 1)):
        _ok(client.post(f"{base}/{r['id']}/items", headers=H(CD), json={"client_text": t, "machine_type": t, "qty": q, "requirements": []}), 201)
    _ok(client.post(f"{base}/{r['id']}/submit", headers=H(CD)))
    with SessionLocal() as db:
        d = db.get(Deal, deal["id"])
        d.status = DealStatus.KP_SENT
        from app.models import Factory
        fac = db.query(Factory).filter(Factory.approval_status == "approved").first()
        for p in db.query(Position).filter(Position.deal_id == d.id).all():
            p.factory_id, p.unit_price, p.model = fac.id, 1_000_000, p.model or "M1"
        db.commit()
    return deal["id"], types


def test_partial_win(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Competitor, Deal, DealLostLine, FeedEntry, Position
    did, types = _deal(client)
    url = f"/api/deals/{did}/outcome"
    sc = _ok(client.get(f"{url}-scope", headers=H(MGR)))
    assert sc["gaps"] == [] and "competitor" in sc["reasons"]["lost"]
    # клиент берёт 1 из 3 машин первого вида и не берёт второй — в КП остаётся 1 машина
    with SessionLocal() as db:
        ps = {p.machine_type: p for p in db.query(Position).filter(Position.deal_id == did).all()}
        ps[types[0]].qty = 1
        drop = ps[types[1]].id
        db.commit()
    assert client.delete(f"/api/deals/{did}/positions/{drop}", headers=H(MGR)).status_code == 204
    sc = _ok(client.get(f"{url}-scope", headers=H(MGR)))
    gaps = {g["name"]: g for g in sc["gaps"]}
    assert gaps[types[0]]["qty"] == 2 and gaps[types[1]]["qty"] == 1
    r = client.post(url, headers=H(MGR), json={"outcome": "won", "codes": ["price"]})
    assert r.status_code == 422 and r.json()["detail"]["gaps"]                    # без отметки частичной победы — нельзя
    bad = {"outcome": "won", "codes": ["price"], "partial": True, "lost_lines": [{"name": types[1], "qty": 1, "reason_code": "zzz"}]}
    assert client.post(url, headers=H(MGR), json=bad).status_code == 422
    priced = {**bad, "lost_lines": [{"name": types[1], "qty": 1, "reason_code": "competitor", "competitor": "Sandvik", "competitor_price": 100}]}
    assert client.post(url, headers=H(MGR), json=priced).status_code == 403   # цену конкурента вводят КД/ЗГД
    ok = {"outcome": "won", "codes": ["price", "term"], "partial": True, "lost_lines": [
        {"name": types[0], "qty": 2, "reason_code": "price", "request_item_id": gaps[types[0]]["request_item_id"]},
        {"name": types[1], "qty": 1, "reason_code": "competitor", "competitor": "Sandvik"}]}
    assert _ok(client.post(url, headers=H(MGR), json=ok))["status"] == "contract"
    with SessionLocal() as db:
        d = db.get(Deal, did)
        assert d.outcome == "won" and d.outcome_partial and d.outcome_codes == ["price", "term"] and d.outcome_at
        assert d.outcome_reason == "лучшая цена; лучшие сроки поставки"
        assert db.query(DealLostLine).filter(DealLostLine.deal_id == did).count() == 2
        assert db.query(Competitor).filter(Competitor.name_key == "sandvik").count() == 1
        assert db.query(FeedEntry).filter(FeedEntry.deal_id == did, FeedEntry.subject == "Частичная победа").count() == 1
    sc = _ok(client.get(f"{url}-scope", headers=H(MGR)))
    assert len(sc["lost_lines"]) == 2 and not sc["can_price"]
    rep = _ok(client.get("/api/reports/outcomes", headers=H(CD)))
    assert rep["totals"]["partial"] >= 1 and any(x["code"] == "competitor" and x["lines"] >= 1 for x in rep["reasons"])
    assert any(c["name"] == "Sandvik" for c in rep["competitors"])
    assert client.get("/api/reports/outcomes", headers=H(MGR)).status_code == 403


def test_lost_with_competitor(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Deal, DealLostLine
    did, _ = _deal(client)
    url = f"/api/deals/{did}/outcome"
    assert client.post(url, headers=H(MGR), json={"outcome": "lost", "codes": ["bad_code"]}).status_code == 422
    body = {"outcome": "lost", "codes": ["price"], "competitor": "Epiroc", "competitor_price": 1_250_000, "competitor_currency": "cny"}
    assert client.post(url, headers=H(MGR), json=body).status_code == 403
    assert _ok(client.post(url, headers=H(CD), json=body))["status"] == "lost"
    d = _ok(client.get(f"/api/deals/{did}", headers=H(MGR)))
    assert d["competitor"] == "Epiroc" and "competitor_price" not in d                # цена конкурента скрыта
    sc = _ok(client.get(f"{url}-scope", headers=H(CD)))
    assert sc["competitor_price"] == 1_250_000 and sc["competitor_currency"] == "CNY"
    _ok(client.post(f"/api/deals/{did}/reopen", headers=H(CD), json={"reason": "клиент вернулся"}))
    with SessionLocal() as db:
        d = db.get(Deal, did)
        assert d.outcome is None and not d.outcome_codes and not d.competitor and d.competitor_price is None
        assert db.query(DealLostLine).filter(DealLostLine.deal_id == did).count() == 0
