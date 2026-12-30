"""Сквозные проверки второй очереди без вызова внешних моделей."""

from datetime import timedelta
from io import BytesIO
from uuid import uuid4

from docx import Document
from sqlalchemy import select

from app.core import clock
from app.db import SessionLocal
from app.models import FinanceTransaction, NotificationLog
from app.services import ai_gateway, court_reports
from tests.test_court_cases import BASE, FD, GD, LAW, client, create  # noqa: F401
from tests.test_finance_liquidity import _entity_with_accounts

ROOT = "/api/legal/court-work"
IN = "В нашу пользу"
DAY = clock.today().isoformat()


def path(c, **kw):
    return create(c, privacy="Обычный", **kw).replace(BASE, ROOT)


def add(c, p, kind, headers=LAW, status=200, **data):
    res = c.post(
        p + "/save",
        headers=headers,
        json={"id": str(uuid4()), "kind": kind, "data": data, "confirmed": True},
    )
    assert res.status_code == status, res.text
    return res.json().get("id")


def step(c, p, rid, version, action, headers=LAW, status=200):
    res = c.post(
        p + "/" + rid + "/step",
        headers=headers,
        json={
            "version": version,
            "action": action,
            "reason": "Сверено",
            "confirm": True,
        },
    )
    assert res.status_code == status, res.text


def file(c, p):
    return c.post(
        p.replace(ROOT, BASE) + "/files", files={"file": ("act.txt", b"materials")}
    ).json()["id"]


def test_matrix_and_ai(client, monkeypatch):  # noqa: F811
    c = client
    p = path(c)
    doc = file(c, p)
    proof = {
        "title": "Факт передачи",
        "party": "Мы",
        "strength": "Подтверждено",
        "due": DAY,
    }
    add(c, p, "proof", status=422, **proof)
    add(c, path(c), "proof", status=404, files=[doc], **proof)
    rid = add(c, p, "proof", files=[doc], **proof)
    assert c.get(p).json()["rows"][0]["current_due"] == DAY
    assert c.get(p, headers=FD).json()["rows"] == []
    step(c, p, rid, 1, "cancel", status=422)

    class Stub:
        def complete_json(self, system, prompt, **kw):
            assert "Факт передачи" in prompt and "materials" not in prompt
            return {
                "answer": "проверка",
                "quotes": [
                    {"source": "З1 v1", "quote": "Факт передачи"},
                    {"source": "З1 v1", "quote": "несуществующее"},
                ],
            }

    monkeypatch.setattr(ai_gateway, "llm_for", lambda *args: Stub())
    data = {"mode": "Судья", "selected": [rid]}
    assert c.post(p + "/analysis", json=data).status_code == 422
    res = c.post(p + "/analysis", json={**data, "consent": True})
    assert len(res.json()["quotes"]) == 1
    assert (
        c.post(
            path(c, category="Трудовой спор") + "/analysis",
            json={**data, "consent": True},
        ).status_code
        == 422
    )
    assert (
        c.get(create(c, privacy="Особый").replace(BASE, ROOT), headers=FD).status_code
        == 404
    )


def test_paper(client):  # noqa: F811
    c = client
    eid = c.get(BASE).json()["entities"][0]["id"]
    p = path(c, entity=eid)
    rid = add(
        c,
        p,
        "paper",
        title="Отзыв",
        addressee="Суд",
        parties="Истец и ответчик",
        facts="Поставка состоялась",
        request="Отказать",
        signer="Директор",
        authority="Устав",
        checked=True,
        files=[file(c, p)],
    )
    word = p + "/" + rid + "/word"
    assert c.get(word, headers=FD).status_code == 404
    assert (
        "ПРОЕКТ"
        in Document(BytesIO(c.get(word).content)).sections[0].header.paragraphs[0].text
    )
    step(c, p, rid, 1, "submit")
    step(c, p, rid, 2, "approve", status=422)
    step(c, p, rid, 2, "approve", GD)
    step(c, p, rid, 2, "reject", GD, 409)
    assert "act.txt" in " ".join(
        t.text for t in Document(BytesIO(c.get(word).content)).paragraphs
    )
    step(c, p, rid, 3, "office", GD)
    row = c.get(p, headers=GD).json()["rows"][0]
    assert not row["office"]["sent"] and not row["office"]["delivered"]
    step(c, p, rid, 4, "office", GD, 422)


def test_money(client):  # noqa: F811
    c = client
    p = path(c)
    add(
        c,
        p,
        "money",
        direction=IN,
        title="Пени",
        principal="10000",
        rate="0,1",
        period="За день",
        start="2026-01-01",
        end="2026-01-10",
        cap="99",
        basis="Договор",
    )
    assert c.get(p).json()["totals"][IN]["claim"] == "99.00"
    original = c.get(p.replace(ROOT, BASE)).json()["card"]
    assert (
        c.post(
            BASE + "?cid=" + p.split("/")[-1], json={**original, "currency": "CNY"}
        ).status_code
        == 409
    )
    s = {
        "title": "Базовый",
        "direction": IN,
        "amount": "1000",
        "cost": "20",
        "win": "80",
        "collect": "50",
        "day": DAY,
        "offer": "450",
        "offer_day": DAY,
    }
    rid = add(c, p, "scenario", **s)
    assert c.get(p, headers=FD).json()["rows"][0]["estimate"]["difference"] == "70.00"
    step(c, p, rid, 1, "confirm", status=422)
    step(c, p, rid, 1, "confirm", FD)
    assert any(
        x["cid"] == p.split("/")[-1]
        for x in c.get(ROOT + "/report/calendar", headers=FD).json()
    )
    fid = file(c, p)
    add(c, p, "award", title="Акт", direction=IN, amount="1000", files=[fid])
    paid = add(
        c,
        p,
        "payment",
        title="Оплата",
        direction=IN,
        amount="300",
        day=DAY,
        files=[fid],
    )
    assert c.get(p).json()["totals"][IN]["balance"] == "1000.00"
    step(c, p, paid, 1, "confirm", FD)
    assert c.get(p).json()["totals"][IN]["balance"] == "700.00"
    writ = add(
        c, p, "writ", title="Лист", direction=IN, state="Получен", location="Сейф"
    )
    add(
        c,
        p,
        "installment",
        title="Часть",
        parent=writ,
        paid=paid,
        amount="300",
        due=DAY,
    )
    step(c, p, paid, 2, "cancel", FD, 422)


def test_bank(client):  # noqa: F811
    c = client
    eid, accounts = _entity_with_accounts(c, uuid4().hex[:10])
    p = path(c, entity=eid)
    with SessionLocal() as db:
        tx = FinanceTransaction(
            account_id=accounts["RUB"]["id"],
            direction="in",
            amount=150,
            currency="RUB",
            booked_at=clock.now(),
            counterparty_name="Тест",
            status="posted",
            idempotency_key=str(uuid4()),
        )
        db.add(tx)
        db.commit()
        tid = tx.id
    data = {"direction": IN, "title": "Банк", "transaction": tid}
    add(c, p, "payment", status=422, **data)
    assert any(x["id"] == tid for x in c.get(p, headers=FD).json()["transactions"])
    add(c, p, "payment", headers=FD, **data)
    add(c, path(c, entity=eid), "payment", headers=FD, status=422, **data)
    assert c.get(p).json()["totals"][IN]["paid"] == "150.00"
    with SessionLocal() as db:
        db.get(FinanceTransaction, tid).status = "reversed"
        db.commit()
    assert c.get(p).json()["totals"][IN]["paid"] == "0.00"


def test_distribution_and_report(client):  # noqa: F811
    c = client
    p = path(c)
    parent = add(c, p, "procedure", title="Должник", state="Наблюдение")
    add(c, p, "meeting", title="Собрание", parent=parent, day=DAY, agenda="Голосование")
    assert c.get(p).json()["rows"][0]["current_due"] == DAY
    for queue, our in [("1", False), ("2", True), ("2", False)]:
        add(
            c,
            p,
            "creditor",
            title="Кредитор",
            parent=parent,
            queue=queue,
            amount="100",
            state="Включено",
            our=our,
        )
    add(
        c,
        p,
        "estate",
        parent=parent,
        title="Счёт",
        amount="210",
        deduction="10",
        state="Средства к распределению",
    )
    assert c.get(p).json()["distribution"][0]["our"] == "50.00"
    add(
        c,
        p,
        "lesson",
        title="Вывод",
        cause="Поставка",
        outcome="Срок",
        prevent="Проверить",
    )
    assert c.get(ROOT + "/report/portfolio", headers=GD).json()["lessons"]
    assert c.get(ROOT + "/report/portfolio", headers=FD).status_code == 403
    with SessionLocal() as db:
        monday = (clock.now() + timedelta(days=7 - clock.now().weekday())).replace(
            hour=10
        )
        court_reports.weekly_notice(db, monday)
        db.flush()
        court_reports.weekly_notice(db, monday)
        db.flush()
        ids = db.scalars(
            select(NotificationLog.user_id).where(
                NotificationLog.event == "court_week", NotificationLog.at == monday
            )
        ).all()
        assert ids and len(ids) == len(set(ids))
