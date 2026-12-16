"""D-330: оборудование конкурентов в каталоге и вкладка «Конкуренты» в юридическом блоке; победитель при проигрыше необязателен."""
from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401
from tests.test_outcome_d320 import _deal
from tests.test_tender_winner_d329 import _offer

INN_B = "7702041219"   # своя компания теста (контрольная цифра верная)

LAWYER = "lawyer@example.com"


def test_equipment_and_competitor_card(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Competitor, MachineType, OtherMachineModel
    did, _ = _deal(client)
    oid = _offer(client, did, competitor="Гамма Машинери", competitor_inn=INN_B, brand="Epiroc", model="ST14", amount=48_800_000)
    _ok(client.post(f"/api/deals/{did}/outcome", headers=H(CD), json={"outcome": "lost", "codes": ["price"], "winner": {"mode": "offer", "offer_id": oid}}))
    # каталог: модель с ценой у КД, без цены у менеджера
    eq = _ok(client.get("/api/catalog/competitor-equipment?q=ST14", headers=H(CD)))
    row = next(r for r in eq["items"] if r["brand"] == "Epiroc" and r["model"] == "ST14")
    assert row["offers"] >= 1 and row["wins"] >= 1 and "Гамма Машинери" in row["competitors"] and row["price_avg"] == 40_000_000
    item = _ok(client.get(f"/api/catalog/competitor-equipment/item?key={row['key']}", headers=H(CD)))
    assert item["offers"][0]["unit_rub_net"] == 40_000_000 and item["wins"]
    m = _ok(client.get("/api/catalog/competitor-equipment?q=ST14", headers=H(MGR)))
    assert all("price_avg" not in r for r in m["items"])
    # вид машины по классификатору
    with SessionLocal() as db:
        t = db.query(MachineType).first()
        tid, tname = t.id, t.name
    _ok(client.patch(f"/api/catalog/competitor-equipment/{row['model_id']}", headers=H(CD), json={"machine_type_id": tid}))
    with SessionLocal() as db:
        assert db.get(OtherMachineModel, row["model_id"]).machine_type == tname
    assert client.patch(f"/api/catalog/competitor-equipment/{row['model_id']}", headers=H(MGR), json={"machine_type_id": tid}).status_code == 403
    # юридический блок: список и карточка; юрист видит без цен
    with SessionLocal() as db:
        cid = db.query(Competitor).filter(Competitor.inn == INN_B).one().id
    lst = _ok(client.get("/api/legal/competitors?q=" + INN_B, headers=H(CD)))
    it = next(x for x in lst["items"] if x["id"] == cid)
    assert it["wins"] >= 1 and it["deals"] >= 1 and "Epiroc ST14" in it["equipment"]
    card = _ok(client.get(f"/api/legal/competitors/{cid}", headers=H(LAWYER)))
    assert card["competitor"]["inn"] == INN_B and card["wins"] and card["tenders"][0]["result"] == "конкурент выиграл"
    assert "amount" not in card["offers"][0] and "amount" not in card["wins"][0] and not card["can_price"] and card["can_edit"]
    assert "amount" in _ok(client.get(f"/api/legal/competitors/{cid}", headers=H(CD)))["offers"][0]
    # юрист правит комментарий; менеджер — нет
    _ok(client.patch(f"/api/legal/competitors/{cid}", headers=H(LAWYER), json={"comment": "дилер Epiroc"}))
    assert client.patch(f"/api/legal/competitors/{cid}", headers=H(MGR), json={"comment": "x"}).status_code == 403
    # новый конкурент вручную, повтор — 409
    _ok(client.post("/api/legal/competitors", headers=H(LAWYER), json={"name": "Дельта Майнинг"}), 201)
    assert client.post("/api/legal/competitors", headers=H(LAWYER), json={"name": "дельта  майнинг"}).status_code == 409


def test_lost_without_winner(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Deal
    did, _ = _deal(client)
    _ok(client.post(f"/api/deals/{did}/outcome", headers=H(MGR), json={"outcome": "lost", "codes": ["price"]}))
    with SessionLocal() as db:
        assert db.get(Deal, did).winner == {}
