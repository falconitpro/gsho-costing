"""Фирменный бланк писем Канцелярии по умолчанию (Концепция 3): чистый бланк и автозаполнение из карточки."""
import io
from docx import Document

from tests.test_api_flow import client, _ok, H, MGR, GD  # noqa: F401
from tests.test_office import CLERK, _meta


def _all_text(raw: bytes) -> str:
    doc = Document(io.BytesIO(raw))
    chunks = [p.text for p in doc.paragraphs if p.text]
    for t in doc.tables:
        for r in t.rows:
            for c in r.cells:
                chunks.extend(p.text for p in c.paragraphs if p.text)
    for sec in doc.sections:
        for hdr in (sec.first_page_header, sec.header):
            for p in hdr.paragraphs:
                if p.text:
                    chunks.append(p.text)
            for t in hdr.tables:
                for r in t.rows:
                    for c in r.cells:
                        chunks.extend(p.text for p in c.paragraphs if p.text)
    return "\n".join(chunks).replace("\xa0", " ")


def test_download_default_letterhead(client):
    r = client.get("/api/office/letterhead.docx", headers=H(CLERK))
    assert r.status_code == 200
    txt = _all_text(r.content)
    assert "Берг-Хаус" in txt
    assert "ул. Ленинградская, влд. 39, стр. 6, г. Химки, Московская обл., 141402" in txt
    assert "mail@berg-haus.com" in txt
    assert "ИНН" not in txt


def test_download_populated_outgoing_letter(client):
    m = _meta(client)
    ru = next(e for e in m["entities"] if e["code"] == "ru")
    sm = _ok(client.post("/api/office/signers", headers=H(GD), json={
        "entity_id": ru["id"], "full_name": "Добров Евгений Александрович",
        "position": "Заместитель генерального директора", "methods": ["manual"],
    }), 201)
    signer = next(
        x for x in sm["signers"]
        if x["full_name"] == "Добров Евгений Александрович" and x["entity_id"] == ru["id"]
    )

    doc = _ok(client.post("/api/office/docs", headers=H(CLERK), json={
        "entity_id": ru["id"], "kind": "out",
        "subject": "Об изменении условий оплаты по договору ДП-002/2026",
        "counterparty": "АО «Сусуманзолото»",
        "contact": "Директору по закупкам, Головкину П.Д.",
        "body": "Уважаемый Павел Дмитриевич!\n\nООО «Берг-Хаус» предлагает изменить порядок оплаты.\n\nПросим согласовать проект дополнительного соглашения.",
    }), 201)
    # Подписать, чтобы появились номер и подписант
    _ok(client.post(f"/api/office/docs/{doc['id']}/sign", headers=H(CLERK), json={
        "signer_id": signer["id"], "method": "manual",
    }))

    r = client.get(f"/api/office/docs/{doc['id']}/letter.docx", headers=H(CLERK))
    assert r.status_code == 200
    txt = _all_text(r.content)
    assert "Берг-Хаус" in txt
    assert "Об изменении условий оплаты по договору ДП-002/2026" in txt
    assert "АО «Сусуманзолото»" in txt
    assert "Уважаемый Павел Дмитриевич!" in txt
    assert "ООО «Берг-Хаус» предлагает изменить порядок оплаты." in txt
    assert "Заместитель генерального директора" in txt
    assert "Е.А. Добров" in txt

    # Посторонний менеджер без доступа к журналу не может скачать чужое письмо
    assert client.get(f"/api/office/docs/{doc['id']}/letter.docx", headers=H(MGR)).status_code == 403
