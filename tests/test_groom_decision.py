"""新分类的证据要求、提问时机与本地演示。"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from groom_answer import AnswerError, apply_answer  # noqa: E402
from groom_common import assessment_action, find_drafts  # noqa: E402
from groom_decision import assessment_for, decision_errors  # noqa: E402
from groom_demo import CANDIDATE, QUESTION, example, respond  # noqa: E402
from groom_pr_body import plan_pr_batches  # noqa: E402
from groom_record import apply_evidence_guard  # noqa: E402
from groom_status import question_text  # noqa: E402


class DecisionTest(unittest.TestCase):
    def test_variant_requires_three_distinct_facts_and_a_bound_target(self):
        decision = dict(action="variant", candidate_case=CANDIDATE, needs_human=False,
                        same_cause="首次复测也确认队列上限过低", increment="新版本错误码变化",
                        distinguish="按版本选检索词", reason="补充新版报错")
        self.assertFalse(decision_errors(decision, [CANDIDATE]))
        for key in ("candidate_case", "same_cause", "increment", "distinguish"):
            with self.subTest(key=key):
                self.assertTrue(decision_errors({**decision, key: None}, [CANDIDATE]))
        self.assertTrue(decision_errors(decision, []))
        self.assertTrue(decision_errors(dict(decision, independent_cause="另有原因"), [CANDIDATE]))

    def test_legacy_variant_cannot_merge_on_symptoms_alone(self):
        for value in ("different", "unknown"):
            item = {"_classification": "variant", "candidate_case": CANDIDATE,
                    "evidence": {"root_cause": value, "mechanism": "same"}}
            apply_evidence_guard([item])
            self.assertEqual(item["_classification"], "ambiguous")

    def test_no_candidate_is_not_evidence_for_new_case(self):
        decision = dict(action="new_pattern", needs_human=False, reason="同样溢出，上限正常")
        self.assertTrue(decision_errors(decision, []))
        decision["independent_cause"] = "线程栈显示进程阻塞"
        self.assertTrue(decision_errors(decision, []))
        decision["distinguish"] = "检查监听上限和接收线程状态"
        self.assertFalse(decision_errors(decision, []))

    def test_ambiguity_is_not_an_action_or_a_request_to_ask(self):
        self.assertTrue(decision_errors(dict(action="ambiguous", reason="缺日志", needs_human=False), []))
        decision = dict(QUESTION, question="", needs_human=False)
        self.assertFalse(decision_errors(decision, []))
        state = assessment_for(decision)
        self.assertTrue(state["ambiguous"])
        self.assertEqual(state["proposed_novelty"], "postmortem_only")
        self.assertEqual(state["disposition"], "local_only")
        self.assertFalse(state["review_required"])

    def test_only_a_material_question_blocks_postmortem(self):
        self.assertTrue(decision_errors(dict(QUESTION, impact="  "), []))
        self.assertTrue(decision_errors(dict(QUESTION, increment=""), []))
        self.assertTrue(decision_errors(dict(QUESTION, question=[]), []))
        self.assertEqual(assessment_for(QUESTION, False)["disposition"], "deferred")

    def test_no_answer_cannot_create_a_recommendation(self):
        doc = example()
        doc["assessment"] = assessment_for(dict(
            action=None, needs_human=True, question="有没有当次线程栈？", missing_evidence="线程栈",
            impact="能区分阻塞和上限过低", reason="只有超时记录"))
        with self.assertRaises(AnswerError):
            apply_answer(doc, "accept", None, "owner", "同意", expected_id=doc["assessment_id"])

    def test_skip_is_not_submittable_and_is_not_missing_evidence(self):
        decision = dict(action="skip", reason="翻译未增加检索线索", needs_human=False)
        self.assertFalse(decision_errors(decision, []))
        self.assertTrue(decision_errors(dict(decision, missing_evidence="缺日志"), []))
        self.assertTrue(decision_errors(dict(decision, candidate_case=CANDIDATE), [CANDIDATE]))
        self.assertEqual(assessment_for(decision)["disposition"], "skipped")
        self.assertFalse(assessment_action({"assessment": assessment_for(decision)}))
        with self.assertRaises(ValueError):
            plan_pr_batches([{"action": "skip"}])
        local = [{"action": "postmortem_only"}, {"action": "covered"}]
        self.assertEqual(plan_pr_batches(local), [])
        case = {"action": "variant", "draft": "case"}
        self.assertEqual(plan_pr_batches(local + [case]), [[case]])

    def test_only_standalone_software_postmortems_get_an_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox = Path(tmp)
            for name in ("README.md", "_template.md", "fault.entry.yaml", "fault-postmortem.md",
                         "a.case.yaml", "a.md", "b.md"):
                (inbox / name).write_text("# 现场", encoding="utf-8")
            if sys.platform == "win32":
                for name in ("Card.entry.yaml", "card-postmortem.md", "Board.entry.yaml", "board.md"):
                    (inbox / name).write_text("# 设备告警", encoding="utf-8")
            self.assertEqual([(d.key, d.layout) for d in find_drafts(inbox)],
                             [("a", "flat"), ("b", "markdown")])

    def test_question_names_the_target_without_asking_for_a_case_id(self):
        text = question_text(dict(title="超时", candidate_title="监听队列上限过低",
                                  proposed_novelty="variant", candidate_case=CANDIDATE,
                                  question=QUESTION["question"]))
        self.assertIn("建议更新已有案例《监听队列上限过低》", text)
        self.assertNotIn(CANDIDATE, text)

    def test_demo_exercises_real_answer_paths(self):
        for reply, action in [("accept", "postmortem_only"), ("same", "variant"),
                              ("different", "new_pattern"), ("wait", None)]:
            with self.subTest(reply=reply):
                doc = example()
                self.assertFalse(assessment_action(doc))
                result = respond(doc, reply)
                self.assertEqual(result["proposed_novelty"], action)
                expected = {"accept": "local_only", "wait": "deferred"}.get(reply, "ready")
                self.assertEqual(result["disposition"], expected)
                self.assertEqual(result["question"], "")
                self.assertEqual(doc["promotion_gate"]["allowed"], expected == "ready")
