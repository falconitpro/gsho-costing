"""ИИ как инструмент: черновик сверки ответа завода. Ничего не сохраняет, «соответствует» подтверждает человек, цитаты проверяются дословно."""
import io
import json

from tests.test_api_flow import client, _ok, H, MGR, LOG  # noqa: F401
from tests.test_ai_gateway_d230 import _reset

ANSWER = ["Ответ изготовителя (учебный).",
          "1.1: 额定载重 7000 kg。",
          "1.2: Стандартный ковш 3 300 л (SAE); ковш 3,8 м³ доступен как опция.",
          "2.2: 发动机排放：国三（非道路）。",
          "3.2: Паспорт: 41 800 кг. Чертёж ред. 4: 42 600 кг."]


def _docx() -> bytes:
    from docx import Document
    d = Document()
    for p in ANSWER:
        d.add_paragraph(p)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def test_factory_check_is_draft_only(client, monkeypatch):  # noqa: F811
    from app.adapters import llm as llm_mod
    from scripts.seed import run as seed
    seed()
    _reset(client)
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "k")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    answer = {"rows": [
        {"no": 1, "status": "ok", "value": "7000 kg", "quote": "额定载重 7000 kg", "reason": "равно пределу"},
        {"no": 2, "status": "deviation", "value": "3 300 л", "quote": "Стандартный ковш 3 300 л (SAE)", "reason": "меньше 3,5"},
        {"no": 3, "status": "ok", "value": "Stage IIIA", "quote": "Stage IIIA подтверждён", "reason": "выдумано"},   # цитаты нет в ответе
        {"no": 9, "status": "ok", "value": "x", "quote": "x"}]}                                                      # нет такой строки
    seen = []

    def fake_chat(self, messages, temperature=0.1, max_tokens=4000):
        seen.append(messages[-1]["content"])
        return llm_mod.LLMResult(json.dumps(answer, ensure_ascii=False), self.name, self.model, {})
    monkeypatch.setattr(llm_mod.OpenAIChat, "chat", fake_chat)

    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "Сверка ответа завода"}), 201)
    did = deal["id"]
    _ok(client.post(f"/api/deals/{did}/documents", headers=H(MGR), data={"category": "client_other", "comment": "ответ завода"},
                    files={"file": ("Ответ завода.docx", _docx())}), 201)
    files = _ok(client.get(f"/api/deal-spec/deals/{did}/factory-files", headers=H(MGR)))
    assert [f["name"] for f in files] == ["Ответ завода.docx"]
    rows = [{"no": 1, "name_ru": "Грузоподъёмность", "unit": "кг", "requirement": "не менее 7 000 кг"},
            {"no": 2, "name_ru": "Объём ковша", "unit": "м³", "requirement": "не менее 3,5 м³ по SAE"},
            {"no": 3, "name_ru": "Экологический класс", "unit": "", "requirement": "не ниже Stage IIIA / Tier 3"},
            {"no": 4, "name_ru": "Масса", "unit": "кг", "requirement": "не более 42 000 кг"},
            {"no": 5, "name_ru": "Цвет", "unit": "", "requirement": ""}]
    url = f"/api/deal-spec/deals/{did}/factory-check"
    res = _ok(client.post(url, headers=H(MGR), data={"attachment_id": files[0]["id"], "rows": json.dumps(rows, ensure_ascii=False)}))
    p = {x["no"]: x for x in res["proposals"]}
    assert set(p) == {1, 2, 3}
    assert p[1]["status"] == "ok" and p[1]["verified"] and "вручную" in p[1]["note"]
    assert p[2]["status"] == "deviation" and p[2]["verified"]
    assert p[3]["status"] == "unknown" and not p[3]["verified"] and "соответствует" in p[3]["note"]   # выдуманная цитата не даёт «ok»
    assert [m["no"] for m in res["missing"]] == [4]                                                   # строка без ответа ИИ видна человеку
    assert "Цвет" not in seen[-1] and "国三" in seen[-1]
    # ничего не сохранено
    d = _ok(client.get(f"/api/deals/{did}", headers=H(MGR)))
    assert all(not x.get("tech_params") for x in d.get("positions", []))
    # права и проверки
    assert client.post(url, headers=H(LOG), data={"attachment_id": files[0]["id"], "rows": json.dumps(rows)}).status_code in (403, 404)
    assert client.post(url, headers=H(MGR), data={"attachment_id": files[0]["id"], "rows": json.dumps([rows[-1]])}).status_code == 422
    up = _ok(client.post(url, headers=H(MGR), data={"rows": json.dumps(rows, ensure_ascii=False)}, files={"file": ("answer.docx", _docx())}))
    assert up["file"] == "answer.docx"
    _reset(client)
