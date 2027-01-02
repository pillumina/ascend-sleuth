"""eval/bench/examples/llm_proxy.py：允许清单从上游 base URL 派生；CONNECT / 绝对 URI / 清单外路径回 403 不转发；
请求日志每行 `METHOD path -> status`（拒转带 `refused`）；runner.parse_proxy_log 的汇总口径。

反代进程用本地假上游（127.0.0.1 随机端口），不出外网，三个平台都能跑。
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import runner  # noqa: E402

LLM_PROXY = ROOT / "eval" / "bench" / "examples" / "llm_proxy.py"
_spec = importlib.util.spec_from_file_location("llm_proxy_under_test", LLM_PROXY)
llm_proxy = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(llm_proxy)

PREFIX = "/api/coding/paas/v4"


class _FakeUpstream(BaseHTTPRequestHandler):
    """本地假上游：记录收到的请求（方法、路径、体），任何方法都回 200 JSON。"""

    records: list[dict[str, object]] = []
    records_lock = threading.Lock()

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        with _FakeUpstream.records_lock:
            _FakeUpstream.records.append({"method": self.command, "path": self.path, "body": body.decode("utf-8", errors="replace")})
        payload = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _handle  # noqa: N802

    def log_message(self, *args: object) -> None:  # noqa: A003
        return


class AllowlistDerivationTest(unittest.TestCase):
    """派生清单只认上游 base URL 前缀下的三条「方法 + 路径」。"""

    def test_base_url_splits_into_scheme_host_port_prefix(self) -> None:
        up = llm_proxy.parse_upstream("https://open.bigmodel.cn/api/coding/paas/v4")
        self.assertEqual((up.scheme, up.host, up.port, up.prefix), ("https", "open.bigmodel.cn", 443, PREFIX))
        local = llm_proxy.parse_upstream(f"http://127.0.0.1:8080{PREFIX}/")  # 尾部斜杠去掉
        self.assertEqual((local.scheme, local.port, local.prefix), ("http", 8080, PREFIX))
        self.assertEqual(llm_proxy.parse_upstream("http://h").port, 80)  # 明文缺省 80
        for bad in ("open.bigmodel.cn/api", "ftp://h/x", "https://h/x?y=1"):
            with self.assertRaises(ValueError, msg=bad):
                llm_proxy.parse_upstream(bad)

    def test_only_chat_completions_responses_models_with_matching_method(self) -> None:
        ok = llm_proxy.allowed_methods
        self.assertTrue(ok("POST", f"{PREFIX}/chat/completions", PREFIX))
        self.assertTrue(ok("POST", f"{PREFIX}/chat/completions?x=1", PREFIX))  # 查询串不参与匹配
        self.assertTrue(ok("POST", f"{PREFIX}/responses", PREFIX))
        self.assertTrue(ok("GET", f"{PREFIX}/models", PREFIX))
        for method, path in (
            ("GET", f"{PREFIX}/chat/completions"),
            ("PUT", f"{PREFIX}/chat/completions"),
            ("POST", f"{PREFIX}/models"),
            ("POST", "/v1/chat/completions"),  # 别的前缀
            ("POST", f"{PREFIX}/other"),
            ("POST", f"{PREFIX}/chat/completions/"),  # 尾部多一个斜杠
            ("POST", PREFIX),
            ("POST", "/"),
        ):
            self.assertFalse(ok(method, path, PREFIX), f"{method} {path}")


class ProxyEndToEndTest(unittest.TestCase):
    """真反代进程 + 本地假上游：清单内转发并记日志，清单外 403 且不碰上游。"""

    def setUp(self) -> None:
        _FakeUpstream.records = []
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), _FakeUpstream)
        threading.Thread(target=self.upstream.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tmp = Path(self.tmp.name)
        self.portfile = tmp / "proxy.port"
        self.request_log = tmp / "proxy.log"
        self.request_log.write_text("", encoding="utf-8")
        self.stderr_path = tmp / "proxy.stderr"
        self.stderr_log = open(self.stderr_path, "w", encoding="utf-8")  # noqa: SIM115 - 子进程持有句柄，finally 关
        base = f"http://127.0.0.1:{self.upstream.server_address[1]}{PREFIX}"
        self.proxy = subprocess.Popen(
            [sys.executable, str(LLM_PROXY), str(self.portfile), base, str(self.request_log)],
            stdout=self.stderr_log, stderr=self.stderr_log, env={**_proxy_env()},
        )
        self.addCleanup(self._stop)
        for _ in range(200):
            if self.portfile.exists() and self.portfile.read_text(encoding="utf-8").strip():
                break
            if self.proxy.poll() is not None:
                self.fail("llm_proxy exited early: " + self.stderr_path.read_text(encoding="utf-8"))
            time.sleep(0.05)
        self.port = int(self.portfile.read_text(encoding="utf-8").strip())

    def _stop(self) -> None:
        self.proxy.terminate()
        self.proxy.wait(timeout=10)
        self.stderr_log.close()
        self.upstream.shutdown()
        self.upstream.server_close()

    def _request(self, method: str, path: str, *, body: bytes | None = None) -> http.client.HTTPResponse:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp

    def _log_lines(self) -> list[str]:
        return [ln for ln in self.request_log.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def test_allowed_paths_forwarded_and_logged_without_secrets(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(
            "POST", f"{PREFIX}/chat/completions?x=1", body=b'{"model":"m"}',
            headers={"Authorization": "Bearer sk-proxy-test-secret", "Content-Type": "application/json", "Host": "api.github.com"},
        )
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertIn(b"ok", resp.read())
        conn.close()
        self.assertEqual(self._request("GET", f"{PREFIX}/models").status, 200)
        self.assertEqual(self._request("POST", f"{PREFIX}/responses", body=b"{}").status, 200)
        self.assertEqual([r["path"] for r in _FakeUpstream.records], [f"{PREFIX}/chat/completions?x=1", f"{PREFIX}/models", f"{PREFIX}/responses"])
        self.assertEqual(_FakeUpstream.records[0]["body"], '{"model":"m"}')  # 请求体原样到上游
        lines = self._log_lines()
        self.assertEqual(
            lines,
            [
                f"POST {PREFIX}/chat/completions -> 200",
                f"GET {PREFIX}/models -> 200",
                f"POST {PREFIX}/responses -> 200",
            ],
        )
        self.assertEqual(
            runner.parse_proxy_log("\n".join(lines)),
            {"total": 3, "by_path": {f"POST {PREFIX}/chat/completions": 1, f"GET {PREFIX}/models": 1, f"POST {PREFIX}/responses": 1}, "other": []},
        )
        self.stderr_log.flush()
        everything = self.request_log.read_text(encoding="utf-8") + self.stderr_path.read_text(encoding="utf-8")
        self.assertNotIn("sk-proxy-test-secret", everything)  # 不记 Authorization
        self.assertNotIn('"model":"m"', everything)  # 不记请求体
        self.assertNotIn("x=1", everything)  # 查询串也不记
        self.assertIn("listening on 127.0.0.1", self.stderr_path.read_text(encoding="utf-8"))

    def test_connect_absolute_uri_and_other_paths_get_403_without_forwarding(self) -> None:
        self.assertEqual(self._request("CONNECT", "api.github.com:443").status, 403)
        self.assertEqual(self._request("GET", "http://evil.example/x").status, 403)
        self.assertEqual(self._request("GET", "https://evil.example" + PREFIX + "/chat/completions").status, 403)
        self.assertEqual(self._request("GET", f"{PREFIX}/other").status, 403)
        self.assertEqual(self._request("PUT", f"{PREFIX}/chat/completions", body=b"{}").status, 403)
        self.assertEqual(self._request("POST", "/v1/chat/completions", body=b"{}").status, 403)
        self.assertEqual(self._request("GET", f"{PREFIX}/chat/completions").status, 403)  # 方法不对
        self.assertEqual(_FakeUpstream.records, [], "清单外请求一个都不该到上游")
        lines = self._log_lines()
        self.assertEqual(
            lines,
            [
                "CONNECT api.github.com:443 -> 403 refused",
                "GET http://evil.example/x -> 403 refused",
                f"GET https://evil.example{PREFIX}/chat/completions -> 403 refused",
                f"GET {PREFIX}/other -> 403 refused",
                f"PUT {PREFIX}/chat/completions -> 403 refused",
                "POST /v1/chat/completions -> 403 refused",
                f"GET {PREFIX}/chat/completions -> 403 refused",
            ],
        )
        summary = runner.parse_proxy_log("\n".join(lines))
        self.assertEqual(summary["total"], 7)
        self.assertEqual(summary["by_path"], {})
        self.assertEqual(summary["other"], lines)

    def test_upstream_failure_is_forwarded_as_502_not_refused(self) -> None:
        """上游挂了：清单内请求回 502 并记日志，但它是「转发了、上游失败」，不算反代拒转。"""
        self.upstream.shutdown()
        self.upstream.server_close()
        self.assertEqual(self._request("POST", f"{PREFIX}/chat/completions", body=b"{}").status, 502)
        lines = self._log_lines()
        self.assertEqual(lines, [f"POST {PREFIX}/chat/completions -> 502"])
        summary = runner.parse_proxy_log("\n".join(lines))
        self.assertEqual(summary, {"total": 1, "by_path": {f"POST {PREFIX}/chat/completions": 1}, "other": []})

    def test_bad_upstream_url_exits_2(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(LLM_PROXY), str(self.portfile), "open.bigmodel.cn/api"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=30, env=_proxy_env(),
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("http or https", proc.stderr)


def _proxy_env() -> dict[str, str]:
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


class ProxyLogParseTest(unittest.TestCase):
    """runner.parse_proxy_log：汇总 total / by_path / other；缺失与坏行按失败关闭给 error。"""

    def test_summarizes_forwarded_and_refused_lines(self) -> None:
        text = "\n".join(
            [
                f"POST {PREFIX}/chat/completions -> 200",
                f"POST {PREFIX}/chat/completions -> 403",  # 上游 403：转发了，不是拒转
                f"GET {PREFIX}/models -> 502",
                "",
                "CONNECT api.github.com:443 -> 403 refused",
                "GET http://evil.example/x -> 403 refused",
            ]
        )
        self.assertEqual(
            runner.parse_proxy_log(text),
            {
                "total": 5,
                "by_path": {f"POST {PREFIX}/chat/completions": 2, f"GET {PREFIX}/models": 1},
                "other": ["CONNECT api.github.com:443 -> 403 refused", "GET http://evil.example/x -> 403 refused"],
            },
        )
        self.assertEqual(runner.parse_proxy_log(""), {"total": 0, "by_path": {}, "other": []})

    def test_missing_or_unparseable_log_is_error(self) -> None:
        self.assertEqual(runner.parse_proxy_log(None), {"error": "missing"})
        for bad in ("[proxy] listening on 127.0.0.1:1", "POST /x -> abc", "post /x -> 200", "POST /x -> 200 extra", "POST  -> 200"):
            self.assertEqual(runner.parse_proxy_log(bad), {"error": "unparseable", "line": bad}, msg=bad)
        # 一行坏就整体判坏：不猜哪行可信。
        mixed = f"POST {PREFIX}/chat/completions -> 200\ngarbage\n"
        self.assertEqual(runner.parse_proxy_log(mixed), {"error": "unparseable", "line": "garbage"})


if __name__ == "__main__":
    unittest.main()
