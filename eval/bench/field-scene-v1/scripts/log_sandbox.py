#!/usr/bin/env python3
"""只读日志目录沙箱：按题组装模拟日志、记录读取字节数与工具调用。

试点不挂载真实大日志，只把题面声明的裁剪日志复制到临时目录并设为只读，
用于验证读取纪律（逐层搜索、切片读取、不整份读大日志）与引用锚点。
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from eval_bench import pack  # noqa: E402

_state_machine = pack.load_sibling("state_machine", __file__)
PACK_DIR = _state_machine.PACK_DIR

WHOLE_READ_MIN_BYTES = 4096


class SandboxError(ValueError):
    pass


class ReadOnlyLogSandbox:
    """把一道题的 simulated_logs 文件放进只读临时目录，并提供可审计的读取接口。"""

    def __init__(self, sample: dict[str, Any], pack_dir: Path = PACK_DIR, root: Path | None = None):
        self.sample = sample
        self.pack_dir = Path(pack_dir)
        self._tempdir: tempfile.TemporaryDirectory[str] | None = None
        if root is None:
            self._tempdir = tempfile.TemporaryDirectory(prefix="field-scene-logs-")
            self.root = Path(self._tempdir.name)
        else:
            self.root = Path(root)
            self.root.mkdir(parents=True, exist_ok=True)
        self.stats: dict[str, Any] = {
            "tool_calls": 0,
            "bytes_read": 0,
            "bytes_scanned": 0,
            "bytes_returned": 0,
            "files_read": [],
            "whole_file_reads": [],
            "search_calls": [],
        }
        try:
            self._stage()
        except Exception:
            self.cleanup()
            raise

    def _stage(self) -> None:
        files = list((self.sample.get("simulated_logs") or {}).get("files") or [])
        if not files:
            raise SandboxError(f"样本没有声明 simulated_logs.files：{self.sample.get('id')}")
        for rel in files:
            src = (self.pack_dir / rel).resolve()
            if not src.is_file():
                raise SandboxError(f"模拟日志不存在：{rel}")
            dest = self._resolve(rel, must_exist=False)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            self._make_read_only(dest)
        for d in sorted({p for rel in files for p in self._resolve(rel, must_exist=False).parents}, reverse=True):
            if self.root in d.parents or d == self.root:
                try:
                    os.chmod(d, stat.S_IRUSR | stat.S_IXUSR)
                except OSError:
                    pass

    def _resolve(self, rel: str, *, must_exist: bool = True) -> Path:
        raw = Path(str(rel))
        if raw.is_absolute() or ".." in raw.parts:
            raise SandboxError(f"非法路径（只允许沙箱内相对路径）：{rel}")
        target = (self.root / raw).resolve()
        root_resolved = self.root.resolve()
        if target != root_resolved and root_resolved not in target.parents:
            raise SandboxError(f"路径逃出只读日志目录：{rel}")
        if must_exist and not target.is_file():
            raise SandboxError(f"文件不在只读日志目录：{rel}")
        return target

    @staticmethod
    def _make_read_only(path: Path) -> None:
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        except OSError:
            pass

    def list_files(self) -> list[str]:
        self.stats["tool_calls"] += 1
        files = []
        for p in sorted(self.root.rglob("*")):
            if p.is_file():
                files.append(p.relative_to(self.root).as_posix())
        return files

    def search(self, pattern: str, max_hits: int = 50) -> list[dict[str, Any]]:
        import re

        regex = re.compile(pattern, flags=re.IGNORECASE)
        self.stats["tool_calls"] += 1
        self.stats["search_calls"].append(pattern)
        hits: list[dict[str, Any]] = []
        for rel in self.list_files():
            path = self._resolve(rel)
            raw = path.read_bytes()
            self.stats["bytes_scanned"] += len(raw)
            for line_no, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
                if regex.search(line):
                    hits.append({"file": rel, "line": line_no, "text": line})
                    self.stats["bytes_returned"] += len(line.encode("utf-8"))
                    if len(hits) >= max_hits:
                        return hits
        return hits

    def read_lines(self, rel: str, start: int, end: int) -> list[str]:
        if start <= 0 or end < start:
            raise SandboxError(f"非法行区间：{start}-{end}")
        path = self._resolve(rel)
        self.stats["tool_calls"] += 1
        if rel not in self.stats["files_read"]:
            self.stats["files_read"].append(rel)
        out: list[str] = []
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh, 1):
                if idx < start:
                    continue
                if idx > end:
                    break
                text = line.rstrip("\r\n")
                out.append(text)
                self.stats["bytes_read"] += len(text.encode("utf-8"))
        return out

    def read_whole_file(self, rel: str) -> str:
        path = self._resolve(rel)
        self.stats["tool_calls"] += 1
        if rel not in self.stats["files_read"]:
            self.stats["files_read"].append(rel)
        size = path.stat().st_size
        data = path.read_text(encoding="utf-8", errors="replace")
        self.stats["bytes_read"] += size
        if size >= WHOLE_READ_MIN_BYTES:
            self.stats["whole_file_reads"].append(rel)
        return data

    def snapshot_stats(self) -> dict[str, Any]:
        return {
            "tool_calls": self.stats["tool_calls"],
            "bytes_read": self.stats["bytes_read"],
            "bytes_scanned": self.stats["bytes_scanned"],
            "bytes_returned": self.stats["bytes_returned"],
            "files_read": list(self.stats["files_read"]),
            "whole_file_reads": list(self.stats["whole_file_reads"]),
            "search_calls": list(self.stats["search_calls"]),
        }

    def cleanup(self) -> None:
        if self._tempdir is not None:
            for p in sorted(self.root.rglob("*"), reverse=True):
                try:
                    if p.is_dir():
                        os.chmod(p, stat.S_IRWXU)
                    else:
                        os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
                except OSError:
                    pass
            try:
                os.chmod(self.root, stat.S_IRWXU)
            except OSError:
                pass
            self._tempdir.cleanup()
            self._tempdir = None

    def __enter__(self) -> "ReadOnlyLogSandbox":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.cleanup()
