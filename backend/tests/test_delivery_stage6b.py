"""Логистика, этап 6б: даты вех из писем и вставленных сообщений — проверки без ИИ, применение логистом, видимость писем."""
from datetime import date, datetime, timedelta, timezone

import pytest

from tests.test_api_flow import client, _ok, H, LOG, MGR  # noqa: F401
from tests.test_delivery_stage5a import _trip
from app.services import delivery_mail as dm

BASE = date(2026, 12, 15)      # вторник
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def _one(ev, text=None, trips=None, base=BASE):
    trips = trips or [{"key": "b:t1", "idents": [], "milestones": {}}]
    items, dropped = dm.build({"events": [{"milestone": "border", "kind": "fact", "date": "", "trip_ref": "", **ev}]}, text or ev["quote"], base, trips)
    return (items[0] if items else None), dropped


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr(dm, "today", lambda: date(2026, 12, 20))


@pytest.mark.parametrize("quote,want", [
    ("Прошли границу 14.12", "2026-12-14"), ("прошли границу 14.12.2026.", "2026-12-14"), ("границу прошли 14 декабря", "2026-12-14"),
    ("crossed the border on Dec 14", "2026-12-14"), ("crossed the border on 14th of December, 2026", "2026-12-14"),
    ("12月14日已过境", "2026-12-14"), ("2026年12月14日已过境", "2026-12-14"), ("border passed 2026-12-14", "2026-12-14"), ("прошла 12/14", "2026-12-14")])
def test_explicit_dates_three_languages(quote, want):
    x, _ = _one({"quote": quote, "date": want})
    assert (x["date"], x["kind"], x["basis"], x["pick"]) == (want, "fact", "explicit", True)


@pytest.mark.parametrize("quote,kind,want", [
    ("вчера прошли границу", "fact", "2026-12-14"), ("завтра пройдём границу", "forecast", "2026-12-16"), ("послезавтра граница", "forecast", "2026-12-17"),
    ("граница в пятницу", "forecast", "2026-12-18"), ("прошли границу в пятницу", "fact", "2026-12-11"), ("border on Friday", "forecast", "2026-12-18"),
    ("明天过境", "forecast", "2026-12-16"), ("周五过境口岸", "forecast", "2026-12-18"), ("昨天已过境", "fact", "2026-12-14"),
    ("граница через 3 дня", "forecast", "2026-12-18"), ("the day after tomorrow border", "forecast", "2026-12-17")])
def test_relative_dates_counted_from_message_and_not_picked(quote, kind, want):
    # модель ошиблась в дате — считает код
    x, _ = _one({"quote": quote, "kind": kind, "date": "2026-12-30"}, base=BASE)
    assert (x["date"], x["basis"], x["pick"]) == (want, "relative", False)


def test_rules():
    # нет цитаты — нет предложения; чужая веха и «рейс закрыт» — тоже
    assert _one({"quote": "Прошли границу 14.12", "date": "2026-12-14"}, text="Машина стоит в очереди") == (None, 1)
    assert _one({"milestone": "closed", "quote": "рейс закрыт 14.12", "date": "2026-12-14"}) == (None, 1)
    # факт позже даты письма — прогноз
    x, _ = _one({"quote": "граница 22.12", "date": "2026-12-22"})
    assert x["kind"] == "forecast" and x["pick"]
    # дата не названа — дата письма, не отмечена
    x, _ = _one({"quote": "машина прошла границу"})
    assert (x["date"], x["basis"], x["pick"]) == ("2026-12-15", "letter", False)
    # модель назвала не ту дату — берётся дата из цитаты; две даты в цитате и третья от модели — не отмечено
    assert _one({"quote": "Прошли границу 14.12", "date": "2026-12-13"})[0]["date"] == "2026-12-14"
    x, _ = _one({"quote": "граница 13.12 или 14.12", "date": "2026-12-10"})
    assert x["basis"] == "none" and not x["pick"]
    # 05/12 читается двояко
    x, _ = _one({"quote": "border 05/12", "date": "2026-12-05"})
    assert x["ambiguous"] and not x["pick"]
    # декабрьское письмо про январь; интервал — не дата
    assert _one({"quote": "граница 10 января", "kind": "forecast", "date": "2027-01-10"})[0]["date"] == "2027-01-10"
    assert dm.explicit("в пути 10-12 дней, 14:30, версия 1.2.3", BASE) == {}
    # прошедший прогноз не отмечен
    x, _ = _one({"quote": "граница 16.12", "kind": "forecast", "date": "2026-12-16"})
    assert x["stale"] and not x["pick"]


def test_against_crm_and_duplicates():
    t = [{"key": "b:t1", "idents": [], "milestones": {"border": {"fact": "2026-12-14", "forecast": None}}}]
    assert _one({"quote": "Прошли границу 14.12", "date": "2026-12-14"}, trips=t) == (None, 0)
    x, _ = _one({"quote": "Прошли границу 13.12", "date": "2026-12-13"}, trips=t)
    assert x["current"] == "2026-12-14" and not x["pick"]
    ev = [{"milestone": "border", "kind": "fact", "date": f"2026-12-{d}", "quote": f"граница {d}.12"} for d in (13, 14)]
    items, _ = dm.build({"events": ev}, "граница 13.12, граница 14.12", BASE, [{"key": "b:t1", "idents": [], "milestones": {}}])
    assert len(items) == 2 and not any(x["pick"] for x in items)


def test_trip_by_number():
    t = [{"key": "b:t1", "idents": ["А123ВС77", "CMR-00451"], "milestones": {}}, {"key": "b:t2", "idents": ["К777ОР 199"], "milestones": {}}]
    x, _ = _one({"quote": "A123BC 77 прошла границу 14.12", "date": "2026-12-14"}, trips=t)      # латиницей и с пробелом
    assert x["trip"] == "b:t1" and x["pick"]
    x, _ = _one({"quote": "прошла границу 14.12", "date": "2026-12-14"}, text="Машина к777ор199. Прошла границу 14.12", trips=t)
    assert x["trip"] == "b:t2" and not x["trip_sure"] and not x["pick"]
    x, _ = _one({"quote": "прошла границу 14.12", "date": "2026-12-14", "trip_ref": "К777ОР199"}, trips=t)      # номера в письме нет — модели не верим
    assert x["trip"] == "" and not x["pick"]
    assert not dm.has_ident("12345", "код 9123456")


def test_history_is_cut():
    assert dm.fresh("Прошли границу 14.12\n\nFrom: a@b.ru\nЗавтра граница") == "Прошли границу 14.12"
    assert dm.fresh("Погрузка 10.12\n> Завтра граница\nДень пн, Иван пишет:\nстарое") == "Погрузка 10.12"
    assert "граница 14.12" in dm.fresh("см. ниже\nFrom: a@b.ru\nграница 14.12")


def _patch(monkeypatch, events):
    from app.services import ai_gateway as gw

    class F:
        model = "fake"
        calls: list = []

        def complete_json(self, system, user, **kw):
            self.calls.append(user)
            return {"events": events}
    f = F()
    f.calls = []
    monkeypatch.setattr(gw, "llm_for", lambda db, uid, task: f if task == "delivery_mail" else (_ for _ in ()).throw(AssertionError(task)))
    monkeypatch.setattr(dm, "today", date.today)
    return f


def test_paste_parse_apply_skip(client, monkeypatch):
    did, bid, m, z = _trip(client)
    url = f"/api/deals/{did}/delivery/mail"
    d1, d2 = date.today() - timedelta(days=4), date.today() - timedelta(days=2)
    fut = date.today() + timedelta(days=5)
    text = f"Загрузились {d1:%d.%m.%Y}. Границу прошли {d2:%d.%m.%Y}. СВХ ждём {fut:%d.%m.%Y}. Выпуск {d2:%d.%m.%Y}."
    assert client.post(url, headers=H(MGR), data={"text": text}).status_code == 403
    assert client.post(url, headers=H(LOG), data={"text": " "}).status_code == 422
    assert client.post(url, headers=H(LOG), data={"text": text, "on": fut.isoformat()}).status_code == 422
    assert client.post(url, headers=H(LOG), data={"source": "wechat"}, files=[("files", ("a.exe", b"MZ", "application/x"))]).status_code == 422
    r = _ok(client.post(url, headers=H(LOG), data={"text": text, "source": "wechat", "sender": "Ли Вэй"}), 201)
    e = r["items"][0]
    assert r["open"] == 1 and r["id"] == e["id"] and e["label"].startswith("WeChat, Ли Вэй, ")
    ev = [{"milestone": k, "kind": kind, "date": d.isoformat(), "quote": q} for k, kind, d, q in (
        ("picked", "fact", d1, f"Загрузились {d1:%d.%m.%Y}"), ("svh", "forecast", fut, f"СВХ ждём {fut:%d.%m.%Y}"),
        ("release", "fact", d2, f"Выпуск {d2:%d.%m.%Y}"))]
    fake = _patch(monkeypatch, ev)
    assert client.post(f"{url}/{e['id']}/parse", headers=H(MGR)).status_code in (403, 404)
    p = _ok(client.post(f"{url}/{e['id']}/parse", headers=H(LOG)))
    assert "Ли Вэй" not in fake.calls[0] and "Загрузились" in fake.calls[0]
    assert [(x["key"], x["kind"], x["pick"]) for x in p["items"]] == [("picked", "fact", True), ("svh", "forecast", True), ("release", "fact", True)]
    trips = _ok(client.get(f"/api/deals/{did}/delivery", headers=H(LOG)))["trips"]
    assert not next(x for x in trips[0]["milestones"] if x["key"] == "picked")["fact"]         # разбор ничего не записал
    body = {"items": [{"trip": x["trip"], "key": x["key"], "kind": x["kind"], "on": x["date"], "quote": x["quote"]} for x in p["items"]]}
    assert client.post(f"{url}/{e['id']}/apply", headers=H(LOG), json={"items": [{**body["items"][0], "trip": "x:t1"}]}).status_code == 422
    from app.db import SessionLocal
    from app.core.workflow import DealStatus
    from app.models import Deal
    from app.services.execution_service import rebuild_stages
    with SessionLocal() as db:
        d = db.get(Deal, did)
        d.status = DealStatus.EXECUTION                     # порядок этапов действует после подписания
        rebuild_stages(db, d)
        db.commit()
    # «Выпуск» раньше «Границы» не проходит: остальное записано, сообщение остаётся в работе
    a = _ok(client.post(f"{url}/{e['id']}/apply", headers=H(LOG), json=body))
    assert a["applied"] == 2 and len(a["errors"]) == 1 and a["errors"][0].startswith("Выпуск") and a["mail"]["open"] == 1
    ms = {x["key"]: x for x in a["trips"][0]["milestones"]}
    assert ms["picked"]["fact"] == d1.isoformat() and ms["svh"]["forecast"] == fut.isoformat() and not ms["release"]["fact"]
    assert ms["picked"]["source"] == e["id"] and "Ли Вэй" in ms["picked"]["note"] and "«Загрузились" in ms["picked"]["note"]
    # с границей — проходит
    body["items"] = [{"trip": p["items"][0]["trip"], "key": "border", "kind": "fact", "on": d2.isoformat(), "quote": f"Границу прошли {d2:%d.%m.%Y}"}, body["items"][2]]
    a = _ok(client.post(f"{url}/{e['id']}/apply", headers=H(LOG), json=body))
    assert not a["errors"] and a["mail"]["open"] == 0 and a["mail"]["items"][0]["state"] == "done"
    # ручная правка снимает источник; вернуть и «не относится»
    v = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/svh", headers=H(LOG), json={"forecast": (fut + timedelta(days=1)).isoformat(), "set_forecast": True}))
    assert next(x for x in v["milestones"] if x["key"] == "svh")["source"] == ""
    assert _ok(client.post(f"{url}/{e['id']}/state", headers=H(LOG), json={"skip": False}))["open"] == 1
    assert _ok(client.post(f"{url}/{e['id']}/state", headers=H(LOG), json={"skip": True}))["items"][0]["state"] == "skip"
    assert _ok(client.get(f"{url}/{e['id']}", headers=H(LOG)))["body"] == text


def test_screenshot_is_read(client, monkeypatch):
    did, bid, m, z = _trip(client)
    url = f"/api/deals/{did}/delivery/mail"
    r = _ok(client.post(url, headers=H(LOG), data={"source": "wechat"}, files=[("files", ("снимок.png", PNG, "image/png"))]), 201)
    y = date.today() - timedelta(days=1)
    from app.services import deal_spec as ds
    monkeypatch.setattr(ds, "read_text", lambda db, uid, path, prompt=None: (f"司机: {y.month}月{y.day}日已过境", 1))
    _patch(monkeypatch, [{"milestone": "border", "kind": "fact", "date": y.isoformat(), "quote": f"{y.month}月{y.day}日已过境"}])
    p = _ok(client.post(f"{url}/{r['id']}/parse", headers=H(LOG)))
    assert p["items"][0]["pick"] and "已过境" in p["recognized"] and r["items"][0]["files"][0]["name"] == "снимок.png"


def test_letters_listed_by_section_and_topic(client):
    did, bid, m, z = _trip(client)
    from app.db import SessionLocal
    from app.models import FeedEntry
    with SessionLocal() as db:
        for sec, subj, days in (("logistics", "Машина прошла границу", 1), ("logistics", "С наступающим", 1), ("pricing", "Truck crossed the border", 1),
                                ("logistics", "Старая погрузка", 90)):
            db.add(FeedEntry(deal_id=did, kind="mail_in", direction="in", section=sec, subject=subj, body="", counterparty="a@b.ru",
                             at=datetime.now(timezone.utc) - timedelta(days=days)))
        db.commit()
        hidden = db.query(FeedEntry).filter_by(deal_id=did, section="pricing").one().id
    r = _ok(client.get(f"/api/deals/{did}/delivery/mail", headers=H(LOG)))
    assert [x["subject"] for x in r["items"]] == ["Машина прошла границу"]
    assert client.get(f"/api/deals/{did}/delivery/mail/{hidden}", headers=H(LOG)).status_code == 404
