import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from rsi_observatory import proposal_change_summary, proposal_versions


class ProposalChangeSummaryTest(unittest.TestCase):
    def test_summary_is_derived_from_diff_without_claiming_benefit(self):
        result = proposal_change_summary({
            "expected": "lower cost", "artifact": {
                "files": ["a.py"],
                "diff": "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n",
            },
        })
        assert result["addedLines"] == result["removedLines"] == 1
        assert result["addedPreview"] == ["new"]
        assert result["removedPreview"] == ["old"]
        assert result["expected"] == "lower cost"
        assert "verifiedBenefit" not in result

    def test_missing_and_large_diff_are_explicit(self):
        assert proposal_change_summary({})["basis"] == "missing"
        result = proposal_change_summary({"artifact": {"diff": "\n".join("+" + "x" * 300 for _ in range(9))}})
        assert result["addedLines"] == 9
        assert len(result["addedPreview"]) == 6
        assert len(result["addedPreview"][0]) == 240
        assert result["previewTruncated"] is True

    def test_hunk_content_resembling_file_headers_is_counted(self):
        result = proposal_change_summary({"artifact": {"diff":
            "--- a/f\n+++ b/f\n@@ -1 +1 @@\n--- old\n+++ new\n"}})
        assert result["removedPreview"] == ["-- old"]
        assert result["addedPreview"] == ["++ new"]

    def test_versions_preserve_events_and_do_not_infer_parents(self):
        rows = [{"event_id": str(i), "proposal_id": "P", "data": {
            "proposal": {"artifact": {"diff": diff}}}}
            for i, diff in enumerate(["+a", "+a", "+b"])]
        versions = proposal_versions(rows, "P")
        assert len(versions) == 3
        assert versions[0]["artifactSha256"] == versions[1]["artifactSha256"]
        assert versions[1]["artifactSha256"] != versions[2]["artifactSha256"]
        assert all("parent" not in version for version in versions)
        assert proposal_versions(rows, "missing") == []


if __name__ == "__main__":
    unittest.main()
