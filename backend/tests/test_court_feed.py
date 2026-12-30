"""СД-10/11: проверки на синтетических источниках. В CI нет сетевых запросов."""

from datetime import timedelta
from uuid import uuid4

import pytest
from lxml import html

from app.core import clock
from app.db import SessionLocal
from app.models import CourtFeed, MailMailbox, MailMessage
from app.services import ai_gateway
from app.services import court_sources as src
from app.services import court_watch as watch
from tests.test_court_cases import BASE, FD, GD, client  # noqa: F401

ROOT = "/api/legal/court-feed"
LINK = "https://sudact.ru/arbitral/doc/testSyn123/"
CARD = "https://kad.arbitr.ru/Card/" + str(uuid4())
TEXT = "Товар передан с нарушением срока. Взыскать сумму долга. " * 5


def dossier(c, privacy="Обычный"):
    number = "А40-" + str(uuid4().int % 1000000000) + "/2026"
    r = c.post(
        BASE,
        json={
            "subject": "Спор по поставке",
            "opponent": "Тест",
            "owner": c.get(BASE).json()["me"],
            "number": number,
            "privacy": privacy,
        },
    )
    assert r.status_code == 200, r.text
    return ROOT + "/" + r.json()["id"], number


def listing(c, p, kind):
    return [r for r in c.get(p).json()["rows"] if r["kind"] == kind]


@pytest.mark.parametrize(
    "bad",
    [
        "http://kad.arbitr.ru/Card/" + str(uuid4()),
        "https://sudact.ru.invalid/arbitral/doc/12345/",
        "https://sudact.ru/account/",
        "https://court.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=none",
        "https://sudact.ru@localhost/arbitral/doc/12345/",
    ],
)
def test_allowlist(bad):
    with pytest.raises(ValueError):
        src.canonical(bad)


def test_parse(monkeypatch):
    assert src.published_day("Решение от 12 марта 2025 г.") == "2025-03-12"
    assert src.published_day("от 31 февраля 2025 г.") == ""
    monkeypatch.setattr(
        src,
        "page",
        lambda u: html.fromstring(
            '<div><h1>Решение по делу № А40-123/2026</h1><hr class="hr-h1">'
            + TEXT
            + '<div class="h-col1-spacer"></div>лишнее</div>'
        ),
    )
    act = src.decision(LINK + "?q=1")
    assert (
        act["url"] == LINK
        and act["number"] == "А40-123/2026"
        and "лишнее" not in act["text"]
    )
    with pytest.raises(ValueError):
        src.events(LINK, "А40-1234/2026")
    monkeypatch.setattr(
        src,
        "page",
        lambda u: html.fromstring(
            '<ul><li><a href="/arbitral/doc/testSyn123/">Акт</a></li></ul>'
        ),
    )
    assert src.index("po-dogovoru-postavki", 1)["items"][0]["url"] == LINK
    with pytest.raises(ValueError):
        src.events(CARD, "А40-123/2026")


def test_monitor_and_calendar(client, monkeypatch):  # noqa: F811
    c = client
    p, _n = dossier(c)
    responses = ["Заседание 15.05.2026"]
    monkeypatch.setattr(src, "events", lambda url, num: responses)
    start = {"action": "start", "url": CARD, "consent": True}
    assert c.post(p + "/watch", json=start, headers=FD).status_code == 403
    assert c.post(p + "/watch", json={**start, "consent": False}).status_code == 422
    r = c.post(p + "/watch", json=start)
    assert r.status_code == 200, r.text
    wid = r.json()["id"]
    watch.scan(wid)
    assert len(listing(c, p, "signal")) == 1
    responses.append("Новое определение")
    watch.scan(wid)
    assert len(listing(c, p, "signal")) == 2
    assert not c.get(p.replace(ROOT, BASE)).json()["entries"]
    rid = listing(c, p, "signal")[0]["id"]
    url = p + "/signals/" + rid
    data = {
        "action": "Заседание",
        "note": "Сверено с определением",
        "day": clock.today().isoformat(),
    }
    assert c.post(url, json=data).status_code == 422
    assert c.post(url, json={**data, "confirmed": True}).status_code == 200
    assert c.post(url, json={**data, "confirmed": True}).status_code == 409
    assert c.get(p.replace(ROOT, BASE)).json()["entries"][0]["due"]

    def unavailable(*args):
        raise ValueError("Недоступно")

    monkeypatch.setattr(src, "events", unavailable)
    watch.scan(wid)
    w = listing(c, p, "watch")[0]
    assert w["error"] and w["success"]
    assert any(r["id"] == wid for r in c.get(ROOT + "/inbox/all").json())
    original = c.get(p.replace(ROOT, BASE)).json()["card"]
    assert (
        c.post(
            BASE + "?cid=" + p.split("/")[-1],
            json={**original, "privacy": "Ограниченный"},
        ).status_code
        == 200
    )
    assert listing(c, p, "watch")[0]["state"] == "Остановлено"
    assert c.post(p + "/watch", json=start).status_code == 403


def test_mail_minimization(client):  # noqa: F811
    c = client
    p, n = dossier(c)
    w = c.post(p + "/watch", json={"action": "start", "consent": True}).json()["id"]
    box = str(uuid4()) + "@example.test"
    with SessionLocal() as db:
        db.add(MailMailbox(address=box, last_ok_at=clock.now()))
        for sender, num in [
            ("guard@arbitr.ru", n),
            ("test@badarbitr.ru", n),
            ("guard@arbitr.ru", n + "0"),
        ]:
            db.add(
                MailMessage(
                    mailbox=box,
                    from_addr=sender,
                    internet_message_id=str(uuid4()),
                    direction="in",
                    at=clock.now() + timedelta(seconds=1),
                    subject="Дело " + num,
                    preview="Секретное содержимое",
                    status="unmatched",
                )
            )
        db.commit()
    try:
        watch.scan(w)
        watch.scan(w)
        signals = listing(c, p, "signal")
        assert (
            len(signals) == 1
            and "Секретное" not in str(signals)
            and box not in str(signals)
        )
    finally:
        with SessionLocal() as db:
            db.query(MailMessage).filter_by(mailbox=box).delete()
            db.query(MailMailbox).filter_by(address=box).delete()
            db.get(CourtFeed, w).state = "Остановлено"
            db.commit()


def test_analogues_and_quotes(client, monkeypatch):  # noqa: F811
    c = client
    p, n = dossier(c)
    other, _ = dossier(c)
    secret, _ = dossier(c, "Особый")
    data = {"url": LINK, "title": "Нарушение поставки", "text": TEXT, "confirmed": True}
    rid = c.post(p + "/acts", json=data).json()["id"]
    assert c.post(p + "/acts", json=data).status_code == 422
    assert c.get(p + "/acts/" + rid, headers=FD).status_code == 403
    assert c.get(other + "/acts/" + rid).status_code == 404
    assert c.get(secret, headers=GD).status_code == 404
    assert (
        c.post(secret + "/preview", json={"url": LINK, "consent": True}).status_code
        == 403
    )
    assert (
        c.post(secret + "/acts", json={**data, "title": "Особый тест"}).status_code
        == 200
    )
    results = c.post(other + "/search", json={"q": "поставка"}).json()["items"]
    assert any(x["id"] == rid for x in results) and all(
        x["title"] != "Особый тест" for x in results
    )

    class Model:
        def complete_json(self, system, prompt, **kw):
            assert n not in prompt
            return {
                "answer": "Вывод [А1]",
                "quotes": [
                    {"source": "А1", "quote": "Товар передан"},
                    {"source": "А1", "quote": "Вымышленный фрагмент"},
                ],
            }

    monkeypatch.setattr(ai_gateway, "llm_for", lambda *args: Model())
    request = {"ids": [rid], "mode": "Сопоставить", "question": "Применимо?"}
    assert c.post(p + "/compare", json=request).status_code == 422
    assert (
        c.post(other + "/compare", json={**request, "consent": True}).status_code == 404
    )
    answer = c.post(p + "/compare", json={**request, "consent": True}).json()
    assert answer["quotes"] == [{"source": "А1", "quote": "Товар передан"}]
    assert answer["acts"][0]["url"] == LINK
    body = {"rating": "Против нас", "note": "Проверено", "revision": 1}
    assert c.post(p + "/acts/" + rid, json=body).status_code == 200
    assert c.post(p + "/acts/" + rid, json=body).status_code == 409
