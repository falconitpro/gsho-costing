"""D-239: ИИ читает ТЗ клиента — подсказки при заведении сделки и требования заказчика в таблице позиции; ничего не сохраняет."""
import io
import json

from tests.test_api_flow import client, _ok, H, MGR, LOG  # noqa: F401
from tests.test_ai_gateway_d230 import _reset

TZ = [
    "ТЕХНИЧЕСКОЕ ЗАДАНИЕ на поставку погрузочно-доставочной машины",
    "Количество: 3 (три) единицы. Место поставки: рудник «Кедровский», Красноярский край.",
    "Срок подачи предложений — 15.12.2026.",
    "1. Грузоподъёмность — не менее 14 т.",
    "2. Объём ковша — 7 м3.",
    "3. Двигатель — Cummins или эквивалент, мощностью не менее 250 кВт.",
    "4. Система пожаротушения — автоматическая, ANSUL.",
    "5. Кабина ROPS/FOPS с кондиционером.",
]


def _docx() -> bytes:
    from docx import Document
    d = Document()
    for p in TZ:
        d.add_paragraph(p)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def test_deal_spec_prefill_and_requirements(client, monkeypatch):  # noqa: F811
    from app.adapters import llm as llm_mod
    from scripts.seed import run as seed
    seed()
    _reset(client)
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "k")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    from tests.test_api_flow import GD
    types = _ok(client.get("/api/refs/machine-types", headers=H(MGR)))
    mt = types[0]["name"] if types else _ok(client.post("/api/refs/machine-types", headers=H(GD), json={"name": "ПДМ подземная"}), 201)["name"]
    answers = {
        "prefill": {"machine_type": mt.upper(), "machine_type_text": "погрузочно-доставочная машина", "qty": 3, "site": "рудник «Кедровский»",
                    "region": "Красноярский край", "kp_due": "2026-12-15", "summary": "3 ПДМ на рудник"},
        "req": {"rows": [{"no": 1, "requirement": "не менее 14 т", "quote": "Грузоподъёмность — не менее 14 т."},
                         {"no": 2, "requirement": "8 м3", "quote": "Объём ковша — 8 м3."},          # выдумано: в ТЗ 7 м3
                         {"no": 3, "requirement": "Cummins или эквивалент, не менее 250 кВт", "quote": "Двигатель — Cummins или эквивалент, мощностью не менее 250 кВт."},
                         {"no": 99, "requirement": "x", "quote": "x"}],
                "extra": [{"name": "Система пожаротушения", "unit": "", "requirement": "автоматическая, ANSUL", "quote": "Система пожаротушения — автоматическая, ANSUL."},
                          {"name": "Грузоподъёмность", "unit": "т", "requirement": "14", "quote": "-"}]},
    }
    seen = []

    def fake_chat(self, messages, temperature=0.1, max_tokens=4000):
        u = messages[-1]["content"]
        seen.append((self.model, u))
        key = "prefill" if "Типы техники в CRM" in u else "req"
        return llm_mod.LLMResult(json.dumps(answers[key], ensure_ascii=False), self.name, self.model, {})
    monkeypatch.setattr(llm_mod.OpenAIChat, "chat", fake_chat)

    # заведение сделки: подсказки по файлу, до создания сделки
    r = _ok(client.post("/api/deal-spec/prefill", headers=H(MGR), files={"file": ("ТЗ ПДМ.docx", _docx())}))
    assert r["machine_type"] == mt and r["qty"] == 3 and r["kp_due"] == "2026-12-15" and r["region"] == "Красноярский край"
    assert seen[-1][0] == "gpt://b1gtest/yandexgpt/rc"                      # класс 2 — YandexGPT Pro
    assert client.post("/api/deal-spec/prefill", headers=H(LOG), files={"file": ("t.docx", _docx())}).status_code == 403
    assert client.post("/api/deal-spec/prefill", headers=H(MGR), files={"file": ("t.exe", b"MZ")}).status_code == 422
    answers["prefill"].update(qty=5, kp_due="2026-12-20")                    # не из файла — не предлагаем
    r = _ok(client.post("/api/deal-spec/prefill", headers=H(MGR), files={"file": ("ТЗ.docx", _docx())}))
    assert r["qty"] is None and r["kp_due"] == ""

    # сделка с ТЗ → требования в форме позиции
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "Рудник"}), 201)
    _ok(client.post(f"/api/deals/{deal['id']}/documents", headers=H(MGR), data={"category": "client_spec", "comment": "загружено при заведении сделки"},
                    files={"file": ("ТЗ ПДМ.docx", _docx())}), 201)
    files = _ok(client.get(f"/api/deal-spec/deals/{deal['id']}/files", headers=H(MGR)))
    assert files and files[0]["category"] == "client_spec"
    rows = [{"no": 1, "name_ru": "Грузоподъёмность", "unit": "т", "customer_requirement_ru": ""},
            {"no": 2, "name_ru": "Объём ковша", "unit": "м3", "customer_requirement_ru": ""},
            {"no": 3, "name_ru": "Двигатель", "unit": "", "customer_requirement_ru": "Cummins или эквивалент, не менее 250 кВт"}]
    url = f"/api/deal-spec/deals/{deal['id']}/requirements"
    res = _ok(client.post(url, headers=H(MGR), data={"attachment_id": files[0]["id"], "rows": json.dumps(rows, ensure_ascii=False)}))
    p = {x["no"]: x for x in res["proposals"]}
    assert set(p) == {1, 2}                                                  # строка 3 уже совпадает, 99 — нет такой строки
    assert p[1]["verified"] and p[1]["value"] == "не менее 14 т"
    assert p[2]["verified"] is False                                         # 8 м3 в ТЗ нет
    assert [x["name"] for x in res["extra"]] == ["Система пожаротушения"]   # «Грузоподъёмность» уже есть в таблице
    assert "Грузоподъёмность" in seen[-1][1] and "не менее 14 т" in seen[-1][1]
    # загрузка файла прямо в форме позиции; права — как на правку таблицы
    res2 = _ok(client.post(url, headers=H(MGR), data={"rows": json.dumps(rows, ensure_ascii=False)}, files={"file": ("tz2.docx", _docx())}))
    assert res2["file"] == "tz2.docx"
    assert client.post(url, headers=H(LOG), data={"attachment_id": files[0]["id"], "rows": json.dumps(rows)}).status_code in (403, 404)
    assert client.post(url, headers=H(MGR), data={"attachment_id": files[0]["id"], "rows": "[]"}).status_code == 422
    _reset(client)
