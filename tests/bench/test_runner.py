"""eval_bench.runner：采样参数、子进程契约、运行目录拒绝追加、run_meta。"""

import json
import os
import tempfile
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import runner


class RunnerTest(unittest.TestCase):
    def test_sampling_params_omit_none(self):
        self.assertEqual(runner.sampling_params(), {"temperature": 0.0})
        self.assertEqual(runner.sampling_params(None, 7), {"seed": 7})
        self.assertEqual(runner.sampling_params(None, None), {})
        self.assertEqual(runner.RUNNER_VERSION, __import__("eval_bench").__version__)

    def test_cmd_contestant_env_trace_cwd_and_exit_code(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agent = root / "agent.py"
            agent.write_text(
                "import os, sys\n"
                "print(os.environ['EVAL_CASE_ID'], os.environ['EVAL_TRACE'], os.getcwd())\n"
                "print(sys.stdin.read().upper())\n",
                encoding="utf-8",
            )
            work = root / "case-1"
            res = runner.cmd_contestant(
                "hello", cmd=f"{__import__('sys').executable} {agent}", env_extra={"EVAL_CASE_ID": "case-abc"},
                cwd=work, trace_path=work / "traces" / "t.yaml",
            )
            self.assertEqual(res.exit_code, 0)
            lines = res.answer.splitlines()
            case_id, trace, cwd = lines[0].split(" ")
            self.assertEqual(case_id, "case-abc")
            self.assertEqual(trace, str(work / "traces" / "t.yaml"))
            self.assertTrue(os.path.samefile(cwd, work), f"{cwd} vs {work}")
            self.assertEqual(lines[1], "HELLO")
            self.assertTrue((work / "traces").is_dir())
            bad = runner.cmd_contestant("x", cmd=f"{__import__('sys').executable} -c 'import sys; sys.stderr.write(\"boom\"); sys.exit(3)'")
            self.assertEqual(bad.exit_code, 3)
            self.assertEqual(bad.error, "boom")
            missing = runner.cmd_contestant("x", cmd="definitely-not-a-binary-xyz")
            self.assertEqual(missing.exit_code, 1)
            self.assertTrue(missing.error)

    def test_open_run_dir_refuses_append_unless_asked(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run = runner.open_run_dir(root, "run-1")
            runner.write_jsonl(run / "results.jsonl", [{"id": 1}])
            with self.assertRaises(SystemExit) as ctx:
                runner.open_run_dir(root, "run-1")
            self.assertEqual(ctx.exception.code, 2)
            again = runner.open_run_dir(root, "run-1", append=True)
            self.assertEqual(again, run)
            empty = runner.open_run_dir(root, "run-2")
            (empty / "results.jsonl").write_text("", encoding="utf-8")
            self.assertEqual(runner.open_run_dir(root, "run-2"), empty)  # empty file is fine

    def test_run_meta_hash_is_stable_for_same_content(self):
        meta = {"runner_version": runner.RUNNER_VERSION, "temperature": 0.0}
        self.assertEqual(runner.meta_sha256(meta), runner.meta_sha256(dict(meta)))
        self.assertNotEqual(runner.meta_sha256(meta), runner.meta_sha256({**meta, "temperature": 1.0}))
        self.assertIsNone(runner.git_head(Path("/definitely/not/here")))


if __name__ == "__main__":
    unittest.main()
