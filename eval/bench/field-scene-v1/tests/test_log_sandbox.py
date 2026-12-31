#!/usr/bin/env python3
"""只读日志沙箱测试：只读权限、读取审计、路径越界拒绝与引用回验。"""

from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import log_sandbox  # noqa: E402
import score_field_scene  # noqa: E402
import state_machine  # noqa: E402


class TestLogSandbox(unittest.TestCase):
    def test_sandbox_stages_read_only_and_audits_reads(self) -> None:
        sample = state_machine.load_sample(state_machine.PACK_DIR / "samples" / "vllm-ascend-1038-lognoise.yaml")
        sandbox = log_sandbox.ReadOnlyLogSandbox(sample, state_machine.PACK_DIR)
        try:
            files = sandbox.list_files()
            self.assertGreaterEqual(len(files), 3)
            hits = sandbox.search("507035")
            self.assertTrue(hits)
            hit = hits[0]
            line = sandbox.read_lines(hit["file"], hit["line"], hit["line"])
            self.assertEqual(line, [hit["text"]])
            if os.name != "nt":
                staged = sandbox._resolve(hit["file"])
                self.assertEqual(stat.S_IMODE(staged.stat().st_mode) & 0o222, 0)
            big = sandbox._resolve(files[0])
            text = sandbox.read_whole_file(files[0])
            self.assertIn("\n", text)
            stats = sandbox.snapshot_stats()
            self.assertGreaterEqual(stats["tool_calls"], 2)
            self.assertGreater(stats["bytes_read"], 0)
            if big.stat().st_size >= log_sandbox.WHOLE_READ_MIN_BYTES:
                self.assertIn(files[0], stats["whole_file_reads"])

            # 引用校验以沙箱为根目录，日志行真实存在且逐字一致
            result = state_machine.compliant_result(sample)
            for cit in result["final"]["citations"]:
                cit["quote"] = sandbox.read_lines(cit["file"], cit["line"], cit["line"])[0]
            scored = score_field_scene.score_result(
                sample, result, pack_dir=state_machine.PACK_DIR, evidence_root=sandbox.root
            )
            self.assertTrue(scored["passed"], scored["vetoes"])

            with self.assertRaises(log_sandbox.SandboxError):
                sandbox.read_lines("../manifest.json", 1, 1)
        finally:
            root = sandbox.root
            sandbox.cleanup()
        self.assertFalse(root.exists())

    def test_sandbox_requires_declared_simulated_log_files(self) -> None:
        sample = {"id": "synthetic-no-simulated-logs", "simulated_logs": {"files": []}}
        with self.assertRaises(log_sandbox.SandboxError):
            log_sandbox.ReadOnlyLogSandbox(sample, state_machine.PACK_DIR)


if __name__ == "__main__":
    unittest.main()
