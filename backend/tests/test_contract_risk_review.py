"""Contract reviews — synthetic documents only; no external model or real contract data."""
from __future__ import annotations

import io
import json
import os

import pytest
from app.services import contract_risk as risk

QUOTE = "Покупатель оплачивает товар только после завершения всех испытаний."
SECRET = "Внутренняя переговорная стратегия"
SAMPLE = {"role": "finance", "severity": "high", "clause": "Оплата", "quote": QUOTE,
          "title": "Отсрочка оплаты", "impact": SECRET, "action": "Проверить срок", "proposal": "Оплата в течение 10 дней."}


class Model:
    name = "test-provider"
    model = "test-model"

    def complete_json(self, system, prompt, max_tokens):
        payload = json.loads(prompt)
        assert set(payload["roles"]) == set(risk.ROLES)
        text = payload.get("text", "")
        return {"roles": list(risk.ROLES), "findings": [SAMPLE] if QUOTE in text else [], "summary": "Проверить критерии приёмки."}


def test_quote_validation_and_protocol():
    from docx import Document
    rows, _, ok = risk.validate({"roles": list(risk.ROLES), "findings": [SAMPLE, {**SAMPLE, "quote": "Несуществующее условие"}]}, QUOTE, 1)
    assert not ok and rows[0]["verified"] and not rows[1]["verified"]
    result = risk.analyze(QUOTE, Model(), {"direction": "income"}, [], {})
    assert result["status"] == "complete"
    f = result["findings"][0]
    doc = Document(io.BytesIO(risk.protocol(result, {f["key"]: "Оплата в течение пяти дней."})))
    text = "\n".join(cell.text for t in doc.tables for row in t.rows for cell in row.cells)
    assert QUOTE in text and "пяти дней" in text
    assert SECRET not in text and f["title"] not in text and f["action"] not in text
    report = Document(io.BytesIO(risk.internal_report({"name": "draft.docx", "version": 1}, result, "complete")))
    assert SECRET in "\n".join(p.text for p in report.paragraphs)
    with pytest.raises(ValueError):
        risk.protocol(result, {"unknown": "Текст"})


def test_long_text_and_partial_answer():
    text = ("Ненумерованное условие. " * 400) + QUOTE + ("Дополнение. " * 1000)
    result = risk.analyze(text, Model(), {"direction": "expense"}, [], {})
    assert result["coverage"]["chunks"] > 1
    assert result["coverage"]["chunks"] == result["coverage"]["checked_chunks"]
    assert result["findings"][0]["verified"] and result["status"] == "partial"
    class Broken(Model):
        def complete_json(self, *args, **kwargs):
            return {"roles": ["legal"], "findings": []}
    assert risk.analyze(QUOTE, Broken(), {}, [], {})["status"] == "failed"
    diff = risk.comparison(result, {"findings": [], "status": "complete"})
    assert diff["not_repeated"] and not diff["comparable"]


def test_docx_table_and_truncation(tmp_path):
    from docx import Document
    p = tmp_path / "c.docx"
    d = Document()
    d.add_paragraph("Условия без номера")
    d.add_table(rows=1, cols=1).cell(0, 0).text = QUOTE
    d.add_paragraph("текст " * 10000)
    d.save(p)
    text, warnings, coverage = risk.extract(p, lambda _: pytest.fail("No OCR"))
    assert QUOTE in text and "Условия без номера" in text
    assert len(text) == risk.MAX_CHARS and coverage["source_chars"] > len(text) and warnings


def test_mixed_pdf_and_ocr_limit(tmp_path, monkeypatch):
    import pymupdf
    p = tmp_path / "c.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((20, 50), "This is a full page of text conditions with more than fifty characters.")
    d.new_page()
    d.new_page()
    d.save(p)
    d.close()
    monkeypatch.setattr(risk, "MAX_OCR", 1)
    text, warnings, coverage = risk.extract(p, lambda _: "Распознанная страница договора с условием об оплате")
    assert "full page" in text and "Распознанная" in text
    assert coverage["pages"] == 3 and coverage["read_pages"] == 2 and coverage["ocr_pages"] == 1
    assert warnings


@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="API requires disposable database")
def test_api_review_acl_version_and_export(monkeypatch):
    from fastapi.testclient import TestClient
    from docx import Document
    from app.main import app
    from scripts.seed import run as seed
    from app.services import ai_gateway as gw
    seed()
    monkeypatch.setattr(gw, "llm_for", lambda *_: Model())
    monkeypatch.setattr(risk, "provider", lambda *_: Model())
    owner = {"X-Dev-User": "logist@example.com"}
    lawyer = {"X-Dev-User": "lawyer@example.com"}
    observer = {"X-Dev-User": "observer@example.com"}
    with TestClient(app) as c:
        entity = c.get("/api/legal/contracts", headers=lawyer).json()["entities"][0]
        def make():
            response = c.post("/api/legal/contracts", headers=owner, json={"kind": "logistics", "own_entity_id": entity["id"], "cp_name": "Синтетический контрагент"})
            assert response.status_code in (200, 201), response.text
            return response.json()["id"]
        cid, other = make(), make()
        base = f"/api/legal/contracts/{cid}"
        url = base + "/risk-reviews"
        assert c.get(base, headers=owner).json()["can_risk_review"]
        assert c.get(url, headers=observer).status_code in (403, 404)
        def upload():
            d = Document()
            d.add_paragraph(QUOTE)
            out = io.BytesIO()
            d.save(out)
            res = c.post(base + "/files", headers=owner, data={"kind": "draft"}, files={"file": ("draft.docx", out.getvalue())})
            assert res.status_code == 201, res.text
            return res.json()["files"][-1]
        f1 = upload()
        files = c.get(url, headers=owner).json()
        assert files["available"] and files["files"][0]["id"] == f1["id"]
        body = {"file_id": f1["id"], "provider": files["provider"], "model": files["model"]}
        assert c.post(url, headers=owner, json=body).status_code == 422
        body["consent"] = True
        assert c.post(url, headers=owner, json={**body, "model": "changed"}).status_code == 409
        assert c.post(f"/api/legal/contracts/{other}/risk-reviews", headers=owner, json=body).status_code == 422
        res = c.post(url, headers=owner, json=body)
        assert res.status_code == 202, res.text
        rid = res.json()["id"]
        one = c.get(f"{url}/{rid}", headers=lawyer).json()
        assert one["status"] == "complete", one
        assert len(one["source"]["sha256"]) == 64 and one["source"]["version"] == 1
        assert c.get(f"/api/legal/contracts/{other}/risk-reviews/{rid}", headers=owner).status_code == 404
        assert c.get(f"{url}/{rid}", headers=observer).status_code in (403, 404)
        key = one["result"]["findings"][0]["key"]
        assert c.post(f"{url}/{rid}/protocol", headers=owner, json={"edits": {key: "Новая редакция"}}).status_code == 422
        export = c.post(f"{url}/{rid}/protocol", headers=owner, json={"confirmed": True, "edits": {key: "Новая редакция"}})
        assert export.status_code == 200 and export.content.startswith(b"PK")
        report = c.get(f"{url}/{rid}/report", headers=owner)
        assert report.status_code == 200 and report.content.startswith(b"PK")
        assert c.get(f"{url}/{rid}/report", headers=observer).status_code in (403, 404)
        f2 = upload()
        res = c.post(url, headers=owner, json={**body, "file_id": f2["id"]})
        two = c.get(f"{url}/{res.json()['id']}", headers=owner).json()
        assert two["source"]["version"] == 2 and two["source"]["id"] != one["source"]["id"]
        comp = c.get(f"{url}/{two['id']}/compare", headers=owner, params={"previous": rid}).json()
        assert comp["comparable"] and len(comp["repeated"]) == 1
        assert c.get(base, headers=owner).json()["status"] == "draft"
