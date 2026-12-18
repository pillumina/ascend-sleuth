# -*- coding: utf-8 -*-
"""通用提案引擎：表示、校验、候选池、搜索策略与归档。

框架不绑定 GEPA：GEPA 只是 ``ParetoPolicy + 反思 proposer`` 的组合。
候选生成/评估由 callable 或外部 agent 提供；本模块不调用模型。
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
import hashlib
import tempfile
import sys
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from .contracts import now_iso
from .records import JsonlStore
from .proposals import ProposalError, validate_draft
from .selectors import BestSelector, ParetoSelector
from .targets.registry import TARGETS, artifact_kind


@dataclass
class Proposal:
    id: str
    target: str
    component: str
    summary: str
    artifact_kind: str
    artifact: Dict[str, Any]
    draft: Dict[str, Any]
    source: Dict[str, Any] = field(default_factory=dict)
    parent: Optional[str] = None
    expected: str = ""
    risk: str = ""
    rollback: str = ""
    evidence: List[str] = field(default_factory=list)
    candidate: Optional[Dict[str, Any]] = None
    status: str = "candidate"
    decision: Optional[str] = None
    conclusion_ref: Optional[str] = None
    workspace: Optional[str] = None
    rolled_back: bool = False
    scores: Dict[str, float] = field(default_factory=dict)
    feedback: Dict[str, str] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    scope: List[str] = field(default_factory=list)

    @property
    def skill(self) -> str:
        """兼容 selectors 的文本长度排序；不是“只支持 skill”。"""
        return str(self.artifact.get("diff") or self.summary or "")

    def to_dict(self) -> Dict[str, Any]:
        if self.artifact.get("sha256"):
            data = {"id": self.id, "target": self.target, "component": self.component,
                    "summary": self.summary, "artifact_kind": self.artifact_kind,
                    "artifact": self.artifact, "parent": self.parent, "source": self.source,
                    "expected": self.expected, "risk": self.risk, "rollback": self.rollback,
                    "evidence": self.evidence}
            if self.scope:
                data["scope"] = list(self.scope)
            return data
        data = {
            "id": self.id, "target": self.target, "component": self.component,
            "summary": self.summary, "artifact_kind": self.artifact_kind,
            "artifact": self.artifact, "parent": self.parent,
            "expected": self.expected, "risk": self.risk, "rollback": self.rollback,
            "evidence": list(self.evidence),
            "candidate": dict(self.candidate) if self.candidate else None,
            "status": self.status, "decision": self.decision,
            "conclusion_ref": self.conclusion_ref,
            "workspace": self.workspace, "rolled_back": self.rolled_back,
            "scores": dict(self.scores), "feedback": dict(self.feedback),
            "errors": list(self.errors), "at": now_iso(),
        }
        if self.scope:
            data["scope"] = list(self.scope)
        return data


def codec_errors(proposal: Proposal) -> List[str]:
    errors: List[str] = []
    files = proposal.artifact.get("files") or []
    diff = proposal.artifact.get("diff") or ""
    kind = proposal.artifact_kind
    if not isinstance(diff, str) or not diff.strip():
        errors.append("artifact.diff is required")
    if len(proposal.scope) > 1:
        from .regions import resolve_scope
        scope_regions = resolve_scope(proposal.scope)
        if len({region.target_kind for region in scope_regions}) > 1:
            return errors
    if kind == "yaml":
        for path in files:
            if not str(path).endswith((".yaml", ".yml")):
                errors.append(f"yaml proposal cannot change {path}")
    elif kind == "code":
        for path in files:
            text = str(path)
            if not (text.endswith(".py") or text.startswith("source-catalog.d/")):
                errors.append(f"code proposal cannot change {path}")
    elif kind == "config":
        for path in files:
            if not str(path).endswith((".yaml", ".yml", ".json", ".py")):
                errors.append(f"config proposal cannot change {path}")
    return errors


def proposal_from_draft(proposal_id: str, draft: Dict[str, Any],
                        parent: Optional[str] = None, root: Optional[Path] = None,
                        store_base: Optional[Path] = None) -> Proposal:
    if root is not None:
        return materialize_proposal(Path(root), proposal_id, draft, parent, store_base=store_base)
    target = str(draft.get("target_kind") or "")
    if target not in TARGETS:
        raise ProposalError(f"unknown target_kind {target!r}")
    raw_scope = draft.get("scope_regions") or draft.get("scope") \
        or (draft.get("candidate") or {}).get("scope") or []
    if isinstance(raw_scope, str):
        raw_scope = [raw_scope]
    scope = [str(item) for item in raw_scope if str(item).strip()] \
        if isinstance(raw_scope, list) else []
    patch = validate_draft(draft)
    payload = patch.payload
    change = payload.get("change") or {}
    proposal = Proposal(
        id=proposal_id, target=target, component=patch.target_component,
        summary=patch.summary, artifact_kind=artifact_kind(target),
        artifact={"files": list(change.get("files") or []),
                  "diff": change.get("diff") or ""},
        draft=draft, parent=parent, expected=payload.get("expected") or "",
        risk=payload.get("risk") or "", rollback=payload.get("rollback") or "",
        evidence=list(payload.get("evidence") or []),
        candidate=payload.get("candidate"),
        scope=scope if len(scope) > 1 else [],
    )
    proposal.errors = codec_errors(proposal)
    return proposal


class ProposalArchive:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._store = JsonlStore(self.path)

    def append(self, proposal: Proposal, root: Optional[Path] = None) -> None:
        if proposal.artifact.get("sha256"):
            if root is None:
                raise ProposalError("registering a formal proposal requires its Git repository")
            from .candidate import inspect_git_patch
            inspect_git_patch(root, proposal_candidate(proposal))
            from .store import open_store
            store = open_store(self.path.parent)
            old = store.get_proposal(proposal.id)
            row = proposal.to_dict()
            if old is not None:
                if old != row:
                    raise ProposalError("registered proposal is immutable; derive a child proposal")
                return
            proposal.source = bind_candidate_source(store, proposal.source, proposal.target, proposal.component, require_digest=True)
            row = proposal.to_dict()
            store.append("proposal", {"proposal": row}, proposal_id=proposal.id)
        else:
            self._store.append(proposal.to_dict())

    def read(self) -> List[Dict[str, Any]]:
        from .store import open_store
        return self._store.read() + [row["data"]["proposal"]
            for row in open_store(self.path.parent).read("proposal")
            if isinstance(row.get("data", {}).get("proposal"), dict)]

    def latest(self, proposal_id: str) -> Optional[Dict[str, Any]]:
        hits = [row for row in self.read() if row.get("id") == proposal_id]
        return hits[-1] if hits else None


class BestPolicy:
    id = "select.best"

    def choose(self, candidates: List[Proposal], samples: List[str],
               reflected: Iterable[str] = ()) -> Optional[Proposal]:
        done = [c for c in candidates
                if c.status == "evaluated" and len(c.scores) == len(samples)]
        return BestSelector().choose(done, samples, set(reflected))


class ParetoPolicy:
    id = "select.pareto"

    def choose(self, candidates: List[Proposal], samples: List[str],
               reflected: Iterable[str] = ()) -> Optional[Proposal]:
        done = [c for c in candidates
                if c.status == "evaluated" and len(c.scores) == len(samples)]
        return ParetoSelector().choose(done, samples, set(reflected))


class GepaPolicy(ParetoPolicy):
    """GEPA 的选择层：Pareto front + 未反射候选；反思由调用方提供。"""

    id = "gepa"


class ProposalEngine:
    """生成 -> 校验 -> 评分 -> 选择 -> 归档；不绑定具体算法。"""

    def __init__(self, archive: ProposalArchive):
        self.archive = archive
        self.proposals: List[Proposal] = []
        self.reflected: List[str] = []
        existing = [str(row.get("id") or "") for row in archive.read()]
        numbers = [int(item.split("-")[1]) for item in existing
                   if item.startswith("P-") and item.split("-")[1].isdigit()]
        self._next = max(numbers, default=0) + 1
        self.evaluations = 0
        self.tokens = 0

    def _id(self) -> str:
        value = f"P-{self._next:04d}"
        self._next += 1
        return value

    def add(self, draft: Dict[str, Any], parent: Optional[str] = None,
            proposal_id: Optional[str] = None, root: Optional[Path] = None) -> Proposal:
        proposal_id = proposal_id or self._id()
        suffix = proposal_id.split("-")[-1]
        if proposal_id.startswith("P-") and suffix.isdigit():
            self._next = max(self._next, int(suffix) + 1)
        try:
            proposal = proposal_from_draft(proposal_id, draft, parent=parent, root=root, store_base=self.archive.path.parent)
        except ProposalError as exc:
            target = str(draft.get("target_kind") or "")
            proposal = Proposal(
                id=proposal_id, target=target,
                component=str(draft.get("target_component") or ""),
                summary=str(draft.get("summary") or ""),
                artifact_kind=artifact_kind(target),
                artifact=draft.get("change") if isinstance(draft.get("change"), dict) else {},
                draft=draft, parent=parent, errors=[str(exc)],
            )
        proposal.status = "invalid" if proposal.errors else "candidate"
        self.proposals.append(proposal)
        self.archive.append(proposal, root=root)
        return proposal

    def evaluate(self, proposal: Proposal, scores: Dict[str, float],
                 feedback: Optional[Dict[str, str]] = None,
                 tokens: Optional[int] = None) -> Proposal:
        if proposal.status == "invalid":
            return proposal
        proposal.scores = {str(k): float(v) for k, v in scores.items()}
        proposal.feedback = {str(k): str(v) for k, v in (feedback or {}).items()}
        proposal.status = "evaluated"
        self.evaluations += 1
        if tokens is not None:
            self.tokens += int(tokens)
        self.archive.append(proposal)
        return proposal

    def failures(self, proposal: Proposal, samples: List[str], threshold: float = 0.0) -> List[Dict[str, str]]:
        return [{"sample": sid, "score": proposal.scores[sid],
                 "feedback": proposal.feedback.get(sid, "")}
                for sid in samples if proposal.scores.get(sid, 0.0) <= threshold]

    def run(self, proposer: Callable[[Optional[Proposal], List[Dict[str, str]], int], List[Dict[str, Any]]],
            evaluator: Callable[[Proposal, List[str]], tuple], samples: List[str],
            *, max_rounds: int = 3, population: int = 4,
            max_evaluations: Optional[int] = None,
            max_tokens: Optional[int] = None,
            policy: Optional[Any] = None) -> Dict[str, Any]:
        """闭环：proposer -> validate -> evaluate -> select -> reflect -> proposer。

        同步兼容入口；真正的状态机在 ``loops.proposal.ProposalLoop``。保留这个
        方法是为了旧调用方与测试不改，新代码应走动作协议。
        """
        from .loops.proposal import ProposalLoop

        loop = ProposalLoop(
            self, samples, max_rounds=max_rounds, population=population,
            max_evaluations=max_evaluations, max_tokens=max_tokens,
            policy=policy or ParetoPolicy(),
        )
        while True:
            action = loop.next_action()
            if action.get("kind") == "stop":
                break
            if action.get("kind") == "reflect":
                parent = loop.parent_proposal()
                drafts = proposer(parent, action["failures"], action["round"])
                loop.apply(action, {"drafts": drafts})
                continue
            proposal = loop.proposal(str(action["proposal_id"]))
            result = evaluator(proposal, samples)
            if len(result) == 3:
                scores, feedback, tokens = result
            else:
                scores, feedback = result
                tokens = None
            loop.apply(action, {"scores": scores, "feedback": feedback,
                                "tokens": tokens})
        return loop.result()


def bind_candidate_source(store, source, target=None, component=None, *, require_digest=False):
    """Pin only a reference and the original text hash, leaving content/scores in search storage."""
    source = dict(source)
    keys = ("experiment_id", "run_id", "candidate_id")
    if not any(source.get(key) for key in keys):
        return source
    if not all(isinstance(source.get(key), str) and source[key].strip() for key in keys):
        raise ProposalError("candidate source experiment_id, run_id and candidate_id must be given together")
    match = store.get_search_candidate(*(source[key] for key in keys), event_id=source.get("search_event_id"))
    digest = match["candidate"].get("text_digest")
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ProposalError("original search candidate has no recorded content hash")
    if require_digest and not source.get("text_digest"):
        raise ProposalError("candidate source must pin its original text_digest")
    if source.get("text_digest") and source["text_digest"] != digest:
        raise ProposalError("original search candidate content hash changed")
    search = match["search"]
    if (target and search.get("target") != target) or (component and search.get("component") != component):
        raise ProposalError("search candidate target/component differs from proposal")
    source.update(kind="algorithm", text_digest=digest, search_event_id=match["event_id"])
    return source


def proposal_candidate(proposal: Proposal) -> Dict[str, Any]:
    """The execution input is derived, never a second stored patch."""
    from .candidate import validate_git_candidate
    a = proposal.artifact
    if a.get("sha256"):
        version = hashlib.sha256((a.get("base_rev", "") + "\0" + a["sha256"]).encode()).hexdigest()[:12]
        if not proposal.id.endswith("-" + version):
            raise ProposalError("proposal identity does not match its fixed base and patch")
    if not a.get("sha256"):
        raise ProposalError("legacy suggestion has no verified patch; generate a new proposal")
    candidate = {"candidate_id": proposal.id,
        "target_kind": proposal.target, "target_component": proposal.component,
        "region": proposal.component, "base_rev": a.get("base_rev"),
        "git_patch": a.get("diff"), "patch_sha256": a.get("sha256")}
    if proposal.scope:
        candidate["scope"] = list(proposal.scope)
    return validate_git_candidate(candidate)


def proposal_from_record(record: Dict[str, Any]) -> Proposal:
    if not isinstance(record, dict):
        raise ProposalError("proposal record must be an object")
    for key in ("id", "target", "component", "summary", "artifact_kind"):
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ProposalError(f"proposal record.{key} is required")
    if not isinstance(record.get("artifact"), dict):
        raise ProposalError("proposal record.artifact must be an object")
    allowed = {f.name for f in fields(Proposal)}
    return Proposal(**{k: v for k, v in dict(record, draft={}).items() if k in allowed})


def materialize_proposal(root: Path, name: str, draft: Dict[str, Any],
                         parent: Optional[str] = None, store_base: Optional[Path] = None) -> Proposal:
    from .candidate import (commit_rev, capture_git_patch, inspect_git_patch,
                            create_workspace, rollback_workspace, validate_candidate)
    from .regions import REGIONS, resolve_region, resolve_scope
    target = str(draft.get("target_kind") or "")
    component = str(draft.get("target_component") or "")
    candidate = draft.get("candidate")
    raw_scope = draft.get("scope_regions") or draft.get("scope") \
        or (candidate or {}).get("scope") or []
    if isinstance(raw_scope, str):
        raw_scope = [raw_scope]
    scope_ids = [str(item).strip() for item in raw_scope if str(item).strip()] \
        if isinstance(raw_scope, list) else []
    if not scope_ids:
        scope_ids = [component] if component else []
    scope_regions = resolve_scope(scope_ids)
    if not scope_regions:
        raise ProposalError("proposal scope has no valid region")
    scope_ids = [region.id for region in scope_regions]
    if component and component not in scope_ids:
        primary = resolve_region(component)
        if primary is None or primary.target_kind != target or component in REGIONS:
            raise ProposalError("primary proposal region is not in scope")
    if target not in {region.target_kind for region in scope_regions}:
        raise ProposalError("proposal scope does not include its target")
    for key in ("summary", "expected", "risk", "rollback"):
        if not isinstance(draft.get(key), str) or not draft[key].strip():
            raise ProposalError(f"draft.{key} is required")
    base = draft.get("base_rev") or (candidate or {}).get("base_rev")
    base = commit_rev(root, base)
    workspace = draft.get("workspace")
    if workspace:
        workspace = Path(workspace).resolve()
        if workspace == root.resolve() or commit_rev(workspace, "HEAD") != base:
            raise ProposalError("Agent workspace must be isolated at the pinned base commit")
        common = lambda p: Path(__import__('os').path.abspath(git_common(p)))
        if common(workspace) != common(root):
            raise ProposalError("Agent workspace belongs to another repository")
        patch = capture_git_patch(workspace, base)
    elif candidate and not candidate.get("git_patch"):
        validated = validate_candidate(candidate)
        with tempfile.TemporaryDirectory(prefix="rsi-materialize-") as td:
            work = Path(td) / "work"
            try:
                create_workspace(root, validated, work)
                patch = capture_git_patch(work, base)
            finally:
                if work.exists():
                    rollback_workspace(root, work)
    else:
        patch = (draft.get("change") or {}).get("diff") or (candidate or {}).get("git_patch")
    if not isinstance(patch, str) or not patch.strip():
        raise ProposalError("Agent produced no actual patch")
    digest = hashlib.sha256(patch.encode("utf-8")).hexdigest()
    if draft.get("patch_sha256") and draft["patch_sha256"] != digest:
        raise ProposalError("fixed proposal patch hash mismatch")
    info = inspect_git_patch(root, {"candidate_id": name, "target_kind": target,
        "region": component, "scope": scope_ids, "base_rev": base,
        "git_patch": patch, "patch_sha256": digest})
    from .regions import resolve_region
    from .candidate import CHECK_TIMEOUT
    test_files = [f for region in scope_regions for f in region.test_paths
                  if f in info["files"]]
    test_files = list(dict.fromkeys(test_files))
    if test_files:
        with tempfile.TemporaryDirectory(prefix="rsi-checks-") as td:
            work = Path(td) / "work"
            execution = {"candidate_id": name, "target_kind": target, "region": component,
                "scope": scope_ids,
                "base_rev": base, "git_patch": patch, "patch_sha256": digest}
            try:
                create_workspace(root, execution, work)
                for test_file in test_files:
                    command = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", Path(test_file).name]
                    result = subprocess.run(command, cwd=work, capture_output=True, text=True,
                        encoding="utf-8", timeout=CHECK_TIMEOUT)
                    if result.returncode:
                        raise ProposalError("companion tests failed: " + result.stderr[-2000:])
                    after = capture_git_patch(work, base)
                    checked = inspect_git_patch(root, dict(execution, git_patch=after,
                        patch_sha256=hashlib.sha256(after.encode("utf-8")).hexdigest()))
                    if commit_rev(work, "HEAD") != base or checked["tree"] != info["tree"]:
                        raise ProposalError("unit tests changed the fixed proposal workspace")
                    info["checks"].append({"name": "companion unit tests", "passed": True,
                        "command": command, "output": (result.stdout + result.stderr)[-2000:]})
            finally:
                if work.exists():
                    rollback_workspace(root, work)
    from .store import open_store
    source = bind_candidate_source(open_store(store_base or (root / ".s2-replay/evolve")),
                                   draft.get("source") or {"kind": "manual"}, target, component)
    # Names are labels; the immutable identity includes both base and exact patch bytes.
    version = hashlib.sha256((base + "\0" + digest).encode()).hexdigest()[:12]
    identity = name if name.endswith("-" + version) else name[:50] + "-" + version
    return Proposal(id=identity, target=target, component=component,
        summary=draft["summary"], artifact_kind=artifact_kind(target), draft={},
        artifact={"base_rev": base, "diff": patch, "sha256": digest,
                  "checks": info["checks"]}, parent=parent,
        source=source,
        expected=draft["expected"], risk=draft["risk"], rollback=draft["rollback"],
        evidence=list(draft.get("evidence") or []),
        scope=scope_ids if len(scope_ids) > 1 else [])


def git_common(root: Path) -> str:
    from .candidate import git
    return git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()


def delivery_status(root: Path, proposal: Proposal, head: str) -> Dict[str, Any]:
    from .candidate import commit_rev, git, inspect_git_patch, CandidateError
    expected = inspect_git_patch(root, proposal_candidate(proposal))
    try:
        head = commit_rev(root, head)
        actual = git(root, "rev-parse", head + "^{tree}").decode().strip()
    except CandidateError:
        return {"head_sha": head, "match": None,
                "message": "PR commit unavailable locally; validation applicability unknown"}
    matched = actual == expected["tree"]
    return {"head_sha": head, "match": matched,
            "proposal_ref": {"id": proposal.id, "base_rev": expected["base_rev"],
                             "patch_sha256": expected["sha256"]},
            "message": ("PR matches the proposal" if matched else
                        "PR differs from the proposal; previous validation does not apply")}
