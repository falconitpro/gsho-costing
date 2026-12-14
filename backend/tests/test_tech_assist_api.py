import json
from base64 import b64decode
from io import BytesIO

from app.services import ai_gateway
from openpyxl import load_workbook

from tests.test_api_flow import LOG, MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_ai_draft_uses_gateway_and_never_mutates(client, monkeypatch):  # noqa: F811
    api, url, _, _ = fixture(client)
    calls = []

    class Fake:
        def complete_json(self, prompt, data, **options):
            assert "2500 мм" not in data and "confidential" not in data
            d = json.loads(data)
            if "fields" in d:
                j = next(
                    i
                    for i, _, label, _ in d["fields"]
                    if "просвет под машиной" in label
                )
                return {"links": [{"source": 0, "field": j, "name": "Клиренс"}]}
            if "parameters" in d:
                return {"groups": [[0, 1]]}
            if "state" in d:
                return {"tip": "Проверьте габаритный чертёж."}
            return {"questions": [[0, "measure"]]}

    def model(db, user_id, task):
        calls.append(task)
        return Fake()

    monkeypatch.setattr(ai_gateway, "llm_for", model)
    h = H(MGR)

    def post(path, **fields):
        return _ok(
            client.post(url + "/" + path, headers=h, json=dict(revision=2, **fields))
        )

    for mode in ("requirements", "factory"):
        assert post(
            "suggest-links",
            mode=mode,
            items=[{"value": "confidential", "name": "Клиренс"}],
        ) == [{"index": 0, "key": "common.clearance"}]
    assert post("ai-row", key="common.width")["ai"] == ["tip"]
    assert post("ai-questions")[0]["key"] == "common.width"
    draft = post("ai-spec")
    assert draft["ready"] == 0 and draft["pending"] > 1
    assert load_workbook(BytesIO(b64decode(draft["file"]))).active.max_row == 2
    assert calls == [
        "deal_spec",
        "deal_factory_check",
        "deal_factory_check",
        "deal_factory_check",
        "deal_spec_layout",
    ]
    assert (
        client.post(url + "/ai-spec", headers=h, json={"revision": 1}).status_code
        == 409
    )
    assert client.post(
        url + "/ai-spec", headers=H(LOG), json={"revision": 2}
    ).status_code in (403, 404)
    assert _ok(client.get(api, headers=h))["positions"][0]["revision"] == 2
