"""环境快照脚本的口径回归测试。

钉四件事：npu-smi 两种版本的解析、docker inspect 输出的拆字段（Binds 里含空格）、
漂移比对只报会改变诊断前提的字段、以及 dry-run 一条命令都不发出去。
采集层用替换后的命令执行函数喂样本输出，不连网络、不调子进程。
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import env_snapshot as ES  # noqa: E402

NPU_SMI_24X = """\
+------------------------------------------------------------------------------------------------+
| npu-smi 23.0.3                   Version: 23.0.3                                               |
+-------------------------------+-----------------+----------------------------------------------+
| NPU     Name                  | Health          | Power(W)     Temp(C)           Hugepages-Usage(page)|
+===============================+=================+==============================================+
| 0       Ascend910B            | OK              | 204.0        43                0    / 0      |
+===============================+=================+==============================================+
| 0                            | 0000:81:00.0    | 0            984 / 65536      0            |
+-------------------------------+-----------------+----------------------------------------------+
"""

NPU_SMI_310P = """\
| 2       310P3                 | OK              | NA           51                 13931 / 13931         |
| 0       0                     | 0000:01:00.0    | 0            29461/ 44278                            |
"""

NPU_SMI_24X_REAL = """\
| 0     910B2               | OK            | 96.4        37                0    / 0             |
| 0                         | 0000:C1:00.0  | 0           0    / 0          3397 / 65536         |
"""

NPU_SMI_26X = """\
+------------------------------------------------------------------------------------------------+
| npu-smi 26.0.1                   Version: 26.0.1                                               |
+-------------------------------+-----------------+----------------------------------------------+
| NPU     Name                  | Health          | Power(W)     Temp(C)                         |
+===============================+=================+==============================================+
| 0       Ascend910             | WARNING         | 204.0        43                              |
+===============================+=================+==============================================+
| 0     0                       | 0000:81:00.0    | 32           1000 / 32000      |
| 0     1                       | 0000:82:00.0    | 55           2000 / 32000      |
+-------------------------------+-----------------+----------------------------------------------+
| NPU     Chip     Process id   | Process name    | Process memory(MB)                          |
+===============================+=================+==============================================+
| 0       0       | 1774110         | VLLMWorker_PP   | 56684    | NA                        |
+-------------------------------+-----------------+----------------------------------------------+
"""


class FakeRun:
    """按命令内容回放样本输出，并记录每次调用。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, argv, *, timeout=60.0, stdin_text=None):
        command = argv[-1] if isinstance(argv, list) and argv else ""
        self.calls.append((command, stdin_text))
        text = str(command)
        if text == "hostname":
            return 0, "node-1\n", ""
        if text == "uname -r":
            return 0, "5.10.0\n", ""
        if "npu-smi info 2>/dev/null" in text:
            return 0, NPU_SMI_24X, ""
        if "-t board" in text:
            return 0, "Software version : 23.0.5\nFirmware version : 7.1\n", ""
        if "docker inspect" in text:
            return 0, (
                '"vllm-ascend:0.20.2" ["vllm","serve","/models/qwen"] 17179869184 "private" '
                'true "host" ["/data:/models:ro","/tmp/a b:/tmp/x"]\n'
            ), ""
        if "grep -E" in text and "ASCEND_TOOLKIT_HOME" in text:
            return 0, "ASCEND_TOOLKIT_HOME=/usr/local/Ascend/ascend-toolkit/latest\n", ""
        if "ls /usr/local/python" in text:
            return 0, "/usr/local/python3.10/bin/python3\n", ""
        if text.endswith("bin/python3 -"):
            return 0, "vllm 0.7.2\nvllm-ascend 0.20.2\ntorch 2.5.1\ntorch-npu 2.5.1\n", ""
        if text.endswith("sh -s"):
            return 0, "PID=4242\nASCEND_TOOLKIT_HOME=/usr/local/Ascend/ascend-toolkit/latest\n", ""
        return 0, "", ""


class NpuSmiParseTest(unittest.TestCase):
    def test_24x_single_chip(self):
        parsed = ES.parse_npu_smi_output(NPU_SMI_24X)
        self.assertEqual(parsed["npu_count"], 1)
        card = parsed["npus"][0]
        self.assertEqual(card["name"], "Ascend910B")
        self.assertEqual(card["health"], "OK")
        self.assertEqual(card["power_w"], 204.0)
        self.assertEqual(card["mem_used_mb"], 984)
        self.assertEqual(card["processes"], [])

    def test_26x_dual_chip_with_process_table(self):
        parsed = ES.parse_npu_smi_output(NPU_SMI_26X)
        self.assertEqual(parsed["npu_count"], 1)
        card = parsed["npus"][0]
        self.assertEqual(card["health"], "WARNING")
        self.assertEqual(card["temp_c"], 43.0)
        self.assertEqual(card["aicore_util"], 55)
        self.assertEqual(card["mem_used_mb"], 2000)
        self.assertEqual(card["mem_total_mb"], 32000)
        self.assertEqual(card["processes"][0]["pid"], 1774110)
        self.assertEqual(card["processes"][0]["name"], "VLLMWorker_PP")

    def test_310p_na_power_is_parsed(self):
        """25.x 310P 的 Power(W) 列是 NA；把它当非法会让有卡的机器解析成 0 卡。"""
        parsed = ES.parse_npu_smi_output(NPU_SMI_310P)
        self.assertEqual(parsed["npu_count"], 1)
        card = parsed["npus"][0]
        self.assertEqual(card["name"], "310P3")
        self.assertIsNone(card["power_w"])
        self.assertEqual(card["temp_c"], 51.0)

    def test_real_24x_capture_with_blank_chip_column(self):
        """24.x 单 chip 的 device 行第二列是空的；把它写成必选会把整张卡表解析成空。"""
        parsed = ES.parse_npu_smi_output(NPU_SMI_24X_REAL)
        self.assertEqual(parsed["npu_count"], 1)
        card = parsed["npus"][0]
        self.assertEqual(card["name"], "910B2")
        self.assertEqual(card["mem_used_mb"], 3397)
        self.assertEqual(card["mem_total_mb"], 65536)

    def test_unparsable_output_returns_empty_not_raise(self):
        parsed = ES.parse_npu_smi_output("some future format\nwith lines\n")
        self.assertEqual(parsed, {"npu_count": 0, "npus": []})


class InspectSplitTest(unittest.TestCase):
    def test_binds_with_spaces_stays_in_last_field(self):
        out = (
            '"img" ["vllm","serve"] 17179869184 "private" true "host" '
            '["/data:/models:ro","/tmp/a b:/tmp/x"]\n'
        )
        parts = ES._split_inspect(out)
        self.assertEqual(len(parts), 7)
        self.assertEqual(json.loads(parts[6]), ["/data:/models:ro", "/tmp/a b:/tmp/x"])


class DiffTest(unittest.TestCase):
    def _snap(self, **overrides):
        snap = {
            "action": "env-snapshot",
            "taken_at": "2026-11-30T10:00:00+0800",
            "mode": "local",
            "target": {"host": None, "user": "root", "port": 22, "container": "vllm"},
            "host": {
                "hostname": "node-1",
                "kernel": "5.10.0",
                "driver_version": "23.0.5",
                "npu": {"npu_count": 1, "npus": [{"id": 0, "temp_c": 43, "power_w": 204.0}]},
            },
            "container": {
                "image": "vllm-ascend:0.20.2",
                "shm_size": 17179869184,
                "packages": {"vllm": "0.7.2", "vllm-ascend": "0.20.2"},
                "runtime_env": {"ASCEND_TOOLKIT_HOME": "/usr/local/Ascend/ascend-toolkit/latest"},
                "vllm_process": {"pid": "4242", "custom_cann_libs_loaded": "3"},
            },
        }
        for path, value in overrides.items():
            node = snap
            parts = path.split(".")
            for part in parts[:-1]:
                node = node[part]
            node[parts[-1]] = value
        return snap

    def test_version_and_image_changes_are_reported(self):
        before = self._snap()
        after = self._snap()
        after["container"]["packages"]["vllm-ascend"] = "0.21.0"
        after["container"]["image"] = "vllm-ascend:0.21.0"
        drift = ES.diff_snapshots(before, after)
        fields = {c["field"]: c for c in drift["changes"]}
        self.assertEqual(fields["container.packages.vllm-ascend"]["after"], "0.21.0")
        self.assertEqual(fields["container.image"]["after"], "vllm-ascend:0.21.0")
        self.assertEqual(drift["field_count"], 2)

    def test_volatile_card_metrics_are_not_drift(self):
        before = self._snap()
        after = self._snap()
        after["host"]["npu"]["npus"][0]["temp_c"] = 71
        after["host"]["npu"]["npus"][0]["power_w"] = 180.0
        self.assertEqual(ES.diff_snapshots(before, after)["field_count"], 0)

    def test_malformed_packages_do_not_crash_diff(self):
        before = self._snap()
        after = self._snap()
        after["container"]["packages"] = ["vllm 0.7.2"]
        drift = ES.diff_snapshots(before, after)
        # 坏形状按空映射处理：只报字段缺失，不抛异常
        self.assertTrue(any(c["field"] == "container.packages.vllm" for c in drift["changes"]))

    def test_added_runtime_env_key_is_reported(self):
        before = self._snap()
        after = self._snap()
        after["container"]["runtime_env"]["ATB_HOME_PATH"] = "/usr/local/Ascend/atb"
        drift = ES.diff_snapshots(before, after)
        self.assertEqual(drift["changes"][0]["field"], "container.runtime_env.ATB_HOME_PATH")
        self.assertIsNone(drift["changes"][0]["before"])


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "snap.json"
        self._argv = sys.argv
        self.addCleanup(self._restore_argv)

    def _restore_argv(self):
        sys.argv = self._argv

    def test_local_collect_writes_snapshot_and_prints_compact_summary(self):
        fake = FakeRun()
        original = ES.run_command
        ES.run_command = fake
        try:
            buf = io.StringIO()
            sys.argv = ["env_snapshot.py", "--local", "--container", "vllm",
                        "--out", str(self.out)]
            with contextlib.redirect_stdout(buf):
                code = ES.main()
        finally:
            ES.run_command = original
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["version_matrix"]["vllm_ascend"], "0.20.2")
        self.assertEqual(payload["version_matrix"]["npu_count"], 1)
        self.assertEqual(Path(payload["snapshot_path"]), self.out)
        self.assertNotIn("snapshot", payload)
        written = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(written["container"]["vllm_process"]["pid"], "4242")
        self.assertEqual(written["container"]["binds"], ["/data:/models:ro", "/tmp/a b:/tmp/x"])

    def test_dry_run_sends_no_command_and_lists_plan(self):
        fake = FakeRun()
        original = ES.run_command
        ES.run_command = fake
        try:
            buf = io.StringIO()
            sys.argv = ["env_snapshot.py", "--local", "--container", "vllm", "--dry-run"]
            with contextlib.redirect_stdout(buf):
                code = ES.main()
        finally:
            ES.run_command = original
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(payload["status"], "dry-run")
        self.assertEqual(fake.calls, [])
        joined = "\n".join(payload["commands"])
        self.assertIn("npu-smi info", joined)
        self.assertIn("docker inspect", joined)

    def test_baseline_produces_drift(self):
        fake = FakeRun()
        original = ES.run_command
        ES.run_command = fake
        base = Path(self.tmp.name) / "before.json"
        try:
            sys.argv = ["env_snapshot.py", "--local", "--container", "vllm",
                        "--out", str(base)]
            with contextlib.redirect_stdout(io.StringIO()):
                ES.main()
            fake2 = FakeRun()
            ES.run_command = fake2
            buf = io.StringIO()
            sys.argv = ["env_snapshot.py", "--local", "--container", "vllm",
                        "--out", str(self.out), "--baseline", str(base)]
            with contextlib.redirect_stdout(buf):
                code = ES.main()
        finally:
            ES.run_command = original
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(payload["drift"]["field_count"], 0)

    def test_missing_npu_reports_partial_not_ready(self):
        class NoNpuRun(FakeRun):
            def __call__(self, argv, *, timeout=60.0, stdin_text=None):
                code, out, err = super().__call__(argv, timeout=timeout, stdin_text=stdin_text)
                if "npu-smi info 2>/dev/null" in str(argv[-1]):
                    return 0, "command not found\n", ""
                return code, out, err

        original = ES.run_command
        ES.run_command = NoNpuRun()
        try:
            buf = io.StringIO()
            sys.argv = ["env_snapshot.py", "--local", "--container", "vllm",
                        "--out", str(self.out)]
            with contextlib.redirect_stdout(buf):
                code = ES.main()
        finally:
            ES.run_command = original
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(code, ES.EXIT_FINDINGS)
        self.assertEqual(payload["status"], "partial")
        self.assertIn("npu", payload["missing"])
        self.assertFalse(payload["ok"])

    def test_container_exec_failure_reports_partial(self):
        class NoExecRun(FakeRun):
            def __call__(self, argv, *, timeout=60.0, stdin_text=None):
                if "docker exec" in str(argv[-1]):
                    return 127, "", "exec denied"
                return super().__call__(argv, timeout=timeout, stdin_text=stdin_text)

        original = ES.run_command
        ES.run_command = NoExecRun()
        try:
            buf = io.StringIO()
            sys.argv = ["env_snapshot.py", "--local", "--container", "vllm",
                        "--out", str(self.out)]
            with contextlib.redirect_stdout(buf):
                code = ES.main()
        finally:
            ES.run_command = original
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(code, ES.EXIT_FINDINGS)
        self.assertEqual(payload["status"], "partial")
        self.assertIn("container", payload["missing"])

    def test_bad_baseline_shape_is_a_usage_error(self):
        good = Path(self.tmp.name) / "good.json"
        bad = Path(self.tmp.name) / "bad.json"
        good.write_text(json.dumps({"action": "env-snapshot", "host": {}, "container": {}}),
                        encoding="utf-8")
        bad.write_text(json.dumps({"action": "env-snapshot", "host": {},
                                   "container": {"packages": ["vllm 0.7.2"]}}), encoding="utf-8")
        buf = io.StringIO()
        sys.argv = ["env_snapshot.py", "--baseline", str(bad), "--current", str(good)]
        with contextlib.redirect_stdout(buf):
            code = ES.main()
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(code, ES.EXIT_USAGE)
        self.assertFalse(payload["ok"])
        self.assertIn("container.packages 不是对象", payload["error"])

    def test_requires_a_mode(self):
        buf = io.StringIO()
        sys.argv = ["env_snapshot.py"]
        with contextlib.redirect_stdout(buf):
            code = ES.main()
        self.assertEqual(code, ES.EXIT_USAGE)
        self.assertEqual(json.loads(buf.getvalue().strip())["status"], "failed")


if __name__ == "__main__":
    unittest.main()
