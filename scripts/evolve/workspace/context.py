# -*- coding: utf-8 -*-
"""实验工作区的运行上下文：仓库检出、运行时目录与迟加载的读取器。

工作区不复制后端的配置与算法逻辑：配置走 ``sleuth_config`` 与 ``evolve.policy``，
算法走 ``adapters.catalog``，样本走 ``SampleStore``，实验记录走 ``RSIStore``。这里只
决定「读哪一份」与「临时文件写哪里」。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import yaml

from exec_log_path import resolve_checkout_dir
from ..adapters.catalog import discover_algorithms
from ..errors import EvolveError

RUNTIME_DIRNAME = "workspace"
WORKSPACE_SCHEMA = "rsi-workspace-v1"


class WorkspaceError(EvolveError, RuntimeError):
    """工作区取数失败；``code`` 供前端区分可照做的修法。"""

    def __init__(self, code: str, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    import uuid
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    # Windows readers may briefly hold a handle without FILE_SHARE_DELETE.
    import time
    try:
        for attempt in range(40):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(0.025)
    finally:
        if tmp.exists():
            tmp.unlink()


def dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True,
                          default_flow_style=False)


class Workspace:
    """一个检出 + 一个运行时目录。"""

    def __init__(self, root: str | Path, base: Optional[str | Path] = None):
        self.root = Path(root).resolve()
        if base is not None:
            self.base = Path(base).resolve()
        else:
            path, _where, _rel = resolve_checkout_dir("evolve", self.root)
            self.base = path if path is not None else self.root / ".s2-replay" / "evolve"
        self.runtime = self.base / RUNTIME_DIRNAME
        self.global_config_path = self.root / "sleuth.config.yaml"
        self._algorithms: Optional[Tuple[list, list]] = None

    # ------------------------------------------------------------ 路径
    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root).as_posix()
        except ValueError:
            return str(path)

    def inside_root(self, raw: str) -> Path:
        """把用户给的相对/绝对路径归到检出内；逃出检出时拒绝。"""
        candidate = Path(raw)
        path = candidate if candidate.is_absolute() else self.root / candidate
        path = path.resolve()
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise WorkspaceError(
                "E_OUTSIDE_ROOT",
                f"{raw!r} 不在检出 {self.root} 内；工作区只读检出内文件。",
            ) from exc
        return path

    def runtime_path(self, kind: str, name: str) -> Path:
        if not name or "/" in name or "\\" in name or name in (".", ".."):
            raise WorkspaceError("E_ARGS", f"不合法的名字：{name!r}")
        return self.runtime / kind / name

    # ------------------------------------------------------------ 读取器
    def config(self) -> Dict[str, Any]:
        import sleuth_config as SC
        return SC.load_config(self.root)

    def policy(self, profile: Optional[str] = None) -> Dict[str, Any]:
        from ..policy import load_config_policy
        return load_config_policy(self.config(), profile)

    def recipes(self) -> Dict[str, Any]:
        from ..recipes import load_recipes
        return load_recipes(self.root)

    def algorithms(self, refresh: bool = False) -> Tuple[list, list]:
        if refresh or self._algorithms is None:
            self._algorithms = discover_algorithms(self.root)
        return self._algorithms

    def algorithm(self, algorithm_id: str):
        algorithms, _warnings = self.algorithms()
        for item in algorithms:
            if item.id == algorithm_id:
                return item
        raise WorkspaceError(
            "E_UNKNOWN_ALGORITHM",
            f"未知算法 {algorithm_id!r}；当前检出发现：{sorted(item.id for item in algorithms)}",
        )

    def sample_store(self):
        from ..samples import SampleStore
        return SampleStore(base=self.base)

    def store(self):
        from ..store import open_store
        return open_store(self.base)

    def samples(self) -> list:
        return self.sample_store().read_all()

    # ------------------------------------------------------------ 运行时写
    def backup(self, path: Path, text: str, label: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
        target = self.runtime / "backups" / f"{stamp}-{label}"
        write_text_atomic(target, text)
        return target

    def save_draft(self, draft: Dict[str, Any]) -> Dict[str, Any]:
        draft_id = str(draft.get("id") or "").strip()
        if not draft_id:
            raise WorkspaceError("E_ARGS", "draft.id is required")
        saved = dict(draft, updatedAt=now_iso())
        write_text_atomic(self.runtime_path("drafts", draft_id + ".json"),
                          json.dumps(saved, ensure_ascii=False, indent=2) + "\n")
        return saved

    def load_drafts(self) -> list:
        directory = self.runtime / "drafts"
        out = []
        for path in sorted(directory.glob("*.json")) if directory.is_dir() else []:
            try:
                out.append(json.loads(read_text(path)))
            except (OSError, json.JSONDecodeError):
                continue
        return out

    def load_draft(self, draft_id: str) -> Optional[Dict[str, Any]]:
        path = self.runtime_path("drafts", draft_id + ".json")
        if not path.is_file():
            return None
        return json.loads(read_text(path))
