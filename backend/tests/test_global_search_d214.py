"""D-214: общий поиск (Ctrl+K) — находит по номеру и названию и не показывает того, что пользователю не видно в самом разделе."""
import uuid

from tests.test_api_flow import client, _ok, H  # noqa: F401
from tests.test_hr_core_l1 import GD, D, _employers, _org

MGR, ENG, PAYROLL, CLERK, LOG = "manager@example.com", "engineer@example.com", "payroll@example.com", "office@example.com", "logist@example.com"


def _groups(client, who, q):
    return {g["key"]: g["items"] for g in _ok(client.get("/api/search", params={"q": q}, headers=H(who)))["groups"]}


def test_global_search_respects_access(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Client, LegalEntity, OfficeDoc
    t = uuid.uuid4().hex[:6]
    assert _ok(client.get("/api/search?q=a", headers=H(GD)))["groups"] == []   # меньше двух символов — пусто

    # клиент и сделка менеджера
    with SessionLocal() as db:
        c = Client(name=f"Поисковый рудник {t}", inn=str(uuid.uuid4().int)[:10])
        db.add(c)
        db.commit()
        cid = c.id
    did = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cid, "site": "Карьер"}), 201)["id"]
    g = _groups(client, MGR, f"рудник {t}")
    assert any(x["id"] == cid and x["url"] == f"/clients?client={cid}" for x in g["clients"])
    assert any(x["id"] == did and x["url"] == f"/deals/{did}" for x in g["deals"])
    assert any(x["id"] == did for x in _groups(client, GD, f"рудник {t}")["deals"])
    # инженер и бухгалтер по зарплате сделок и клиентов не видят
    for who in (ENG, PAYROLL):
        g = _groups(client, who, f"рудник {t}")
        assert "deals" not in g and "clients" not in g and "contacts" not in g

    # документ Канцелярии с оплатой труда: делопроизводитель без доступа к оплате труда его не находит
    with SessionLocal() as db:
        ent = db.query(LegalEntity).first()
        d1 = OfficeDoc(entity_id=ent.id, kind="order", category="hr", subject=f"О премии {t}", pay_restricted=True)
        d2 = OfficeDoc(entity_id=ent.id, kind="order", category="general", subject=f"О графике {t}")
        db.add_all([d1, d2])
        db.commit()
        d1id, d2id = d1.id, d2.id
    gd_office = {x["id"] for x in _groups(client, GD, t).get("office", [])}
    assert {d1id, d2id} <= gd_office
    clerk_office = {x["id"] for x in _groups(client, CLERK, t).get("office", [])}
    assert d2id in clerk_office and d1id not in clerk_office
    assert d1id in {x["id"] for x in _groups(client, PAYROLL, t).get("office", [])}

    # сотрудник: виден тем, у кого есть «Персонал», остальным — нет
    ru, _kg = _employers(client)
    dep, pos = _org(client, GD, ru, t)
    e = _ok(client.post("/api/hr/employees", headers=H(GD), json={"last_name": f"Искомов{t}", "first_name": "Пётр",
                                                                   "hire": {"employer_id": ru, "start_date": D(-5), "department_id": dep["id"], "position_id": pos["id"]}}))
    assert any(x["id"] == e["id"] and x["url"] == f"/hr?e={e['id']}" for x in _groups(client, PAYROLL, f"Искомов{t}")["employees"])
    for who in (MGR, CLERK, LOG, ENG):
        assert "employees" not in _groups(client, who, f"Искомов{t}")
    # в выдаче нет сумм и личных данных — только название, пояснение и ссылка
    for items in _groups(client, GD, t).values():
        for x in items:
            assert set(x) == {"id", "title", "sub", "url"}
