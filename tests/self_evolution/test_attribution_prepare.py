import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import rsi_prep as prep


def test_attribution_reads_seed_and_carries_change_goal(tmp_path):
    path = tmp_path / "skills" / "diagnose" / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("# Routing\nImprove routing hints\n", encoding="utf-8")
    result = {"regions": [{"region": "diagnose.routing_hints", "change": "先核对路由证据"}]}
    payload = {"target": "skill", "component": "diagnose.routing_hints", "attribution": {"id": "saved"}}
    with patch.object(prep.workbench_attribution, "binding", return_value=result):
        data = prep.action_attribution_prepare(tmp_path, tmp_path, payload)
    draft = data["draftPatch"]
    assert draft["seed"]["text"] == path.read_text(encoding="utf-8")
    assert draft["seed"]["sha256"] == prep.sha256_text(draft["seed"]["text"])
    assert draft["goal"] == "先核对路由证据"
    assert not data["needsFileSelection"]


def test_multiple_files_require_explicit_selection(tmp_path):
    result = {"regions": [{"region": "harness.scheduler"}]}
    payload = {"target": "harness", "component": "harness.scheduler", "attribution": {"id": "saved"}}
    with patch.object(prep.workbench_attribution, "binding", return_value=result), patch.object(
            prep, "action_seed_files", return_value={"files": [
                {"path": "a.py", "allowed": True}, {"path": "b.py", "allowed": True}]}):
        data = prep.action_attribution_prepare(tmp_path, tmp_path, payload)
    assert data["needsFileSelection"]
    assert "seed" not in data["draftPatch"]
