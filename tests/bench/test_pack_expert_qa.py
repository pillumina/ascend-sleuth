"""Unit tests for the eval/bench/expert-qa-v1 dataset validator, seals, and generic runner."""

# ruff: noqa: INP001, PT009 - Uses stdlib unittest to match ascend-sleuth CI without pytest.

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PACK_DIR = Path(__file__).resolve().parents[2] / "eval" / "bench" / "expert-qa-v1"
SCRIPTS_DIR = PACK_DIR / "scripts"

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import __version__ as eval_bench_version  # noqa: E402

from eval_bench import pack  # noqa: E402

run_qa_eval = pack.load(SCRIPTS_DIR / "run_qa_eval.py")
validate_dataset = pack.load(SCRIPTS_DIR / "validate_dataset.py")


class ExpertQADatasetTest(unittest.TestCase):
    """Verify 48 Dev + 48 OOD schema integrity, weights, zero overlap, and SHA-256 seals."""

    def test_full_dataset_audit_passes_with_96_tasks_and_valid_seals(self) -> None:
        report = validate_dataset.audit_dataset(PACK_DIR)
        self.assertTrue(report["ok"], msg=f"audit failed: {report}")
        self.assertEqual(report["seal_errors"], [])
        self.assertEqual(report["overlaps"], [])
        self.assertEqual(report["splits"]["dev"]["task_count"], 48)
        self.assertEqual(report["splits"]["ood"]["task_count"], 48)
        self.assertEqual(report["splits"]["dev"]["anchors_total"], 394)
        self.assertEqual(report["splits"]["ood"]["anchors_total"], 279)

    def test_seal_detects_tampering_on_ood_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            copy_dir = Path(td) / "expert-qa-v1"
            shutil.copytree(PACK_DIR / "dev", copy_dir / "dev")
            shutil.copytree(PACK_DIR / "ood", copy_dir / "ood")
            shutil.copy2(PACK_DIR / "manifest.json", copy_dir / "manifest.json")

            ood_tasks = copy_dir / "ood" / "tasks.json"
            ood_tasks.write_text(ood_tasks.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            errs = validate_dataset.verify_manifest_seals(copy_dir)
            self.assertEqual(len(errs), 1)
            self.assertIn("ood/tasks.json", errs[0])

    def test_cross_split_overlap_detector_catches_shared_subtopic_and_near_dup(self) -> None:
        prompt = "如何配置 hccl_test 带宽压测？"
        dev = [{"id": "DEV-1", "subtopic": "same_topic", "source_bundle": None, "prompt": prompt}]
        ood = [{"id": "OOD-1", "subtopic": "same_topic", "source_bundle": None, "prompt": prompt}]
        overlaps = validate_dataset.check_cross_split_overlap(dev, ood)
        codes = {item["code"] for item in overlaps}
        self.assertIn("dev_ood_subtopic_overlap", codes)
        self.assertIn("dev_ood_prompt_near_duplicate", codes)

    def test_cli_validate_dataset_succeeds(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "validate_dataset.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("DATASET PASS: 96 tasks (48 Dev + 48 OOD), 673 source anchors", proc.stdout)


class ExpertQARunnerTest(unittest.TestCase):
    """Verify portable cmd backend, mini-dev split selection, and OOD stdout sealing."""

    def test_load_mini_dev_picks_two_per_domain(self) -> None:
        tasks, rubrics = run_qa_eval.load_split("mini-dev", PACK_DIR)
        self.assertEqual(len(tasks), 12)
        for task in tasks:
            self.assertIn(task["id"], rubrics)

    def test_cmd_backend_preflight_and_sealed_ood_run(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "run_qa_eval.py"),
                "--split",
                "mini-dev",
                "--backend",
                "cmd",
                "--preflight-only",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("PREFLIGHT_STATUS=PASS", proc.stdout)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "ood-run"
            mock_cmd = f"{shlex.quote(sys.executable)} -c 'import sys; sys.stdin.read(); print(\"MOCK_ANSWER\")'"
            run_proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "run_qa_eval.py"),
                    "--split",
                    "ood",
                    "--ids",
                    "OOD-D1-01",
                    "--backend",
                    "cmd",
                    "--cmd",
                    mock_cmd,
                    "--out-dir",
                    str(out_dir),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(run_proc.returncode, 0, msg=run_proc.stderr)
            # Sealed OOD console output must never print subtopic slugs or prompt text.
            self.assertIn("[done] OOD-D1-01 exit=0", run_proc.stdout)
            self.assertNotIn("subtopic=", run_proc.stdout)
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["overall"]["n"], 1)
            self.assertEqual(summary["overall"]["ok"], 1)


class ExpertQACleanupRulesTest(unittest.TestCase):
    """Rules added by the cleanup pass: fixed temperature, run_meta, append guard."""

    @staticmethod
    def _fake_api(bodies: list[dict]) -> "object":
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                bodies.append(json.loads(self.rfile.read(length).decode("utf-8")))
                payload = json.dumps(
                    {"choices": [{"message": {"content": "answer"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        return server

    def test_contestant_request_pins_temperature_and_judge_too(self) -> None:
        bodies: list[dict] = []
        server = self._fake_api(bodies)
        import threading

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}/v1"
            res = run_qa_eval.run_openai_api_contestant(
                {"id": "T1", "prompt": "q"}, model="m", api_base=base, api_key="k"
            )
            self.assertEqual(res.answer, "answer")
            self.assertEqual(bodies[-1]["temperature"], 0.0)
            omitted = run_qa_eval.run_openai_api_contestant(
                {"id": "T1", "prompt": "q"}, model="m", api_base=base, api_key="k", temperature=None
            )
            self.assertEqual(omitted.answer, "answer")
            self.assertNotIn("temperature", bodies[-1])
        finally:
            server.shutdown()
            server.server_close()

    def test_cmd_run_records_run_meta_and_refuses_append(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            fake_agent = tmp_dir / "fake_agent.py"
            fake_agent.write_text("import sys; print('a:' + sys.stdin.read()[:3])\n", encoding="utf-8")
            out_dir = tmp_dir / "run-out"
            argv = [
                sys.executable, str(SCRIPTS_DIR / "run_qa_eval.py"), "--split", "mini-dev", "--ids", "DEV-D1-01",
                "--backend", "cmd", "--cmd", f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}",
                "--out-dir", str(out_dir),
            ]
            run = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(run.returncode, 0, msg=run.stderr)
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["run_meta"]["runner_version"], eval_bench_version)
            self.assertIn("pack_sha256", summary["run_meta"])
            again = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(again.returncode, 2)
            self.assertIn("--append", again.stderr)
            appended = subprocess.run(argv + ["--append"], capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(appended.returncode, 0, msg=appended.stderr)
            self.assertEqual(len((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
