# -*- coding: utf-8 -*-
"""RSI 存储服务：只依赖 Backend 端口，不依赖具体文件格式。"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Type

from .config import StoreConfig
from .local import LocalJsonlBackend
from .memory import MemoryBackend
from .models import KINDS, RSIEvent, RSIStoreError
from .ports import Backend

BACKENDS: Dict[str, Type[Backend]] = {
    "local": LocalJsonlBackend,
    "memory": MemoryBackend,
}

PHASES = ("search", "validation")


def sha256_text(text: str) -> str:
    """文本摘要：候选内容、初始文本、Diff 都用它做身份与可比性判断。"""
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _required_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RSIStoreError(f"{name} must be a non-empty string")
    return value.strip()


def _uuid_run_id(experiment_id: str) -> str:
    return f"{experiment_id}/run-{uuid.uuid4().hex[:8]}"


def open_store(base: Path, config: Optional[StoreConfig] = None) -> "RSIStore":
    config = config or StoreConfig.load(base)
    if config.backend not in BACKENDS:
        raise RSIStoreError(f"unknown store backend {config.backend!r}; "
                            f"expected one of {sorted(BACKENDS)}")
    if config.backend == "local":
        path = Path(config.options.get("path") or (Path(base) / "rsi-events.jsonl"))
        backend = LocalJsonlBackend(path)
    else:
        backend = MemoryBackend()
    return RSIStore(Path(base), backend=backend, config=config)


class RSIStore:
    def __init__(self, base: Path, *, backend: Optional[Backend] = None,
                 config: Optional[StoreConfig] = None):
        self.base = Path(base)
        self.config = config or StoreConfig.load(self.base)
        self.backend = backend or open_store(self.base, self.config).backend
        self.path = getattr(self.backend, "path", None)

    def append(self, kind: str, data: Dict[str, Any], *,
               experiment_id: Optional[str] = None,
               proposal_id: Optional[str] = None,
               event_id: Optional[str] = None,
               at: Optional[str] = None) -> Dict[str, Any]:
        event = RSIEvent(kind=kind, data=data, event_id=event_id or "",
                         at=at or "", experiment_id=experiment_id,
                         proposal_id=proposal_id).to_dict()
        self.backend.append(event)
        return event

    def event_ids(self) -> set:
        return {str(row.get("event_id")) for row in self.read()}

    def read(self, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = [RSIEvent.from_dict(row).to_dict() for row in self.backend.read()]
        proposals = {r.get("proposal_id"): r.get("data", {}).get("proposal")
                     for r in rows if r.get("kind") == "proposal"}
        for row in rows:
            data = row.get("data", {})
            if data.get("proposal_ref") and "proposal" not in data:
                proposal = proposals.get(data["proposal_ref"].get("id"))
                if proposal is not None:
                    data["proposal"] = proposal
        if kind is None:
            return rows
        return [row for row in rows if row.get("kind") == kind]

    def history(self, *, experiment_id: Optional[str] = None,
                proposal_id: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = self.read()
        if experiment_id is not None:
            rows = [row for row in rows if row.get("experiment_id") == experiment_id]
        if proposal_id is not None:
            rows = [row for row in rows if row.get("proposal_id") == proposal_id]
        return sorted(rows, key=lambda row: str(row.get("at") or ""))

    def get_experiment(self, experiment_id: str) -> Optional[Dict[str, Any]]:
        rows = [row for row in self.read("experiment")
                if row.get("experiment_id") == experiment_id]
        return rows[-1] if rows else None

    def get_search_candidate(self, experiment_id: str, run_id: str, candidate_id: str,
                             event_id: Optional[str] = None) -> Dict[str, Any]:
        """Resolve an original search candidate; never substitute a validation candidate."""
        matches = []
        for row in self.read("experiment"):
            data = row.get("data") or {}
            if row.get("experiment_id") != experiment_id or data.get("phase") != "search":
                continue
            if event_id and row.get("event_id") != event_id:
                continue
            for candidate in data.get("candidates") or []:
                if (isinstance(candidate, dict) and candidate.get("candidate_id") == candidate_id
                        and candidate.get("run_id") == run_id):
                    matches.append({"candidate": candidate, "search": data, "event_id": row["event_id"]})
        if not matches:
            raise RSIStoreError(f"candidate {candidate_id!r} is not recorded under {experiment_id}/{run_id}")
        if len(matches) != 1:
            raise RSIStoreError("ambiguous search candidate; select its search event")
        return matches[0]

    def get_proposal(self, proposal_id: str) -> Optional[Dict[str, Any]]:
        rows = [row for row in self.read("proposal")
                if row.get("proposal_id") == proposal_id]
        if not rows:
            return None
        proposal = (rows[-1].get("data") or {}).get("proposal")
        return proposal if isinstance(proposal, dict) else None

    def record_experiment(self, proposal: Dict[str, Any], experiment: Dict[str, Any],
                          conclusion: Dict[str, Any], tasks: Dict[str, Any],
                          collected: Dict[str, Any], decision: str,
                          *, experiment_id: Optional[str] = None,
                          run_id: str = "",
                          phase: str = "validation") -> Dict[str, Any]:
        """追加一次验证实验（proposal/decision/rollout/experiment 四个事件）。

        ``run_id`` 不给时按实验 id 生成一个独立运行 id；同一 ``(experiment_id,
        run_id)`` 已经写过就拒绝，避免拿重跑覆盖历史。
        """
        proposal_id = str(proposal.get("id") or "")
        experiment_id = experiment_id or f"EX-{proposal_id or uuid.uuid4().hex[:8]}"
        if phase not in PHASES:
            raise RSIStoreError(f"unknown experiment phase {phase!r}; expected one of {list(PHASES)}")
        run_id = str(run_id or "").strip() or _uuid_run_id(experiment_id)
        self._reject_duplicate_run(experiment_id, run_id)
        collected_arms = collected.get("arms") or {}
        rollout = {
            "samples": [str(row.get("short_id") or row.get("id"))
                        for row in tasks.get("samples") or []],
            "arms": {arm: len(rows or []) for arm, rows in collected_arms.items()},
            "workspace": tasks.get("workspace"),
            "rolled_back": bool(tasks.get("rolled_back", proposal.get("rolled_back"))),
            "decision": decision,
        }
        if (proposal.get("artifact") or {}).get("sha256"):
            reference = {"id": proposal_id, "base_rev": proposal["artifact"]["base_rev"],
                         "patch_sha256": proposal["artifact"]["sha256"]}
            registered = self.get_proposal(proposal_id)
            if registered != proposal:
                raise RSIStoreError("experiment must reference the registered immutable proposal")
            return self.append("experiment", {"phase": phase, "run_id": run_id,
                "proposal_ref": reference, "conclusion": conclusion,
                "experiment": experiment, "rollout": rollout},
                experiment_id=experiment_id, proposal_id=proposal_id)
        self.append("proposal", {"proposal": proposal},
                    experiment_id=experiment_id, proposal_id=proposal_id or None)
        self.append("decision", {"conclusion": conclusion},
                    experiment_id=experiment_id, proposal_id=proposal_id or None)
        self.append("rollout", {"rollout": rollout},
                    experiment_id=experiment_id, proposal_id=proposal_id or None)
        return self.append("experiment", {"phase": phase, "run_id": run_id,
             "proposal": proposal, "conclusion": conclusion,
             "experiment": experiment, "rollout": rollout},
            experiment_id=experiment_id, proposal_id=proposal_id or None)

    def record_search(self, search: Dict[str, Any], *, experiment_id: str,
                      run_id: str) -> Dict[str, Any]:
        """追加一条搜索实验记录（``phase=search``）。

        身份 = ``(experiment_id, run_id)``，事件 id 由它确定性生成：同一个实验
        再查一次结果不会追加第二条；同一身份但内容不同则报错，不改写旧记录。
        """
        experiment_id = _required_text(experiment_id, "experiment_id")
        run_id = _required_text(run_id, "run_id")
        if not isinstance(search, dict):
            raise RSIStoreError("search record must be an object")
        for reserved in ("phase", "run_id"):
            if reserved in search:
                raise RSIStoreError(f"search record must not set {reserved!r}")
        event_id = "E-search-" + sha256_text(f"{experiment_id}\u0000{run_id}")[:12]
        payload = {"phase": "search", "run_id": run_id, **search}
        for row in self.read("experiment"):
            if str(row.get("event_id") or "") != event_id:
                continue
            if row.get("data") == payload:
                return row
            raise RSIStoreError(
                f"search record conflict for {experiment_id}/{run_id}: "
                "identity already recorded with different content"
            )
        return self.append("experiment", payload, experiment_id=experiment_id,
                           event_id=event_id)

    def _reject_duplicate_run(self, experiment_id: str, run_id: str) -> None:
        for row in self.read("experiment"):
            data = row.get("data") or {}
            if (row.get("experiment_id") == experiment_id
                    and data.get("run_id") == run_id):
                raise RSIStoreError(
                    f"experiment run already recorded: {experiment_id}/{run_id}"
                )
