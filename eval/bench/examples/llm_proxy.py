#!/usr/bin/env python3
"""单源本地反向代理（只用标准库）：监听 127.0.0.1 的随机端口，把收到的请求原样转发到唯一上游。

给系统级沙箱里的被测对象用：沙箱只放行到本代理的网络，被测对象因此只能到达配置的那一个模型域名。
不支持 CONNECT 隧道；不读、不改、不记 Authorization；不记请求体。流式响应按 read1 逐块转发，
每个响应以 Connection: close 结尾。

用法：python3 llm_proxy.py <portfile> <upstream-host> [upstream-port=443]
  启动后把实际监听端口写进 <portfile>（一行一个十进制数），供 profile 与被测对象的配置文件引用。
  上游端口是 443 时走 HTTPS，其他端口走明文 HTTP（本机假上游测试用明文）。
"""

from __future__ import annotations

import http.client
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM_TIMEOUT_S = 900.0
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


class Relay(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    upstream_host = "localhost"
    upstream_port = 443
    upstream_scheme = "https"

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
        if self.upstream_scheme == "https":
            return http.client.HTTPSConnection(self.upstream_host, self.upstream_port, timeout=UPSTREAM_TIMEOUT_S)
        return http.client.HTTPConnection(self.upstream_host, self.upstream_port, timeout=UPSTREAM_TIMEOUT_S)

    def _relay(self) -> None:
        t0 = time.monotonic()
        path_for_log = self.path.split("?", 1)[0]
        body = self._read_body()
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
        headers["Host"] = self.upstream_host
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

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _relay  # noqa: N815

    def do_CONNECT(self) -> None:  # noqa: N802
        self.send_error(405, "CONNECT not supported")
        self.close_connection = True


def _exit_when_orphaned(initial_ppid: int) -> None:
    """桥被 SIGKILL 时 trap 不会跑：父进程没了（本进程被过继给 launchd / init）就自己退出，不留监听端口。"""
    while True:
        time.sleep(1.0)
        if os.getppid() != initial_ppid:
            os._exit(0)


def serve(portfile: str, upstream_host: str, upstream_port: int) -> None:
    scheme = "https" if upstream_port == 443 else "http"
    handler = type(
        "ConfiguredRelay",
        (Relay,),
        {"upstream_host": upstream_host, "upstream_port": upstream_port, "upstream_scheme": scheme},
    )
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    port = srv.server_address[1]
    with open(portfile, "w", encoding="utf-8") as fh:
        fh.write(f"{port}\n")
    print(
        f"[proxy] listening on 127.0.0.1:{port} -> {scheme}://{upstream_host}:{upstream_port}",
        file=sys.stderr,
        flush=True,
    )
    guard = threading.Thread(target=_exit_when_orphaned, args=(os.getppid(),), daemon=True)
    guard.start()
    srv.serve_forever()


def main(argv: list[str]) -> int:
    if len(argv) < 2 or len(argv) > 3:
        print("usage: llm_proxy.py <portfile> <upstream-host> [upstream-port=443]", file=sys.stderr)
        return 2
    portfile, upstream_host = argv[0], argv[1]
    try:
        upstream_port = int(argv[2]) if len(argv) == 3 else 443
    except ValueError:
        print(f"upstream-port must be an integer, got {argv[2]!r}", file=sys.stderr)
        return 2
    if not upstream_host.strip():
        print("upstream-host must not be empty", file=sys.stderr)
        return 2
    serve(portfile, upstream_host.strip(), upstream_port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
