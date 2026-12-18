"""D-338: факсимиле подписанта (только сам подписант или ЗГД, без печати) и удаление черновиков исходящих."""
import os
import shutil
import zipfile
from io import BytesIO

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select

from app.db import SessionLocal
from app.models import OfficeDoc, User
from tests.test_api_flow import client, H, GD, MGR, _ok  # noqa: F401
from tests.test_office import CLERK, _meta


@pytest.fixture(autouse=True)
def _pdf(monkeypatch):
    """Без LibreOffice (CI) — подмена конвертера: проверяется логика закрепления, не вёрстка."""
    if shutil.which("soffice") or shutil.which("libreoffice"):
        return
    from app.services import office_letter

    def fake(docx_path, out_dir, timeout=60):
        dst = os.path.join(out_dir, "letter.pdf")
        with open(dst, "wb") as f:
            f.write(b"%PDF-1.4 fake " + open(docx_path, "rb").read()[:64])
        return dst
    monkeypatch.setattr(office_letter, "docx_to_pdf", fake)


def _img(fmt="PNG", size=(600, 200), bg=(255, 255, 255)) -> bytes:
    im = Image.new("RGB", size, bg)
    ImageDraw.Draw(im).line([(40, 150), (200, 40), (380, 160), (560, 60)], fill=(20, 40, 160), width=8)
    b = BytesIO()
    im.save(b, fmt)
    return b.getvalue()


def _uid(email):
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.email == email))


@pytest.fixture(scope="module")
def env(client):
    m = _meta(client)
    ru = next(e["id"] for e in m["entities"] if e["code"] == "ru")
    other = next((e["id"] for e in m["entities"] if e["code"] != "ru"), None)
    meta = _ok(client.post("/api/office/signers", headers=H(GD), json={
        "entity_id": ru, "full_name": "Факсов Пётр Ильич", "position": "Генеральный директор", "basis": "Устав",
        "methods": ["manual"], "user_id": _uid(MGR)}), 201)
    sid = next(s["id"] for s in meta["signers"] if s["full_name"] == "Факсов Пётр Ильич")
    return {"ru": ru, "other": other, "sid": sid}


def _in(client, ru, letter_type="request"):
    return _ok(client.post("/api/office/docs", headers=H(CLERK), json={
        "entity_id": ru, "kind": "in", "letter_type": letter_type, "channel": "email", "subject": f"Входящее {letter_type}",
        "counterparty": "АО «Тест»", "executor_id": _uid(MGR)}), 201)


def _out(client, ru, parent=None, who=MGR, **extra):
    body = {"entity_id": ru, "kind": "out", "subject": "О сроках поставки", "body": "Уважаемый Иван Иванович!\nТекст.\nС уважением,",
            "counterparty": "АО «Тест»", **extra}
    if parent:
        body.update(reply_to_id=parent["id"], allow_extra_reply=True)
    return _ok(client.post("/api/office/docs", headers=H(who), json=body), 201)


def _sign(client, did, sid, who=CLERK, **kw):
    return client.post(f"/api/office/docs/{did}/sign", headers=H(who), json={"signer_id": sid, "method": "facsimile", **kw})


def test_upload_rules(client, env):
    sid = env["sid"]
    up = lambda who, raw, name="f.png", ct="image/png": client.post(  # noqa: E731
        f"/api/office/signers/{sid}/facsimile", headers=H(who), files={"file": (name, raw, ct)})
    assert up(CLERK, _img()).status_code == 403
    assert up(GD, b"not an image", "f.txt", "text/plain").status_code == 422
    big = os.urandom(1024 * 1024 + 10)
    assert up(GD, big).status_code == 422
    m = _ok(up(GD, _img("JPEG"), "f.jpg", "image/jpeg"))
    s = next(x for x in m["signers"] if x["id"] == sid)
    assert s["has_facsimile"] and "facsimile" in s["methods"] and s["can_facsimile"]
    # предпросмотр — ЗГД и сам подписант; PNG с прозрачным фоном
    r = client.get(f"/api/office/signers/{sid}/facsimile.png", headers=H(GD))
    assert r.status_code == 200
    im = Image.open(BytesIO(r.content))
    assert im.mode == "RGBA" and im.getpixel((0, 0))[3] == 0
    assert client.get(f"/api/office/signers/{sid}/facsimile.png", headers=H(MGR)).status_code == 200
    assert client.get(f"/api/office/signers/{sid}/facsimile.png", headers=H(CLERK)).status_code == 403
    # у делопроизводителя кнопки нет
    assert not next(x for x in _meta(client, CLERK)["signers"] if x["id"] == sid)["can_facsimile"]
    _ok(up(GD, _img()))   # замена PNG


def test_sign_rights_and_frozen_pdf(client, env):
    ru, sid = env["ru"], env["sid"]
    parent = _in(client, ru)
    d = _out(client, ru, parent)
    assert _sign(client, d["id"], sid).status_code == 403          # делопроизводитель — нет
    r = _sign(client, d["id"], sid, who=GD)
    assert r.status_code == 200, r.text[:300]
    x = r.json()
    assert x["status"] == "signed" and x["sign_method"] == "facsimile" and x["number"]
    f = [f for f in x["files"] if f.get("facsimile")]
    assert len(f) == 1 and f[0]["kind"] == "scan" and f[0]["name"].endswith("_факсимиле.pdf")
    # PDF письма — закреплённый файл; DOCX содержит изображение
    pdf = client.get(f"/api/office/docs/{d['id']}/letter.pdf", headers=H(CLERK))
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    docx = client.get(f"/api/office/docs/{d['id']}/letter.docx", headers=H(CLERK)).content
    tpl = os.path.join(os.path.dirname(__file__), "..", "app", "templates", "letter_template.docx")
    media = lambda z: [n for n in z.namelist() if n.startswith("word/media/") and not n.endswith("/")]  # noqa: E731
    assert len(media(zipfile.ZipFile(BytesIO(docx)))) == len(media(zipfile.ZipFile(tpl))) + 1   # + факсимиле
    # «Отправлено» без отдельного скана
    sent = _ok(client.post(f"/api/office/docs/{d['id']}/action", headers=H(CLERK), json={"action": "sent", "channel": "email"}))
    assert sent["status"] == "sent"
    # замена и удаление факсимиле в справочнике не меняют подписанный экземпляр
    before = client.get(f"/api/office/docs/{d['id']}/letter.pdf", headers=H(CLERK)).content
    _ok(client.post(f"/api/office/signers/{sid}/facsimile", headers=H(GD), files={"file": ("n.png", _img(size=(500, 300)), "image/png")}))
    assert client.get(f"/api/office/docs/{d['id']}/letter.pdf", headers=H(CLERK)).content == before


def test_signer_user_signs_registered_letter(client, env):
    ru, sid = env["ru"], env["sid"]
    d = _out(client, ru, _in(client, ru), signer_id=sid)   # ответ готовит сам подписант, регистрирует делопроизводитель
    _ok(client.post(f"/api/office/docs/{d['id']}/register", headers=H(CLERK), json={}))
    x = _ok(_sign(client, d["id"], sid, who=MGR))   # сам подписант (MGR связан с подписантом)
    assert x["sign_method"] == "facsimile" and x["status"] == "signed"


def test_project_letter_has_no_image(client, env):
    d = _out(client, env["ru"], who=CLERK, signer_id=env["sid"])
    docx = client.get(f"/api/office/docs/{d['id']}/letter.docx", headers=H(CLERK)).content
    with SessionLocal() as db:
        assert db.get(OfficeDoc, d["id"]).sign_method in (None, "")
    names = zipfile.ZipFile(BytesIO(docx)).namelist()
    base = zipfile.ZipFile(BytesIO(open(os.path.join(os.path.dirname(__file__), "..", "app", "templates", "letter_template.docx"), "rb").read())).namelist()
    media = lambda ns: sorted(n for n in ns if n.startswith("word/media/") and not n.endswith("/"))  # noqa: E731
    assert len(media(names)) == len(media(base))


def test_caution_for_claim_and_errors(client, env):
    ru, sid = env["ru"], env["sid"]
    claim = _in(client, ru, "claim")
    d = _out(client, ru, claim)
    r = _sign(client, d["id"], sid, who=GD)
    assert r.status_code == 409 and "претензию" in r.text
    assert _ok(_sign(client, d["id"], sid, who=GD, confirm=True))["sign_method"] == "facsimile"
    # не исходящее — нельзя
    memo = _ok(client.post("/api/office/docs", headers=H(GD), json={"entity_id": ru, "kind": "memo", "subject": "Записка", "body": "Т"}), 201)
    assert _sign(client, memo["id"], sid, who=GD).status_code == 422
    # без изображения — 422
    _ok(client.delete(f"/api/office/signers/{sid}/facsimile", headers=H(GD)))
    m = _ok(client.patch(f"/api/office/signers/{sid}", headers=H(GD), json={
        "entity_id": ru, "full_name": "Факсов Пётр Ильич", "position": "Генеральный директор", "basis": "Устав",
        "methods": ["manual", "facsimile"], "user_id": _uid(MGR)}))
    assert not next(x for x in m["signers"] if x["id"] == sid)["has_facsimile"]
    d2 = _out(client, ru, who=CLERK)
    assert _sign(client, d2["id"], sid, who=GD).status_code == 422


def test_delete_draft(client, env):
    ru = env["ru"]
    parent = _in(client, ru)
    d = _out(client, ru, parent)
    assert client.delete(f"/api/office/docs/{d['id']}", headers=H("logist@example.com")).status_code in (403, 404)
    r = _ok(client.delete(f"/api/office/docs/{d['id']}", headers=H(MGR)))
    assert r["deleted"] == d["id"]
    assert client.get(f"/api/office/docs/{d['id']}", headers=H(CLERK)).status_code == 404
    hist = _ok(client.get(f"/api/office/docs/{parent['id']}", headers=H(CLERK)))
    assert any(h.get("action") == "reply_draft_deleted" for h in hist.get("history", []))
    # зарегистрированное — нельзя; входящее — нельзя
    d2 = _out(client, ru, who=CLERK, signer_id=env["sid"])
    _ok(client.post(f"/api/office/docs/{d2['id']}/register", headers=H(CLERK), json={}))
    assert client.delete(f"/api/office/docs/{d2['id']}", headers=H(CLERK)).status_code == 409
    assert client.delete(f"/api/office/docs/{parent['id']}", headers=H(CLERK)).status_code == 422


def test_pdf_failure_rolls_back(client, env, monkeypatch):
    from app.services import office_letter

    def broken(*a, **k):
        raise RuntimeError("LibreOffice недоступен")
    monkeypatch.setattr(office_letter, "docx_to_pdf", broken)
    _ok(client.post(f"/api/office/signers/{env['sid']}/facsimile", headers=H(GD), files={"file": ("f.png", _img(), "image/png")}))
    d = _out(client, env["ru"], _in(client, env["ru"]))
    assert _sign(client, d["id"], env["sid"], who=GD).status_code == 503
    x = _ok(client.get(f"/api/office/docs/{d['id']}", headers=H(CLERK)))
    assert x["status"] == "draft" and not x["number"] and not x["files"]
