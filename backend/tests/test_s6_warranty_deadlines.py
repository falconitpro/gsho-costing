from datetime import date, timedelta

from app.services.warranty_deadlines import answer_bucket, answer_summary

TODAY = date(2027, 1, 1)


def test_only_sent_claims_wait_for_an_answer():
    for status in ("draft", "accepted", "partial", "rejected", "compensated", "closed"):
        assert answer_bucket(status, TODAY - timedelta(days=1), TODAY) is None
        assert answer_bucket(status, None, TODAY) is None


def test_deadline_boundaries_and_oldest_delay():
    rows = [("sent", TODAY + timedelta(days=n)) for n in (-5, -1, 0, 1)]
    rows.extend([("sent", None), ("closed", date(2025, 1, 1))])
    assert answer_summary(rows, TODAY) == {
        "total": 5, "overdue": 2, "today": 1, "upcoming": 1, "undated": 1,
        "max_days_late": 5, "as_of": "2027-01-01",
    }


def test_empty_summary():
    summary = answer_summary([], TODAY)
    assert summary["total"] == summary["max_days_late"] == 0


def test_dashboard_and_registry_agree():
    rows = [(s, due) for s in ("sent", "draft", "accepted", "closed")
            for due in (None, TODAY, date(2026, 12, 31), date(2027, 1, 2))]
    summary = answer_summary(iter(rows), TODAY)
    for key in ("overdue", "today", "upcoming", "undated"):
        assert summary[key] == sum(answer_bucket(s, due, TODAY) == key for s, due in rows) == 1
