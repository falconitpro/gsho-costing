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


def test_load_evidence_requires_full_consistent_counts_and_all_three_modes(tmp_path):
    p = tmp_path / "load.json"
    assert module.load_evidence(p) == {"found": False}
    mode = {"requests": 20, "successful": 20, "failed": 0, "p50_seconds": 0.1, "p95_seconds": 0.2, "p99_seconds": 0.3}
    data = {"concurrent_clients": 10, "rounds": 2, "results": {m: dict(mode) for m in ("cold", "cached", "actions")}, "secret": "DO NOT LOG"}
    p.write_text(json.dumps(data))
    success = module.load_evidence(p)
    assert success["passed"] and "DO NOT LOG" not in str(success)
    data["results"]["cold"].update(successful=19, failed=1)
    p.write_text(json.dumps(data))
    assert not module.load_evidence(p)["passed"]
    data["results"]["cached"]["requests"] = 1
    p.write_text(json.dumps(data))
    assert not module.load_evidence(p)["found"]
    data["results"]["cached"]["requests"] = 20
    del data["results"]["actions"]
    p.write_text(json.dumps(data))
    assert not module.load_evidence(p)["found"]
