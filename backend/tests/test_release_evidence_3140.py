"""Артефакты приемки: нет ложного PASS без отчёта, только агрегаты."""
import importlib.util
import json
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / "scripts/ci/release_evidence.py"
SPEC = importlib.util.spec_from_file_location("release_evidence", PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def test_recovery_report_requires_matching_contents(tmp_path):
    p = tmp_path / "recovery.json"
    assert module.recovery_evidence(p) == {"found": False}
    p.write_text("{")
    assert module.recovery_evidence(p) == {"found": False}
    data = {"postgres_major": 16, "schema_tables": 241, "total_rows": 12,
            "schema_and_row_counts_match": True, "all_table_contents_match": False,
            "private": "do not publish"}
    p.write_text(json.dumps(data))
    assert not module.recovery_evidence(p)["passed"]
    data["all_table_contents_match"] = True
    p.write_text(json.dumps(data))
    result = module.recovery_evidence(p)
    assert result["passed"] and result["total_rows"] == 12 and "private" not in result


def test_field_shift_report_requires_both_scenarios(tmp_path):
    p = tmp_path / "field-shift.log"
    assert module.field_shift_evidence(p) == {"found": False}
    p.write_text("OK offline · 3 events · reload · sync\n", encoding="utf-8")
    assert not module.field_shift_evidence(p)["passed"]
    p.write_text("OK offline · 3 events · reload · sync\nOK offline · conflict · supervisor · receipt\n", encoding="utf-8")
    assert module.field_shift_evidence(p)["passed"]
