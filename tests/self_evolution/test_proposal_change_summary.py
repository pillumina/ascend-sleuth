import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from rsi_observatory import proposal_change_summary


def test_summary_is_derived_from_diff_without_claiming_benefit():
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


def test_missing_and_large_diff_are_explicit():
    assert proposal_change_summary({})["basis"] == "missing"
    result = proposal_change_summary({"artifact": {"diff": "\n".join("+" + "x" * 300 for _ in range(9))}})
    assert result["addedLines"] == 9
    assert len(result["addedPreview"]) == 6
    assert len(result["addedPreview"][0]) == 240
    assert result["previewTruncated"] is True


def test_hunk_content_resembling_file_headers_is_counted():
    result = proposal_change_summary({"artifact": {"diff":
        "--- a/f\n+++ b/f\n@@ -1 +1 @@\n--- old\n+++ new\n"}})
    assert result["removedPreview"] == ["-- old"]
    assert result["addedPreview"] == ["++ new"]
