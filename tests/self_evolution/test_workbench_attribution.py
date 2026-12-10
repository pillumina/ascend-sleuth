import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from evolve.workbench_attribution import analyze, binding, catalog, history
from evolve.trace_source import LocalTraceSource


def test_selection_history_and_experiment_binding(tmp_path):
    traces = tmp_path / "traces"
    traces.mkdir()
    trace = traces / "one.yaml"
    trace.write_text("trace:\n- {action: attribution, component: routing, attribution_kind: execution, evidence: missed}\n", encoding="utf-8")
    source = LocalTraceSource(tmp_path)
    selected = catalog(tmp_path, source)["traces"]
    base = tmp_path / "runtime"
    first = analyze(tmp_path, base, selected, source)["result"]
    draft = {"target": "skill", "component": "diagnose.routing_hints",
             "attribution": {key: first[key] for key in ("id", "snapshotId", "sourceId")}}
    assert binding(base, draft) == first
    assert binding(base, {}) is None
    trace.write_text("trace: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        analyze(tmp_path, base, selected, source)
    second = analyze(tmp_path, base, catalog(tmp_path, source)["traces"], source)["result"]
    assert second["regions"] == []
    assert len(history(base)["results"]) == 2
    assert binding(base, draft) == first
    draft["component"] = "diagnose.trace_evidence"
    with pytest.raises(ValueError, match="region"):
        binding(base, draft)


def test_invalid_selection_writes_no_history(tmp_path):
    source = LocalTraceSource(tmp_path)
    for selected in ([], None, [{"id": "../missing", "sha256": "bad"}]):
        with pytest.raises(ValueError):
            analyze(tmp_path, tmp_path, selected, source)
    assert history(tmp_path)["results"] == []
