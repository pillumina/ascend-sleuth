"""读端契约：诊断统计只读 feedback 事件流，不读顶层 `feedback.outcome`。

顶层 `feedback` 是给人与面板的汇总快照，写侧与事件流双写（#843 条款 1）。读端若
两处都读，手改顶层就会造出第二事实源——这里把「只改顶层不影响统计」钉成用例。
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from metrics import compute as mc  # noqa: E402

BY_CASE = {"CASE-A": ("inference/vllm-ascend", "interrupt", 0.3)}

RESOLVED_TRACE = [
    {"action": "triage", "routed": ["inference/vllm-ascend"], "category": "interrupt"},
    {"action": "hit", "case": "CASE-A"},
    {"action": "feedback", "case": "CASE-A", "outcome": "resolved"},
]


def state(top_outcome=None):
    st = {"session_id": "s1", "status": "resolved", "trace": list(RESOLVED_TRACE)}
    if top_outcome is not None:
        st["feedback"] = {"case": "CASE-A", "outcome": top_outcome}
    return st


class PendingReadSideTest(unittest.TestCase):
    def _metrics(self, st):
        m, _detail = mc.compute_metrics([st], BY_CASE)
        return m

    def test_top_level_outcome_flip_does_not_change_stats(self):
        """事件流已回报 resolved：顶层手改成 pending，统计不动。"""
        baseline = self._metrics(state())
        flipped = self._metrics(state(top_outcome="pending"))
        self.assertEqual(baseline, flipped)
        self.assertEqual(baseline["feedback_capture"],
                         {"resolved": 1, "not_resolved": 0, "partial": 0})
        self.assertEqual(baseline["pending_hit_sessions"], 0)
        self.assertEqual(baseline["misdiagnosis_rate"], {"ok": 0, "total": 1})

    def test_pending_in_events_counts_regardless_of_top_level(self):
        """事件流的 pending 才是反馈债：顶层写成 resolved 也照算。"""
        st = {"session_id": "s1", "status": "resolved",
              "feedback": {"case": "CASE-A", "outcome": "resolved"},
              "updated_at": "2026-12-01T10:00:00+08:00",
              "trace": [
                  {"action": "triage", "routed": ["inference/vllm-ascend"], "category": "interrupt"},
                  {"action": "hit", "case": "CASE-A"},
                  {"action": "feedback", "case": "CASE-A", "outcome": "pending",
                   "source": "panel-retract"},
              ]}
        m = self._metrics(st)
        self.assertEqual(m["pending_hit_sessions"], 1)
        self.assertEqual(m["unreported_hits"], 1)
        self.assertIsNone(m["misdiagnosis_rate"])

    def test_top_level_pending_only_hit_counts_as_unreported_not_pending(self):
        """给 fix 时只写了顶层 pending、没有 feedback 事件的单：进 unreported_hits，不进反馈债。

        反馈债的入口是事件（撤销回报、或给 fix 时显式追加 pending 事件）；只手写顶层
        不构成事件，读端不认。
        """
        st = {"session_id": "s1", "status": "resolved",
              "feedback": {"case": "CASE-A", "outcome": "pending"},
              "trace": [
                  {"action": "triage", "routed": ["inference/vllm-ascend"], "category": "interrupt"},
                  {"action": "hit", "case": "CASE-A"},
              ]}
        m = self._metrics(st)
        self.assertEqual(m["pending_hit_sessions"], 0)
        self.assertEqual(m["unreported_hits"], 1)


if __name__ == "__main__":
    unittest.main()
