import unittest
from scripts.evolve.cli.arms import _arm_round, _arm_candidates


class SearchDetailsTest(unittest.TestCase):
    def test_score_feedback_and_search_samples_survive_record_projection(self):
        arm = {"arm": "gepa", "loop": "gepa", "search_samples": ["s1", "s2"],
               "candidates": [{"id": "c1", "scores": {"s1": 0, "s2": 1},
                               "feedback": {"s1": "根因未命中", "s2": "命中"}}]}
        candidate = _arm_candidates(arm)[0]
        assert candidate["scores"] == {"s1": 0, "s2": 1}
        assert candidate["feedback"]["s1"] == "根因未命中"
        assert _arm_round(arm)["search_details"]["search_samples"] == ["s1", "s2"]

    def test_search_details_preserve_algorithm_evidence_without_defaults(self):
        record = _arm_round({"loop": "gepa", "pareto": ["seed", "c1"],
                             "select_stage": "select.pareto", "best_id": "c1",
                             "best_score": 0.75, "eval_score": 0.5})
        assert record["search_details"]["pareto"] == ["seed", "c1"]
        assert record["search_details"]["select_stage"] == "select.pareto"
        assert record["best_score"] != record["eval_score"]
        assert "accepted" not in record["search_details"]
        assert _arm_round({"loop": "gepa"})["search_details"] == {}


if __name__ == "__main__":
    unittest.main()
