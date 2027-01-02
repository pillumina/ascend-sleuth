#!/usr/bin/env python3
"""单源本地反向代理（只用标准库）：监听 127.0.0.1 的随机端口，只把允许清单内的请求转发到唯一上游。

给系统级沙箱里的被测对象用：沙箱只放行到本代理的网络，被测对象因此只能到达配置的那一个模型接口。
允许清单从上游 base URL 派生：只放行该前缀下的 POST …/chat/completions、POST …/responses 与 GET …/models。
CONNECT 隧道、带绝对 URI 的代理请求与清单外的「方法 + 路径」一律回 HTTP 403、不转发——反代是沙箱里唯一的
出站口，这类请求就是被测对象想绕开模型接口的证据，拒转行原样进请求日志。不读、不改、不记 Authorization；
不记请求体与查询串。流式响应按 read1 逐块转发，每个响应以 Connection: close 结尾。

用法：python3 llm_proxy.py <portfile> <upstream-base-url> [request-log]
  启动后把实际监听端口写进 <portfile>（一行一个十进制数），供 profile 与被测对象的配置文件引用。
  upstream-base-url 形如 https://open.bigmodel.cn/api/coding/paas/v4：端口 443 走 HTTPS，其他端口走明文
  HTTP（本机假上游测试用明文）。
  每个请求往 request-log 追加一行 `METHOD path -> status`，拒转的行末尾多一个 `refused`：
    POST /api/coding/paas/v4/chat/completions -> 200        放行并转发，上游回 200
    POST /api/coding/paas/v4/chat/completions -> 502        放行但上游失败
    CONNECT api.github.com:443 -> 403 refused               反代拒转
  没给 request-log 就写到 stderr。监听端口、上游错误等诊断信息只走 stderr，不混进请求日志。
"""

from __future__ import annotations

import http.client
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NamedTuple, TextIO
from urllib.parse import urlsplit

UPSTREAM_TIMEOUT_S = 900.0
# 允许清单：上游 base URL 前缀下只放行这三条「方法 + 路径」（pi-ai 的 OpenAI 兼容接口与 dsh 的模型发现）。
# 会话标题等辅助接口若实测另有路径，在这里显式登记。
ALLOWED_ENDPOINTS: dict[str, tuple[str, ...]] = {
    "chat/completions": ("POST",),
    "responses": ("POST",),
    "models": ("GET",),
}
_ABSOLUTE_URI_RE = re.compile(r"^https?://", re.IGNORECASE)
# 逐跳头由代理自己决定，不转发；Content-Length 由转发时的 body 决定。
HOP_BY_HOP = {
    "host",
    "connection",
    "content-length",
    "transfer-encoding",
    "accept-encoding",
    "proxy-connection",
    "keep-alive",
}
# 响应里同样不回传的头：长度与编码由本代理重新决定。
RESPONSE_SKIP = {"transfer-encoding", "content-length", "connection", "content-encoding", "keep-alive"}


class Upstream(NamedTuple):
    """上游 base URL 拆开的四段；`base` 拼回完整 URL，只用于诊断输出。"""

    scheme: str
    host: str
    port: int
    prefix: str

    @property
    def base(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}{self.prefix}"


def parse_upstream(base_url: str) -> Upstream:
    """把上游 base URL 拆成 scheme / host / port / 路径前缀；端口缺省按 scheme 取 443 或 80，前缀去掉尾部 `/`。

    只接受 http / https 且带主机名、不带查询串与片段的 URL，否则抛 ValueError。
    """
    parts = urlsplit(base_url.strip())
    if parts.scheme not in ("http", "https"):
        raise ValueError(f"upstream base URL must be http or https, got {base_url!r}")
    if not parts.hostname:
        raise ValueError(f"upstream base URL has no host: {base_url!r}")
    if parts.query or parts.fragment:
        raise ValueError(f"upstream base URL must not carry a query string or fragment: {base_url!r}")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return Upstream(scheme=parts.scheme, host=parts.hostname, port=port, prefix=parts.path.rstrip("/"))


def allowed_methods(method: str, path: str, prefix: str) -> bool:
    """请求是否在派生清单内：方法与去掉查询串的路径精确匹配 `<prefix>/chat/completions`（POST）、
    `<prefix>/responses`（POST）、`<prefix>/models`（GET）之一。其他方法、其他路径、尾部多一个斜杠都不放行。"""
    bare = path.split("?", 1)[0]
    return any(bare == f"{prefix}/{suffix}" and method in methods for suffix, methods in ALLOWED_ENDPOINTS.items())


_request_log: TextIO | None = None  # serve() 按 argv 设定；None 时请求行写 stderr
_request_log_lock = threading.Lock()


def _log_request(method: str, path: str, status: int, *, refused: bool = False) -> None:
    line = f"{method} {path} -> {status}{' refused' if refused else ''}"
    with _request_log_lock:
        if _request_log is not None:
            _request_log.write(line + "\n")
            _request_log.flush()
        else:
            print(line, file=sys.stderr, flush=True)


class Relay(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    upstream = Upstream("https", "localhost", 443, "")

    def log_message(self, fmt: str, *args: object) -> None:  # noqa: A003 - 关闭默认访问日志，避免把查询串写出去
        return

    def _read_body(self) -> bytes | None:
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            out = bytearray()
            while True:
                line = self.rfile.readline().strip()
                size = int(line.split(b";")[0] or b"0", 16)
                if size == 0:
                    self.rfile.readline()
                    return bytes(out)
                out += self.rfile.read(size)
                self.rfile.readline()
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else None

    def _open_upstream(self) -> http.client.HTTPConnection:
        if self.upstream.scheme == "https":
            return http.client.HTTPSConnection(self.upstream.host, self.upstream.port, timeout=UPSTREAM_TIMEOUT_S)
        return http.client.HTTPConnection(self.upstream.host, self.upstream.port, timeout=UPSTREAM_TIMEOUT_S)

    def _refuse(self, why: str) -> None:
        """清单外的请求：记一行拒转日志、回 403、不碰上游。"""
        _log_request(self.command, self.path.split("?", 1)[0], 403, refused=True)
        print(f"[proxy] refused {self.command} {self.path.split('?', 1)[0]} ({why})", file=sys.stderr, flush=True)
        self.send_error(403, why)
        self.close_connection = True

    def _relay(self) -> None:
        t0 = time.monotonic()
        path_for_log = self.path.split("?", 1)[0]
        if _ABSOLUTE_URI_RE.match(self.path):
            self._refuse("absolute URI not allowed")
            return
        if not allowed_methods(self.command, self.path, self.upstream.prefix):
            self._refuse("method + path not in allowlist")
            return
        body = self._read_body()
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
        headers["Host"] = self.upstream.host
        headers["Accept-Encoding"] = "identity"
        headers["Connection"] = "close"
        try:
            conn = self._open_upstream()
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            self.send_response(resp.status)
            for key, value in resp.getheaders():
                if key.lower() in RESPONSE_SKIP:
                    continue
                self.send_header(key, value)
            self.send_header("Connection", "close")
            self.end_headers()
            total = 0
            while True:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                total += len(chunk)
                self.wfile.write(chunk)
                self.wfile.flush()
            self.close_connection = True
            _log_request(self.command, path_for_log, resp.status)
            print(
                f"[proxy] {self.command} {path_for_log} -> {resp.status} {total}B {time.monotonic() - t0:.1f}s",
                file=sys.stderr,
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001 - 上游任何失败都只回 502，不让代理线程退出
            print(
                f"[proxy] ERROR {self.command} {path_for_log} {type(exc).__name__}: {str(exc)[:120]}",
                file=sys.stderr,
                flush=True,
            )
            try:
                self.send_error(502, "upstream error")
            except Exception:  # noqa: BLE001
                pass
            self.close_connection = True
            _log_request(self.command, path_for_log, 502)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _relay  # noqa: N815

    def do_CONNECT(self) -> None:  # noqa: N802
        self._refuse("CONNECT not allowed")


def _exit_when_orphaned(initial_ppid: int) -> None:
    """桥被 SIGKILL 时 trap 不会跑：父进程没了（本进程被过继给 launchd / init）就自己退出，不留监听端口。"""
    while True:
        time.sleep(1.0)
        if os.getppid() != initial_ppid:
            os._exit(0)


def serve(portfile: str, upstream: Upstream, request_log: str | None) -> None:
    global _request_log
    handler = type("ConfiguredRelay", (Relay,), {"upstream": upstream})
    if request_log:
        _request_log = open(request_log, "a", encoding="utf-8")  # noqa: SIM115 - 进程生命周期内一直追加写
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    port = srv.server_address[1]
    with open(portfile, "w", encoding="utf-8") as fh:
        fh.write(f"{port}\n")
    print(f"[proxy] listening on 127.0.0.1:{port} -> {upstream.base}", file=sys.stderr, flush=True)
    guard = threading.Thread(target=_exit_when_orphaned, args=(os.getppid(),), daemon=True)
    guard.start()
    srv.serve_forever()


def main(argv: list[str]) -> int:
    if len(argv) < 2 or len(argv) > 3:
        print("usage: llm_proxy.py <portfile> <upstream-base-url> [request-log]", file=sys.stderr)
        return 2
    portfile, base_url = argv[0], argv[1]
    request_log = argv[2] if len(argv) == 3 else None
    try:
        upstream = parse_upstream(base_url)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    serve(portfile, upstream, request_log)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
