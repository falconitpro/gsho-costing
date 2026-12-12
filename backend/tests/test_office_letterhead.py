from io import BytesIO
from zipfile import ZipFile

from docx import Document

from app.adapters.mail import OutgoingMail, OutlookGraphMail
from app.db import SessionLocal
from app.models import Contract, ContractClaim
from app.services import legal_claims, letterhead, settings_service
from tests.test_api_flow import client, H, GD, MGR, _ok  # noqa: F401
from tests.test_office import CLERK, _meta


def test_letter_variants(client, tmp_path):
    url = "/api/office/letterhead"
    entities = {e["code"]: e["id"] for e in _meta(client)["entities"]}
    def create(code, kind):
        body = {"entity_id": entities[code], "kind": kind, "channel": "email", "subject": "Проверка", "counterparty": "ООО Тест",
                "body": "Добрый день!\r\nОписание\n\nСтрока\t2\nКонец", "attachments_count": 2}
        doc = _ok(client.post("/api/office/docs", json=body, headers=H(CLERK)), 201)
        return "/api/office/docs/" + doc["id"] + "/letter.docx"

    def choose(key, actor=GD):
        return client.put(url, json={"variant": key}, headers=H(actor))

    assert choose("backup", MGR).status_code == 403
    assert choose("invalid").status_code == 422
    assert client.get(create("kg", "out"), headers=H(CLERK)).status_code == 422
    assert client.get(create("ru", "in"), headers=H(CLERK)).status_code == 422
    path = create("ru", "out")
    assert client.get(path, headers=H(MGR)).status_code == 404
    assert _ok(client.get(url, headers=H(GD)))["variant"] == "main"
    try:
        for variant in ("main", "backup"):
            assert _ok(choose(variant))["variant"] == variant
            assert client.get(url + ".docx", headers=H(CLERK)).content == letterhead.FILES[variant].read_bytes()
            raw = client.get(path, headers=H(CLERK)).content
            doc = Document(BytesIO(raw))
            text = "\n".join(p.text for p in doc.paragraphs)
            assert "Добрый день!\nОписание\n\nСтрока\t2\nКонец" in text
            assert "Приложения: 2" in text and "[Первый" not in text
            with ZipFile(BytesIO(raw)) as z:
                assert ("Ленинградская" in z.read("word/header2.xml").decode()) == (variant == "main")
            with SessionLocal() as db:
                assert letterhead.KEY not in settings_service.get_all(db)
                contract = Contract(own_entity_id=entities["ru"], number="123")
                db.add(contract)
                db.flush()
                claim = ContractClaim(contract_id=contract.id, direction="outgoing", demand="Тестовое требование",
                                      answer_days=10, currency="RUB", number="42")
                file = str(tmp_path / "claim.docx")
                legal_claims.build_docx(db, claim, file, True)
                assert "Тестовое требование" in " ".join(p.text for p in Document(file).paragraphs)
                with ZipFile(file) as z:
                    assert ("Ленинградская" in z.read("word/header2.xml").decode()) == (variant == "main")
                html = letterhead.branded(db, "<p>Тело</p>")
                assert (html.index("Тело") > html.index("Ленинградская")) == (variant == "main")
                msg = OutgoingMail(["test@example.com"], "Тема", html)
                graph = OutlookGraphMail(None)._message(msg, "sales")
                assert graph["attachments"][0]["isInline"] and graph["attachments"][0]["contentBytes"].startswith("iVBOR")
                assert letterhead.branded(db, "Тело", entities["kg"]) == "Тело"
    finally:
        _ok(choose("main"))
