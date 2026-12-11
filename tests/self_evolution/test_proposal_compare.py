import sys
from pathlib import Path
from unittest.mock import patch, Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import rsi_prep as prep


def compare(tmp_path, proposals):
    rows = [{"event_id": "v" + str(i), "proposal_id": "P", "data": {"proposal": proposal}}
            for i, proposal in enumerate(proposals)]
    with patch("evolve.store.open_store", return_value=Mock(read=lambda: rows)):
        return prep.action_proposal_compare(tmp_path, tmp_path, {"eventA": "v0", "eventB": "v1"})


def test_compares_actual_candidate_text(tmp_path):
    result = compare(tmp_path, [{"candidate": {"file": "a.py", "new_text": text}}
                                for text in ("old\n", "new\n")])
    assert result["basis"] == "candidate-text"
    assert "-old\n+new\n" in result["diff"]
    assert result["sourceDigests"][0] != result["sourceDigests"][1]


def test_patch_fallback_and_missing_content(tmp_path):
    result = compare(tmp_path, [{"artifact": {"diff": text}} for text in ("+a\n", "+b\n")])
    assert result["basis"] == "recorded-patch"
    assert not compare(tmp_path, [{"summary": "a"}, {"summary": "b"}])["ok"]
    with pytest.raises(prep.PrepError):
        prep.action_proposal_compare(tmp_path, tmp_path, {"eventA": "../bad", "eventB": "v1"})
