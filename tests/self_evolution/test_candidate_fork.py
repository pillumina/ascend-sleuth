import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import rsi_prep as prep


def test_fork_preserves_source_and_rejects_changed_seed(tmp_path):
    base = tmp_path / ".s2-replay" / "evolve"
    bundle = base / "workspace" / "prep" / "old"
    bundle.mkdir(parents=True)
    state = bundle / "state.json"
    text = "routing candidate text"
    original = json.dumps({"candidates": [{"candidate_id": "c1", "text": text}]})
    state.write_text(original, encoding="utf-8")
    payload = {"experimentId": "old", "candidateId": "c1", "target": "skill",
               "component": "diagnose.routing_hints", "textDigest": prep.sha256_text(text)}
    result = prep.action_candidate_fork(tmp_path, base, payload)
    assert result["ok"]
    draft = result["draftPatch"]
    assert draft["experimentName"] == ""
    assert draft["seed"]["text"] == text
    assert draft["parentCandidate"]["experimentId"] == "old"
    assert state.read_text(encoding="utf-8") == original
    draft["seed"]["text"] = "changed"
    with pytest.raises(prep.PrepError, match="种子已改变"):
        prep.action_generate(tmp_path, base, {"draft": draft})
    payload["textDigest"] = "incorrect"
    assert not prep.action_candidate_fork(tmp_path, base, payload)["ok"]
    payload["textDigest"] = ""
    assert not prep.action_candidate_fork(tmp_path, base, payload)["ok"]
