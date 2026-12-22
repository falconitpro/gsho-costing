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
    assert result["findings"][0]["verified"] and result["status"] == "complete"
    assert result["coverage"]["synthesis_complete"]
    class Broken(Model):
        def complete_json(self, *args, **kwargs):
            return {"roles": ["legal"], "findings": []}
    assert risk.analyze(QUOTE, Broken(), {}, [], {})["status"] == "failed"
    diff = risk.comparison(result, {"findings": [], "status": "complete"})
    assert diff["not_repeated"] and diff["comparable"]


def test_docx_table_and_truncation(tmp_path):
    from docx import Document
    p = tmp_path / "c.docx"
    d = Document()
    d.add_paragraph("Условия без номера")
    d.add_table(rows=1, cols=1).cell(0, 0).text = QUOTE
    d.add_paragraph("текст " * 10000)
    d.save(p)
    text, warnings, coverage = risk.extract(p, lambda _: pytest.fail("No OCR"), {"max_chars": 48000})
    assert QUOTE in text and "Условия без номера" in text
    assert len(text) == 48000 and coverage["source_chars"] > len(text) and warnings
    assert not coverage["extraction_complete"]
    text, warnings, coverage = risk.extract(p, lambda _: pytest.fail("No OCR"))
    assert len(text) > 48000 and coverage["extraction_complete"] and not warnings


def test_mixed_pdf_and_ocr_limit(tmp_path, monkeypatch):
    import pymupdf
    p = tmp_path / "c.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((20, 50), "This is a full page of text conditions with more than fifty characters.")
    d.new_page()
    d.new_page()
    d.save(p)
    d.close()
    text, warnings, coverage = risk.extract(p, lambda _: "Распознанная страница договора с условием об оплате", {"max_ocr_pages": 1})
    assert "full page" in text and "Распознанная" in text
    assert coverage["pages"] == 3 and coverage["read_pages"] == 2 and coverage["ocr_pages"] == 1
    assert warnings



def test_pdf_without_old_page_and_ocr_limits(tmp_path):
    import pymupdf
    p = tmp_path / "long.pdf"
    d = pymupdf.open()
    for _ in range(201):
        d.new_page().insert_text((20, 50), "This is a full page of text conditions with more than fifty characters.")
    for _ in range(10):
        d.new_page()
    d.save(p)
    d.close()
    progress = []
    text, warnings, coverage = risk.extract(p, lambda _: "Распознанная страница договора", progress=progress.append)
    assert coverage["pages"] == coverage["read_pages"] == 211
    assert coverage["ocr_pages"] == coverage["ocr_success"] == 10
    assert coverage["extraction_complete"] and "[Страница 211]" in text
    assert len(progress) >= 211
    result = risk.analyze(text, Model(), {}, warnings, coverage)
    assert result["status"] == "complete"  # информационное предупреждение об OCR не означает пропуск
    _, _, limited = risk.extract(p, lambda _: "Текст", {"max_pages": 200})
    assert limited["read_pages"] == 200 and not limited["extraction_complete"]


def test_resume_same_hash_and_multiple_documents():
    documents = [{"id": "a", "name": "Договор", "text": QUOTE},
                 {"id": "b", "name": "Приложение", "text": "Текст приложения " + QUOTE}]
    state = {}
    class Stops(Model):
        def complete_json(self, system, prompt, max_tokens):
            if json.loads(prompt).get("section") == 2:
                raise ValueError("synthetic quota")
            return super().complete_json(system, prompt, max_tokens)
    partial = risk.analyze("", Stops(), {}, [], {}, documents=documents, save_checkpoint=lambda x: state.update(x))
    assert partial["status"] == "partial" and partial["coverage"]["checked_chunks"] == 1
    calls = []
    class Continues(Model):
        def complete_json(self, system, prompt, max_tokens):
            calls.append(json.loads(prompt).get("section"))
            return super().complete_json(system, prompt, max_tokens)
    complete = risk.analyze("", Continues(), {}, [], {}, documents=documents, checkpoint=state)
    assert complete["status"] == "complete" and complete["coverage"]["checked_chunks"] == 2
    assert 1 not in calls and 2 in calls and None in calls
    assert complete["findings"][0]["file_name"] == "Договор"
    calls.clear()
    changed = [documents[0], {**documents[1], "text": "Изменённый файл"}]
    risk.analyze("", Continues(), {}, [], {}, documents=changed, checkpoint=state)
    assert 1 in calls  # изменившийся текст нельзя смешивать с предыдущими ответами



def test_invalid_answer_does_not_stop_later_fragments_and_resumes():
    from app.adapters.llm import LLMBadAnswer
    docs = [{"id": str(i), "name": f"Документ {i}", "text": QUOTE} for i in range(1, 5)]
    calls = []

    class LocalFailure(Model):
        def complete_json(self, system, prompt, max_tokens):
            section = json.loads(prompt).get("section")
            calls.append(section)
            if section == 2:
                raise LLMBadAnswer("private contract text")
            return super().complete_json(system, prompt, max_tokens)

    partial = risk.analyze("", LocalFailure(), {}, [], {}, documents=docs)
    assert calls == [1, 2, 3, 4]
    assert partial["status"] == "partial"
    assert partial["coverage"]["checked_chunks"] == 3
    assert partial["coverage"]["failed_chunks"] == 1
    assert partial["coverage"]["pending_chunks"] == 0
    assert "private contract text" not in json.dumps(partial)
    calls.clear()

    class Resume(Model):
        def complete_json(self, system, prompt, max_tokens):
            calls.append(json.loads(prompt).get("section"))
            return super().complete_json(system, prompt, max_tokens)

    result = risk.analyze("", Resume(), {}, [], {}, documents=docs, checkpoint=partial["checkpoint"])
    assert calls == [2, None]
    assert result["status"] == "complete" and result["coverage"]["failed_chunks"] == 0
    assert result["coverage"]["synthesis_complete"]


def test_transient_retry_and_global_quota_pause(monkeypatch):
    from app.adapters.llm import LLMProviderError
    from app.services.ai_gateway import AiBlocked
    monkeypatch.setattr(risk.time, "sleep", lambda _: None)
    docs = [{"id": str(i), "name": f"Документ {i}", "text": QUOTE} for i in range(1, 5)]
    calls = []

    class Unavailable(Model):
        def complete_json(self, system, prompt, max_tokens):
            section = json.loads(prompt)["section"]
            calls.append(section)
            if section == 1 and calls.count(1) == 1:
                raise LLMProviderError("raw provider secret", status_code=503, transient=True)
            if section == 2:
                raise AiBlocked("private quota error", reason="daily_limit")
            return super().complete_json(system, prompt, max_tokens)

    result = risk.analyze("", Unavailable(), {}, [], {}, documents=docs)
    assert calls == [1, 1, 2]  # no retries or spending after the gateway blocks
    assert result["status"] == "partial"
    assert result["coverage"]["checked_chunks"] == 1 and result["coverage"]["pending_chunks"] == 3
    assert result["coverage"]["blocked_fragment"] == 2
    assert "суточный лимит" in result["coverage"]["blocked_reason"]
    assert "private quota error" not in json.dumps(result, ensure_ascii=False)
    assert "raw provider secret" not in json.dumps(result, ensure_ascii=False)


def test_save_valid_subfragment_and_resume_without_repeating_it():
    from app.services.ai_gateway import AiBlocked
    # One root fragment, first attempt bad JSON schema, left half valid, right half blocked.
    text = "Левая часть условия. " * 90 + "Правая часть условия. " * 90
    calls = []

    class SplitThenPause(Model):
        def complete_json(self, system, prompt, max_tokens):
            fragment = json.loads(prompt)["text"]
            calls.append(fragment)
            if len(calls) == 1:
                return {"roles": ["legal"], "findings": []}
            if len(calls) == 3:
                raise AiBlocked("budget", reason="budget")
            return super().complete_json(system, prompt, max_tokens)

    partial = risk.analyze(text, SplitThenPause(), {}, [], {})
    assert len(calls) == 3 and partial["status"] == "failed"
    assert len(partial["checkpoint"]["subparts"]) == 1
    pending = calls[-1]
    calls.clear()

    class Resume(Model):
        def complete_json(self, system, prompt, max_tokens):
            calls.append(json.loads(prompt)["text"])
            return super().complete_json(system, prompt, max_tokens)

    complete = risk.analyze(text, Resume(), {}, [], {}, checkpoint=partial["checkpoint"])
    assert calls == [pending]
    assert complete["status"] == "complete" and complete["coverage"]["checked_chunks"] == 1


def test_synthesis_checkpoint_survives_pause():
    from app.services.ai_gateway import AiBlocked
    docs = [{"id": str(i), "name": f"Документ {i}", "text": QUOTE} for i in range(6)]
    calls = []

    class Summarize(Model):
        def complete_json(self, system, prompt, max_tokens):
            payload = json.loads(prompt)
            if "section_summaries" in payload:
                calls.append(payload["section_summaries"])
                if len(calls) == 2:
                    raise AiBlocked("budget", reason="budget")
            return super().complete_json(system, prompt, max_tokens)

    partial = risk.analyze("", Summarize(), {}, [], {}, documents=docs)
    assert partial["coverage"]["checked_chunks"] == 6 and not partial["coverage"]["synthesis_complete"]
    assert partial["coverage"]["planned_calls"] == 9
    first = calls[0]
    calls.clear()

    class Resume(Model):
        def complete_json(self, system, prompt, max_tokens):
            payload = json.loads(prompt)
            assert "section_summaries" in payload  # all root fragments are already saved
            calls.append(payload["section_summaries"])
            return super().complete_json(system, prompt, max_tokens)

    result = risk.analyze("", Resume(), {}, [], {}, documents=docs, checkpoint=partial["checkpoint"])
    assert result["status"] == "complete" and len(calls) == 2 and first not in calls


def test_large_review_92_fragments_keeps_old_checkpoint_and_allows_resume():
    import hashlib
    docs = [{"id": str(i), "name": f"Документ {i}", "text": QUOTE} for i in range(1, 93)]
    parts = [(d["id"], d["name"], d["text"]) for d in docs]
    signature = hashlib.sha256(json.dumps(["full", parts], ensure_ascii=False).encode()).hexdigest()
    checkpoint = {"signature": signature, "completed": {}}
    for i in range(1, 48):
        if i not in (5, 6, 13, 15, 17, 20, 24, 25, 26, 32, 37, 38, 40, 46, 47):
            rows, summary, ok = risk.validate(Model().complete_json("", json.dumps({"roles": risk.ROLES, "text": QUOTE}), 5000), QUOTE, i)
            assert ok
            checkpoint["completed"][str(i)] = {"rows": rows, "summary": summary}
    assert len(checkpoint["completed"]) == 32
    calls = []

    class Resume(Model):
        def complete_json(self, system, prompt, max_tokens):
            calls.append(json.loads(prompt).get("section"))
            return super().complete_json(system, prompt, max_tokens)

    result = risk.analyze("", Resume(), {}, [], {}, documents=docs, checkpoint=checkpoint)
    assert result["status"] == "complete" and result["coverage"]["checked_chunks"] == 92
    assert len([i for i in calls if i is not None]) == 60
    assert not set(checkpoint["completed"]) & {str(i) for i in calls if i is not None}
    assert len(calls) == result["coverage"]["planned_calls"] - 32


def test_xlsx_attachment_extraction(tmp_path):
    from openpyxl import Workbook
    path = tmp_path / "spec.xlsx"
    book = Workbook()
    book.active.title = "Спецификация"
    book.active.append(["Артикул", "Количество", QUOTE])
    book.save(path)
    text, warnings, coverage = risk.extract(path, lambda _: pytest.fail("No OCR"))
    assert "Спецификация" in text and QUOTE in text
    assert coverage["extraction_complete"] and not warnings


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
        payload = {**body, "file_id": f2["id"], "attachment_ids": [f1["id"]], "mode": "full"}
        assert c.post(url, headers=owner, json={**payload, "attachment_ids": [f2["id"]]}).status_code == 422
        class Interrupt(Model):
            def complete_json(self, system, prompt, max_tokens):
                if json.loads(prompt).get("section") == 2:
                    raise ValueError("synthetic interruption")
                return super().complete_json(system, prompt, max_tokens)
        monkeypatch.setattr(risk, "provider", lambda *_: Interrupt())
        res = c.post(url, headers=owner, json=payload)
        assert res.status_code == 202, res.text
        resume_id = res.json()["id"]
        partial = c.get(f"{url}/{resume_id}", headers=owner).json()
        assert partial["status"] == "partial" and partial["can_resume"], partial
        assert partial["coverage"]["documents"] == 2 and partial["coverage"]["checked_chunks"] == 1
        assert "checkpoint" not in partial["result"]
        assert c.post(f"{url}/{resume_id}/resume", headers=lawyer, json=body).status_code == 403
        monkeypatch.setattr(risk, "provider", lambda *_: Model())
        resumed = c.post(f"{url}/{resume_id}/resume", headers=owner, json=body)
        assert resumed.status_code == 202, resumed.text
        completed = c.get(f"{url}/{resume_id}", headers=owner).json()
        assert completed["status"] == "complete", completed
        assert completed["coverage"]["checked_chunks"] == 2
        assert len(completed["source"]["documents"]) == 2
