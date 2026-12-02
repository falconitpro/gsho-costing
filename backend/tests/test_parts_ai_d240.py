"""D-240: заявка на запчасти из любого файла клиента — Excel с колонками без ИИ, Word/PDF/скан/письмо — ИИ; ничего не сохраняется."""
from __future__ import annotations

import io
import json
import os
import tempfile
import uuid

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import Workbook  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
MGR, CD, GD, LOG = "manager@example.com", "cd@example.com", "evgeniy@dobrov.pro", "logist@example.com"
T = uuid.uuid4().hex[:5].upper()


def _docx(lines) -> bytes:
    from docx import Document
    d = Document()
    for p in lines:
        d.add_paragraph(p)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def test_parts_request_from_any_file(monkeypatch):
    from app.adapters import llm as llm_mod
    seed()
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "k")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    answer = {"lines": [{"article": f"OEM {T}", "name": "Фильтр топливный", "qty": 12, "unit": "шт"},
                        {"article": "ZZZ-999", "name": "Палец рулевой", "qty": 2, "unit": "шт"},          # номера нет в письме
                        {"article": "", "name": "Итого", "qty": 0}],
              "machine": "Sandvik LH410, зав. № L410D123", "urgent": True, "warranty": False, "client_name": "ООО «Рудник»",
              "contact": "Петров, +7 900 000-00-00", "comment": "доставка до рудника"}
    seen = []

    def fake_chat(self, messages, temperature=0.1, max_tokens=4000):
        seen.append(messages[-1]["content"])
        return llm_mod.LLMResult(json.dumps(answer, ensure_ascii=False), self.name, self.model, {})
    monkeypatch.setattr(llm_mod.OpenAIChat, "chat", fake_chat)
    with TestClient(app) as c:
        c.put("/api/ai/settings", headers=H(GD), json={"stopped": False, "routing": {}})
        p = c.post("/api/parts/catalog", headers=H(CD), json={"article": f"EN-{T}", "name_ru": "Фильтр топливный", "oem_number": f"OEM-{T}"}).json()
        # Word: письмо с заявкой — читает ИИ, строки подбираются по каталогу
        doc = _docx(["Добрый день! Машина Sandvik LH410, зав. № L410D123 стоит, просим срочно:",
                     f"1. Фильтр топливный, кат. № OEM-{T} — 12 шт.", "2. Палец рулевой — 2 шт.", "Петров, +7 900 000-00-00"])
        r = c.post("/api/parts/requests/ai-file", headers=H(MGR), files={"file": ("заявка.docx", doc)})
        assert r.status_code == 200, r.text
        res = r.json()
        assert res["ai"]["urgent"] is True and res["ai"]["machine"].startswith("Sandvik") and res["ai"]["unverified"] == 1
        assert len(res["lines"]) == 3
        l1, l2 = res["lines"][0], res["lines"][1]
        assert l1["ai_verified"] and l1["part"] and l1["part"]["id"] == p["id"] and l1["qty"] == 12
        assert l2["ai_verified"] is False and "номера нет" in l2["ai_note"]
        assert res["lines"][2]["qty"] == 1                                       # без количества — 1
        assert "OEM-" + T in seen[-1]
        # Excel с понятными колонками — без ИИ, как раньше
        wb = Workbook()
        ws = wb.active
        for row in (["Кат. номер", "Наименование", "Кол-во"], [f"OEM-{T}", "Фильтр топливный", 3]):
            ws.append(row)
        b = io.BytesIO()
        wb.save(b)
        n = len(seen)
        x = c.post("/api/parts/requests/ai-file", headers=H(MGR), files={"file": ("order.xlsx", b.getvalue())}).json()
        assert x["ai"] is None and x["lines"][0]["qty"] == 3 and len(seen) == n
        # ограничения
        assert c.post("/api/parts/requests/ai-file", headers=H(MGR), files={"file": ("old.doc", b"\xd0\xcf")}).status_code == 422
        assert c.post("/api/parts/requests/ai-file", headers=H(LOG), files={"file": ("z.docx", doc)}).status_code == 403
        # письмо .eml
        eml = ("Subject: Заявка на запчасти\nFrom: ruda@example.com\nContent-Type: text/plain; charset=utf-8\n\n"
               f"Просим поставить фильтр OEM-{T} — 12 шт., палец рулевой — 2 шт.").encode()
        e = c.post("/api/parts/requests/ai-file", headers=H(MGR), files={"file": ("zayavka.eml", eml, "message/rfc822")}).json()
        assert e["ai"] and "Тема: Заявка на запчасти" in seen[-1]
        # ИИ остановлен — понятный отказ, ничего не создано
        c.put("/api/ai/settings", headers=H(GD), json={"stopped": True})
        assert c.post("/api/parts/requests/ai-file", headers=H(MGR), files={"file": ("z.docx", doc)}).status_code == 409
        c.put("/api/ai/settings", headers=H(GD), json={"stopped": False})
