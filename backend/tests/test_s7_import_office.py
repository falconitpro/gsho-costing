"""Синтетические проверки, без БД, внешнего ИИ и отправки писем."""
from app.services.hr_zup_import import parse
from app.services.office_ai import _email


def test_zup_rejects_truncation_without_exposing_number():
    prefix = "A" * 64
    rows = [["ФИО", "Табельный номер"], ["Тест Первый", prefix],
            ["Тест Второй", prefix + "B"], ["Тест Третий", prefix + "C"]]
    records, errors, _ = parse(rows)
    assert [r["tab_no"] for r in records] == [prefix]
    assert [e["row"] for e in errors] == [3, 4]
    assert prefix not in str(errors)


def test_zup_zero_and_text_ids_are_not_blank():
    rows = [["ФИО", "Табельный номер"], ["Тест Первый", 0], ["Тест Второй", " 001 "], ["Тест Третий", None]]
    records, errors, _ = parse(rows)
    assert not errors
    assert [r["tab_no"] for r in records] == ["0", "001", ""]


def test_office_ai_only_accepts_complete_mailboxes():
    candidate = "help@example.test"
    for src in ("otherhelp@example.test", "sales+help@example.test", "it.help@example.test",
                "help@example.test.invalid", "help@example.testing", "help@example.test-ops"):
        assert not _email(candidate, src)
    for src in ("<help@example.test>", "ответ: help@example.test.", "mailto:help@example.test"):
        assert _email(candidate.upper(), src) == candidate
    assert _email("sales+help@example.test", "sales+help@example.test") == "sales+help@example.test"
