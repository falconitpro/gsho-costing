"""Отрицательные сценарии приёмки. Все отчёты создаются в tmp_path."""
import importlib.util
import json
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("evidence_s8", Path(__file__).resolve().parents[2] / "scripts/ci/release_evidence.py")
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)


def test_recovery_requires_postgres16_and_both_verifications(tmp_path):
    path = tmp_path / "restore.json"
    good = {"postgres_major": 16, "schema_and_row_counts_match": True, "all_table_contents_match": True}
    for key in good:
        path.write_text(json.dumps({k: v for k, v in good.items() if k != key}))
        assert not evidence.recovery_evidence(path).get("passed")
    for patch in ({"postgres_major": 15}, {"schema_and_row_counts_match": 1}, {"all_table_contents_match": "true"}):
        path.write_text(json.dumps({**good, **patch}))
        assert not evidence.recovery_evidence(path).get("passed")


def test_offline_log_cannot_pass_on_partial_or_quoted_success(tmp_path):
    path = tmp_path / "field.log"
    sync = "OK offline · 3 events · reload · sync"
    review = "OK offline · conflict · supervisor · receipt"
    for lines in ([], [sync, sync], [review, review], [sync, "ERROR: " + review], ["old: " + sync, review]):
        path.write_text("\n".join(lines), encoding="utf-8")
        assert not evidence.field_shift_evidence(path).get("passed")


def test_load_rejects_invalid_timings_and_partial_failures(tmp_path):
    path = tmp_path / "load.json"
    good = dict(requests=10, successful=10, failed=0, p50_seconds=1, p95_seconds=2, p99_seconds=3)
    for mode in ("cold", "cached", "actions"):
        for patch in ({"p99_seconds": 1}, {"p50_seconds": -1}, {"p95_seconds": True},
                      {"p99_seconds": float("inf")}, {"successful": 9, "failed": 1}):
            results = {k: dict(good) for k in ("cold", "cached", "actions")}
            results[mode].update(patch)
            path.write_text(json.dumps(dict(concurrent_clients=10, rounds=1, results=results)))
            assert not evidence.load_evidence(path).get("passed")
