# -*- coding: utf-8 -*-
"""本地 HTTP 服务：把工作区后端暴露给同一台机器上的浏览器。

只绑 127.0.0.1，不代理外网，不执行用户输入的命令；所有写操作都写固定的几类
运行时文件或经校验的配置/recipe 文件。请求体上限 4 MB。
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evolve.workspace.api import (
    api_algorithm_config, api_algorithm_save, api_algorithm_validate, api_bootstrap,
    api_compare, api_dataflow, api_dataset, api_dataset_preview, api_datasets,
    api_dataset_file,    api_draft, api_drafts, api_effective, api_experiments, api_global_config,
    api_global_save, api_global_validate, api_materials, api_package, api_pipeline,
    api_compile, api_protocol, api_seed_candidates, api_seed_files, api_seed_inspect,
    api_seed_regions,
    api_experiments_changes, api_changes_detail, api_changes_diff,
    api_changes_delivery, api_delivery_link, api_delivery_refresh,
    api_packages, api_package_detail, api_package_restore, api_package_rerun,
    api_package_derive, api_package_export, api_package_import,
    api_package_import_directory, api_package_migrate)

MAX_BODY = 4 * 1024 * 1024
STATIC_DIR = Path(__file__).resolve().parents[1] / "web" / "rsi-workspace"


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class WorkspaceServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: Tuple[str, int], workspace: Any):
        self.workspace = workspace
        self.token = secrets.token_urlsafe(24)
        super().__init__(address, WorkspaceHandler)


class WorkspaceHandler(BaseHTTPRequestHandler):
    server: WorkspaceServer

    def log_message(self, fmt: str, *args: Any) -> None:  # 安静一点，只留错误
        if str(args[1] if len(args) > 1 else "").startswith(("4", "5")):
            sys.stderr.write("[rsi-workspace] " + (fmt % args) + "\n")

    # --------------------------------------------------------------- 输出
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; "
                         "style-src 'self' 'unsafe-inline'; script-src 'self'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: Any, status: int = 200) -> None:
        self._send(status, _json_bytes(payload), "application/json; charset=utf-8")

    def _error(self, code: str, message: str, details: Optional[Dict[str, Any]] = None,
               status: int = 200) -> None:
        self._json({"ok": False, "error": {"code": code, "message": message,
                                           "details": details or {}}}, status=status)

    # --------------------------------------------------------------- 读取体
    def _body(self) -> Dict[str, Any]:
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ValueError("POST 只接受 application/json")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("请求体超过 4 MB")
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw.decode("utf-8")) if raw.strip() else {}
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        return host in ("127.0.0.1", "localhost", "::1", "[::1]")

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True  # 非浏览器客户端没有 Origin；仍要过 token
        port = self.server.server_address[1]
        allowed = {f"http://127.0.0.1:{port}", f"http://localhost:{port}",
                   f"http://[::1]:{port}"}
        return origin.rstrip("/") in allowed

    def _authorized(self) -> bool:
        return secrets.compare_digest(
            str(self.headers.get("X-RSI-Token") or ""), self.server.token)

    # --------------------------------------------------------------- GET
    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            self._error("E_HOST", "只接受本机 Host", status=403)
            return
        path = urlparse(self.path).path
        if path.startswith("/api/"):
            self._error("E_METHOD", "API 只接受 POST", status=405)
            return
        self._static(path)

    # --------------------------------------------------------------- POST
    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not path.startswith("/api/"):
            self._error("E_ROUTE", "只接受 /api/ 下的 POST", status=404)
            return
        if not self._host_ok():
            self._error("E_HOST", "只接受本机 Host", status=403)
            return
        if not self._origin_ok():
            self._error("E_ORIGIN", "跨源请求被拒绝", status=403)
            return
        if not self._authorized():
            self._error("E_TOKEN", "缺少或错误的 X-RSI-Token；刷新页面后重试", status=403)
            return
        try:
            payload = self._body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._error("E_BODY", str(exc), status=400)
            return
        self._api(path[len("/api/"):], payload)

    # --------------------------------------------------------------- 路由
    def _api(self, endpoint: str, payload: Dict[str, Any]) -> None:
        ws = self.server.workspace
        routes: Dict[str, Callable[[Any, Dict[str, Any]], Any]] = {
            "bootstrap": lambda w, p: api_bootstrap(w),
            "config/global": lambda w, p: api_global_config(w),
            "config/global/validate": lambda w, p: api_global_validate(w, p),
            "config/global/save": lambda w, p: api_global_save(w, p),
            "config/algorithm": lambda w, p: api_algorithm_config(w, p),
            "config/algorithm/validate": lambda w, p: api_algorithm_validate(w, p),
            "config/algorithm/save": lambda w, p: api_algorithm_save(w, p),
            "effective": lambda w, p: api_effective(w, p),
            "materials": lambda w, p: api_materials(w, p),
            "seed/files": lambda w, p: api_seed_files(w, p),
            "seed/regions": lambda w, p: api_seed_regions(w, p),
            "seed/candidates": lambda w, p: api_seed_candidates(w, p),
            "seed/inspect": lambda w, p: api_seed_inspect(w, p),
            "dataset/inspect": lambda w, p: api_dataset(w, p),
            "datasets": lambda w, p: api_datasets(w, p),
            "datasets/preview": lambda w, p: api_dataset_preview(w, p),
            "datasets/file": lambda w, p: api_dataset_file(w, p),
            "dataflow": lambda w, p: api_dataflow(w, p),
            "pipeline": lambda w, p: api_pipeline(w, p),
            "protocol": lambda w, p: api_protocol(w, p),
            "design/compile": lambda w, p: api_compile(w, p),
            "package": lambda w, p: api_package(w, p),
            "experiments": lambda w, p: api_experiments(w, p),
            "experiments/changes": lambda w, p: api_experiments_changes(w, p),
            "experiments/changes/detail": lambda w, p: api_changes_detail(w, p),
            "experiments/changes/diff": lambda w, p: api_changes_diff(w, p),
            "experiments/changes/delivery": lambda w, p: api_changes_delivery(w, p),
            "delivery/link": lambda w, p: api_delivery_link(w, p),
            "delivery/refresh": lambda w, p: api_delivery_refresh(w, p),
            "packages": lambda w, p: api_packages(w, p),
            "packages/detail": lambda w, p: api_package_detail(w, p),
            "packages/restore": lambda w, p: api_package_restore(w, p),
            "packages/rerun": lambda w, p: api_package_rerun(w, p),
            "packages/derive": lambda w, p: api_package_derive(w, p),
            "packages/export": lambda w, p: api_package_export(w, p),
            "packages/import": lambda w, p: api_package_import(w, p),
            "packages/import-dir": lambda w, p: api_package_import_directory(w, p),
            "packages/migrate": lambda w, p: api_package_migrate(w, p),
            "experiments/detail": lambda w, p: api_experiments(w, p),
            "experiments/compare": lambda w, p: api_compare(w, p),
            "experiments/draft": lambda w, p: api_draft(w, p),
            "drafts": lambda w, p: api_drafts(w, p),
        }
        handler = routes.get(endpoint)
        if handler is None:
            self._error("E_ROUTE", f"未知接口 {endpoint!r}", status=404)
            return
        try:
            value = handler(ws, payload)
            self._json({"ok": True, "value": value})
        except Exception as exc:  # 工作区错误统一转成可照做的 JSON
            code = getattr(exc, "code", "E_INTERNAL")
            details = getattr(exc, "details", {})
            if code == "E_INTERNAL":
                sys.stderr.write("[rsi-workspace] " + traceback.format_exc() + "\n")
            self._error(str(code), str(exc), details)

    # --------------------------------------------------------------- 静态
    def _static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        target = (STATIC_DIR / path.lstrip("/")).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self._error("E_ROUTE", "路径逃出静态目录", status=404)
            return
        if not target.is_file():
            self._error("E_NOT_FOUND", f"没有这个文件：{path}", status=404)
            return
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type.endswith("javascript"):
            content_type += "; charset=utf-8"
        if target.name == "index.html":
            text = target.read_text(encoding="utf-8")
            body = text.replace("__RSI_TOKEN__", self.server.token).encode("utf-8")
        else:
            body = target.read_bytes()
        self._send(200, body, content_type)


def serve(workspace: Any, host: str = "127.0.0.1", port: int = 8765) -> None:
    server = WorkspaceServer((host, port), workspace)
    actual_host, actual_port = server.server_address[:2]
    print(f"RSI 实验工作台已启动：http://{actual_host}:{actual_port}/", flush=True)
    print(f"检出：{workspace.root}", flush=True)
    print(f"运行时目录：{workspace.base}", flush=True)
    print("按 Ctrl+C 停止。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。", flush=True)
    finally:
        server.server_close()
