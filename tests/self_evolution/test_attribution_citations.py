import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from evolve.trace_source import TraceDoc
from evolve.workbench_attribution import verify_citations


def test_quote_verification_is_reproducible_and_deduplicated():
    docs = [TraceDoc("t1", Path("t1.yaml"), "hash", [
        {"action": "triage", "output": "没有检查负载类型就选择候选"}])]
    match = {"traceId": "t1", "step": 1, "quote": "没有检查负载类型就选择候选"}
    missing = {"traceId": "t1", "step": 1, "quote": "原文中不存在的完整句子"}
    result = verify_citations([match, match, missing], docs)
    assert (result["matched"], result["total"], result["rate"]) == (1, 2, 0.5)
    assert result["checks"][1]["reason"] == "quote_not_found"
    assert result["method"] == "trace-quote-match-v1"


def test_missing_quotes_are_unknown_and_bad_locations_fail():
    doc = TraceDoc("t", Path("t.yaml"), "hash", [{"output": "some long evidence"}])
    assert verify_citations(None, [doc])["rate"] is None
    checks = verify_citations([
        {"traceId": "missing", "step": 1, "quote": "some long evidence"},
        {"traceId": "t", "step": True, "quote": "some long evidence"},
        {"traceId": "t", "step": 1, "quote": "some"},
    ], [doc])
    assert checks["rate"] == 0
    assert [item["reason"] for item in checks["checks"]] == ["unknown_trace", "invalid_step", "quote_too_short"]
