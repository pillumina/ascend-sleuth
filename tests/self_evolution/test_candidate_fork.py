import json
import sys
import tempfile
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import rsi_prep as prep


class CandidateForkTest(unittest.TestCase):
    def tmp_path(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def test_arm_scope_does_not_choose_first_same_named_candidate(self):
        state = {"arm_results": [
            {"arm": "a", "candidates": [{"id": "c1", "text": "first"}]},
            {"arm": "b", "candidates": [{"id": "c1", "text": "second"}]},
        ]}
        assert prep._candidate_texts(state, "c1") == {"first", "second"}
        assert prep._candidate_texts(prep._candidate_scope(state, "b"), "c1") == {"second"}
        assert prep._candidate_texts(prep._candidate_scope(state, "missing"), "c1") == set()

    def test_fork_preserves_source_and_rejects_changed_seed(self):
        tmp_path = self.tmp_path()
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
        with self.assertRaisesRegex(prep.PrepError, "种子已改变"):
            prep.action_generate(tmp_path, base, {"draft": draft})
        payload["textDigest"] = "incorrect"
        assert not prep.action_candidate_fork(tmp_path, base, payload)["ok"]
        payload["textDigest"] = ""
        assert not prep.action_candidate_fork(tmp_path, base, payload)["ok"]


if __name__ == "__main__":
    unittest.main()
