"""Длинная причина изменения условий контракта или доработки не роняет запрос: заголовок задачи обрезается до 255 символов."""
from tests.test_api_flow import client  # noqa: F401
from app.models import Task


def test_task_title_trimmed_to_column_length():
    t = Task(deal_id="d", role="cd", title="Повторное утверждение: " + "х" * 600)
    assert len(t.title) == 255 and t.title.endswith("…")


def test_short_title_kept():
    t = Task(deal_id="d", role="cd", title="Виза: КД")
    assert t.title == "Виза: КД"


def test_terms_changed_with_long_reason(client):  # noqa: F811
    """Регрессия: «Условия контракта отличаются от КП» с причиной длиннее 255 символов — 200, а не 500."""
    from tests.test_api_flow import _ok, H, CD
    from tests.test_negotiation import _approved
    did, _vid, _ = _approved(client)
    assert _ok(client.post(f"/api/deals/{did}/outcome", headers=H(CD), json={"outcome": "won", "reason": "торги"}))["status"] == "contract"
    reason = "Подписанный договор отличается от КП: " + "цена, сроки, оплата, гарантия; " * 20
    assert _ok(client.post(f"/api/deals/{did}/execution/terms-changed", headers=H(CD), json={"reason": reason}))["status"] == "cd_approval"
