# -*- coding: utf-8 -*-
"""``experiment arms`` 命令组：组合实验的驱动入口。

多组对照或顺序链都在一个状态文件里：``next`` 返回 ``{arm, loop, action}``，``apply``
按动作回写，``result`` 读每组结果与主组读数。最终合入仍走配对门，不在本组下
结论。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import sys
from functools import wraps
from pathlib import Path
from exec_log_path import log_lock

import yaml
from typing import Any, Dict, List, Optional

from ..contracts import now_iso
from ..experiment_session import ExperimentError, ExperimentSession, init_session
from ..experiment_spec import ExperimentSpecError
from ..loops import LoopError, action_actor, content_digest, get_loop
from ..loops.decisions import DecisionLog
from ..policy import policy_hash
from ..recipes import RecipeError
from ..records import RecordError
from ..samples import SampleStore, StoreError, sample_digest
from ..store import RSIStoreError, open_store, sha256_text
from .common import (PolicyError, action_result, add_action_result_args,
                     evolve_base, git_revision, guard_isolated_samples,
                     policy_for, write_json_atomic, write_state_json)

EXIT_STATE = 1
EXIT_INPUT = 2
RUN_REGISTRATION_SCHEMA = "rsi-run-registration-v1"


def _state_locked(command):
    @wraps(command)
    def guarded(args):
        with log_lock(Path(str(args.state) + ".lock")) as locked:
            if not locked:
                print("error: state lock unavailable", file=sys.stderr)
                return EXIT_STATE
            return command(args)
    return guarded


def _load(path: Path) -> ExperimentSession:
    data = json.loads(path.read_text(encoding="utf-8"))
    return ExperimentSession.from_dict(data)


def _save(path: Path, session: ExperimentSession) -> None:
    write_state_json(path, session.to_dict())


def _candidate_ids(session: ExperimentSession) -> List[str]:
    if session.loop is None:
        return []
    result = session.loop.result()
    rows = result.get("candidates") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return []
    return [str(item.get("id") or "") for item in rows
            if isinstance(item, dict) and item.get("id")]


def _append_event(session: ExperimentSession, kind: str, **extra: Any) -> None:
    """Append one execution observation to the run's decisions JSONL.

    The event is written by the executor (arms CLI), not by the monitor.
    A failed append must not invalidate the already-persisted action result.
    """
    path = session.decisions_path
    if not path:
        return
    arm = ""
    loop_id = ""
    if 0 <= session.arm_index < len(session.spec.arms):
        arm = session.spec.arms[session.arm_index].name
        loop_id = session.spec.arms[session.arm_index].loop
    record: Dict[str, Any] = {
        "run": f"{session.spec.id}/{arm}" if arm else session.spec.id,
        "loop": loop_id or "experiment",
        "kind": kind,
        "step": 0,
        "candidate": "",
        "parent": "",
        "score": None,
        "baseline": None,
        "accepted": None,
        "reason": "",
        "at": now_iso(),
        "arm": arm,
        "experiment_id": session.spec.id,
    }
    for key, value in extra.items():
        if value is not None:
            record[key] = value
    try:
        DecisionLog(path).append(record)
    except (OSError, ValueError, LoopError) as exc:
        print(f"warning: 运行观测记录没有写入（{path}）：{exc}", file=sys.stderr)


def _action_fields(action: Dict[str, Any]) -> Dict[str, Any]:
    fields: Dict[str, Any] = {"action_kind": str(action.get("kind") or "")}
    candidate = action.get("candidate_id") or action.get("candidateId")
    if candidate is not None:
        fields["candidate"] = str(candidate)
    sample = action.get("sample_id") or action.get("sampleId")
    if sample is not None:
        fields["sample_id"] = str(sample)
    return fields


def _append_issued_event(session: ExperimentSession, pending: Dict[str, Any]) -> None:
    action = pending.get("action") if isinstance(pending.get("action"), dict) else {}
    if not action:
        return
    fields = _action_fields(action)
    if pending.get("loop"):
        fields["loop"] = str(pending.get("loop"))
    if pending.get("eval") is True:
        fields["eval"] = True
    _append_event(session, "action_issued", **fields)


def _append_applied_event(session: ExperimentSession, pending: Dict[str, Any],
                          result: Dict[str, Any], before_ids: List[str]) -> None:
    action = pending.get("action") if isinstance(pending.get("action"), dict) else {}
    kind = str(action.get("kind") or "")
    fields = _action_fields(action)
    if pending.get("loop"):
        fields["loop"] = str(pending.get("loop"))
    if pending.get("eval") is True:
        fields["eval"] = True
    parent = str(action.get("candidate_id") or action.get("candidateId") or "")
    after_ids = _candidate_ids(session)
    created = [item for item in after_ids if item not in before_ids]
    if created:
        fields["candidate"] = created[-1]
        if parent:
            fields["parent"] = parent
    elif kind in ("reflect", "merge", "optimize") and parent:
        fields["parent"] = parent
    if kind == "evaluate":
        if "score" in result:
            fields["score"] = result.get("score")
        if result.get("feedback") is not None:
            fields["feedback"] = str(result.get("feedback") or "")
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    tokens = result.get("tokens", usage.get("tokens"))
    if tokens is not None:
        fields["tokens"] = tokens
    if isinstance(usage, dict) and usage:
        fields["usage"] = dict(usage)
    action_id = action.get("action_id")
    if action_id is not None:
        fields["action_id"] = action_id
    if kind == "evaluate" and action.get("candidate_id") and action.get("sample_id"):
        fields["evaluation_id"] = (
            f"{pending.get('arm') or ''}:{action.get('candidate_id')}:{action.get('sample_id')}")
    _append_event(session, kind, **fields)


def _touch_run(session: ExperimentSession, **extra: Any) -> None:
    """Write a light heartbeat to run.json so the monitor can judge freshness."""
    bundle = str((session.prep or {}).get("bundle") or "")
    if not bundle:
        return
    path = Path(bundle) / "run.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"warning: 运行心跳没有写入（{path}）：{exc}", file=sys.stderr)
        return
    if not isinstance(raw, dict):
        print(f"warning: 运行心跳没有写入（{path}）：内容不是 JSON 对象",
              file=sys.stderr)
        return
    stamp = now_iso()
    raw["updated_at"] = stamp
    raw["last_heartbeat_at"] = stamp
    for key, value in extra.items():
        raw[key] = value
    try:
        write_json_atomic(path, raw)
    except OSError as exc:
        print(f"warning: 运行心跳没有写入（{path}）：{exc}", file=sys.stderr)


@_state_locked
def cmd_arms_heartbeat(args: argparse.Namespace) -> int:
    """刷新运行心跳；不改变 pending、预算或任何实验状态。"""
    state = Path(args.state)
    try:
        session = _load(state)
        _touch_run(session)
        print(json.dumps({"experiment": session.spec.id, "heartbeat": True,
                          "pending": session.pending},
                         ensure_ascii=False, indent=2))
    except (ExperimentError, LoopError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_STATE
    return 0


def _sample_digest(sample: Any) -> str:
    """兼容旧调用点；内容摘要的唯一定义在 ``evolve.samples.sample_digest``。"""
    return sample_digest(sample)


def _dataset(spec: Any, store: SampleStore) -> Dict[str, Any]:
    """按 spec 的角色记录样本 id 与内容摘要；本地找不到的样本记为 missing。"""
    roles = {role: list(ids) for role, ids in spec.samples.items()}
    digests: Dict[str, Optional[str]] = {}
    missing: List[str] = []
    for ids in roles.values():
        for sample_id in ids:
            try:
                sample = store.require(sample_id)
            except StoreError:
                digests[sample_id] = None
                missing.append(sample_id)
                continue
            digests[sample_id] = _sample_digest(sample)
    return {"roles": roles, "sample_digests": digests, "missing": sorted(missing)}


def _config_snapshot(policy: Dict[str, Any], args: argparse.Namespace) -> Dict[str, Any]:
    """把 init 时解析出的有效策略与选择来源一起记下，供事后核对。"""
    snapshot: Dict[str, Any] = {"policy_hash": policy_hash(policy), "policy": policy}
    for key, name in (("profile", "profile"), ("pipeline", "pipeline"),
                      ("policy_file", "policy")):
        value = getattr(args, name, None)
        if value:
            snapshot[key] = str(value)
    return snapshot


def _record_source(args: argparse.Namespace) -> Dict[str, Any]:
    """执行者、目的与起始提交：识别不到的字段留空，并写进 missing。"""
    source: Dict[str, Any] = {}
    for key in ("actor", "purpose"):
        value = getattr(args, key, None)
        if value:
            source[key] = str(value)
    revision = args.source_revision or git_revision(Path(args.root or "."))
    if revision:
        source["source_revision"] = revision
    return source


def _prep_bundle(spec_path: str) -> Optional[Path]:
    """实验配置包 = spec 同目录带 manifest.json；手写 spec 没有这一份，不登记运行。"""
    try:
        bundle = Path(spec_path).resolve().parent
    except OSError:
        return None
    return bundle if (bundle / "manifest.json").is_file() else None


def _manifest_id(manifest: Path, fallback: str) -> str:
    """实验配置包 id：manifest 的 id 优先，读不出就用 spec 的 id。"""
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback
    if isinstance(data, dict) and str(data.get("id") or "").strip():
        return str(data["id"]).strip()
    return fallback


def _prep_session(args: argparse.Namespace, session: ExperimentSession,
                  started_at: str) -> Optional[Dict[str, Any]]:
    """把本案认作实验配置包运行时填 state.prep，并给出要写的 run.json（手写 spec 返回空）。"""
    bundle = _prep_bundle(args.spec)
    if bundle is None:
        return None
    manifest = bundle / "manifest.json"
    spec_path = Path(args.spec).resolve()
    state_path = Path(args.state).resolve()
    decisions = ""
    if session.decisions_path:
        decisions = str(Path(session.decisions_path).resolve())
    checkout = evolve_base(args).resolve().parent.parent
    session.prep = {
        "id": _manifest_id(manifest, session.spec.id),
        "bundle": str(bundle),
        "manifest": str(manifest),
        "spec": str(spec_path),
        "started_at": started_at,
    }
    run: Dict[str, Any] = {
        "schema": RUN_REGISTRATION_SCHEMA,
        "prep_id": session.prep["id"],
        "experiment_id": session.spec.id,
        "spec": str(spec_path),
        "state": str(state_path),
        "decisions": decisions,
        "root": str(checkout),
        "started_at": started_at,
        "updated_at": started_at,
        "last_heartbeat_at": started_at,
    }
    for key in ("actor", "purpose"):
        value = session.record_source.get(key)
        if value:
            run[key] = str(value)
    run["finished_at"] = None
    run["event_id"] = None
    run["stop_reason"] = None
    return run


def _update_run_registration(session: ExperimentSession, event: Dict[str, Any],
                             result: Dict[str, Any]) -> None:
    """``arms result`` 写成记录后回填同一个 run.json：完成时刻、事件 id、停止原因。"""
    bundle = str((session.prep or {}).get("bundle") or "")
    if not bundle:
        return
    path = Path(bundle) / "run.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"warning: 运行登记文件没有更新（{path}）：{exc}", file=sys.stderr)
        return
    if not isinstance(raw, dict):
        print(f"warning: 运行登记文件没有更新（{path}）：内容不是 JSON 对象",
              file=sys.stderr)
        return
    raw["finished_at"] = now_iso()
    raw["event_id"] = str(event.get("event_id") or "")
    raw["stop_reason"] = str(result.get("stop_reason") or "")
    write_json_atomic(path, raw)


@_state_locked
def cmd_arms_init(args: argparse.Namespace) -> int:
    state = Path(args.state)
    if state.exists() and not args.overwrite:
        print(f"error: state exists (use --overwrite): {state}", file=sys.stderr)
        return EXIT_INPUT
    try:
        policy = policy_for(args)
        session = init_session(
            args.spec, seed_file=args.seed_file,
            decisions_path=args.records or (str(state) + ".decisions.jsonl"),
            policy=policy, root=args.root,
        )
        session.dataset = _dataset(session.spec, SampleStore(base=evolve_base(args)))
        session.config_snapshot = _config_snapshot(policy, args)
        session.record_source = _record_source(args)
        mode = getattr(args, "automation_mode", "manual")
        approvals = list(dict.fromkeys(getattr(args, "approve_kind", []) or []))
        session.automation = {"mode": mode, "approvals": approvals}
        limits = {name: getattr(args, name, None) for name in ("max_seconds", "target_score")}
        if limits["max_seconds"] is not None and not 0 < limits["max_seconds"] < float("inf"):
            raise ExperimentError("max-seconds must be positive and finite")
        if limits["target_score"] is not None and not 0 <= limits["target_score"] <= 1:
            raise ExperimentError("target-score must be between 0 and 1")
        if limits["target_score"] is not None and any(arm.loop == "loo" for arm in session.spec.arms):
            raise ExperimentError("LOO audit does not support a best-candidate score threshold")
        session.automation.update(limits=limits, started_epoch=time.time())
        # run.json 与 state.prep 的 started_at 是同一个时刻，两处能对上。
        run = _prep_session(args, session, now_iso())
        spec = session.spec
        if any(get_loop(arm.loop).fixed_roles for arm in spec.arms):
            training = {sid for arm in spec.arms for ids in spec.data_for(arm).values() for sid in ids}
            guard_isolated_samples(args, sorted(training), spec.samples[spec.eval_role])
        _save(state, session)
        if run is not None:
            write_json_atomic(Path(session.prep["bundle"]) / "run.json", run)
        _append_event(session, "run_started", automation_mode=mode,
                      reason=str(session.spec.composition))
    except (ExperimentSpecError, LoopError, PolicyError, RecipeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_STATE
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    print(json.dumps({"experiment": session.spec.id, "state": str(state),
                      "arms": [arm.name for arm in session.spec.arms],
                      "composition": session.spec.composition,
                      "primary_arm": session.spec.primary_arm},
                     ensure_ascii=False, indent=2))
    return 0


@_state_locked
def cmd_arms_next(args: argparse.Namespace) -> int:
    state = Path(args.state)
    try:
        session = _load(state)
        before = session.pending
        if session.paused:
            action = {"kind": "paused", "pending": session.pending}
        else:
            action = session.next_action()
            _save(state, session)
        if session.pending is not None and session.pending != before:
            _append_issued_event(session, session.pending)
        if not session.paused and session.awaiting_approval():
            action = {"kind": "waiting_approval", "action_key": session.action_key(),
                      "pending": action}
        _touch_run(session)
        print(json.dumps(action, ensure_ascii=False, indent=2))
    except (ExperimentError, LoopError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_STATE
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    return 0


@_state_locked
def cmd_arms_control(args: argparse.Namespace) -> int:
    state = Path(args.state)
    try:
        session = _load(state)
        if args.command == "pause":
            if session.phase == "done":
                raise ExperimentError("experiment has completed")
            session.paused = True
        elif args.command == "stop":
            session.stop()
        elif args.command == "resume":
            if session.stop_reason == "user_stop":
                raise ExperimentError("stopped experiment cannot resume")
            session.paused = False
        elif args.command == "approve":
            session.approve(args.action_key)
        if args.command != "status":
            _save(state, session)
            _append_event(session, "control", reason=args.command, control=args.command)
            _touch_run(session, **({"stop_reason": session.stop_reason}
                                   if args.command == "stop" else {}))
        print(json.dumps({"experiment": session.spec.id, "phase": session.phase,
                          "paused": session.paused,
                          "automation": session.automation,
                          "pending": session.pending,
                          "action_key": session.action_key(),
                          "waiting_approval": session.awaiting_approval()},
                         ensure_ascii=False, indent=2))
    except (ExperimentError, LoopError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_STATE
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    return 0


@_state_locked
def cmd_arms_apply(args: argparse.Namespace) -> int:
    state = Path(args.state)
    try:
        session = _load(state)
        pending = session.pending
        if pending is None:
            raise ExperimentError("no pending action; call next first")
        kind = pending["action"].get("kind")
        if args.kind and args.kind != kind:
            raise ExperimentError(f"pending action is {kind!r}, not {args.kind!r}")
        result = action_result(args, kind)
        action_id = pending["action"].get("action_id")
        if action_id is not None and "action_id" not in result:
            result["action_id"] = action_id
        before_ids = _candidate_ids(session)
        session.apply(pending, result)
        _save(state, session)
        _append_applied_event(session, pending, result, before_ids)
        _touch_run(session)
        print(json.dumps({"arm": pending["arm"], "applied": kind},
                         ensure_ascii=False, indent=2))
    except (ExperimentError, LoopError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_STATE
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    return 0


@_state_locked
def cmd_arms_drive(args: argparse.Namespace) -> int:
    """Run registered actions through real external executors, one at a time.

    Each executor receives the pending action as JSON on stdin and returns a JSON
    result on stdout. The state and a completed result receipt are written
    atomically so a restart does not repeat an already completed external call.
    """
    state = Path(args.state)
    receipt_path = Path(str(state) + ".action-result.json")
    try:
        from ..stage_runner import StageError, load_argv
        commands = {
            "target": load_argv(args.target_command) if args.target_command else None,
            "worker": load_argv(args.worker_command) if args.worker_command else None,
            "judge": load_argv(args.judge_command) if args.judge_command else None,
        }
        for actor, command in commands.items():
            if command is not None and (not command or not all(
                    isinstance(part, str) and part for part in command)):
                raise ExperimentError(f"{actor} command must be non-empty JSON argv")
        if not any(commands.values()):
            raise ExperimentError("at least one external executor command is required")
        if args.max_actions < 1 or args.timeout < 1:
            raise ExperimentError("max-actions and timeout must be positive")
        completed = 0
        while completed < args.max_actions:
            session = _load(state)
            if session.paused:
                status = "paused"
                break
            before_pending = session.pending
            pending = session.next_action()
            _save(state, session)
            if session.pending is not None and session.pending != before_pending:
                _append_issued_event(session, session.pending)
            _touch_run(session)
            if pending.get("kind") == "stop":
                status = "done"
                break
            if session.awaiting_approval():
                status = "waiting_approval"
                break
            action = pending["action"]
            actor = action.get("actor")
            if not actor:
                loop = get_loop(str(pending.get("loop") or ""))
                actor = action_actor(loop, str(action.get("kind") or ""))
            if not actor:
                raise ExperimentError(
                    f"action kind {action.get('kind')!r} has no registered actor")
            command = commands.get(actor)
            if command is None:
                status = "missing_executor:" + str(actor)
                break
            key = session.action_key()
            receipt = None
            if receipt_path.is_file():
                stored = json.loads(receipt_path.read_text(encoding="utf-8"))
                if stored.get("action_key") == key:
                    receipt = stored.get("result")
            if receipt is None:
                process = subprocess.run(command, cwd=args.cwd or None,
                                         input=json.dumps(pending, ensure_ascii=False),
                                         capture_output=True, text=True, encoding="utf-8",
                                         timeout=args.timeout, check=False)
                if process.returncode:
                    raise ExperimentError("external executor failed: " + process.stderr[-1500:])
                receipt = json.loads(process.stdout)
                if not isinstance(receipt, dict):
                    raise ExperimentError("external executor must return a JSON object")
                write_json_atomic(receipt_path, {"action_key": key, "result": receipt})
            if action.get("action_id") is not None and "action_id" not in receipt:
                receipt = {**receipt, "action_id": action["action_id"]}
            before_ids = _candidate_ids(session)
            session.apply(pending, receipt)
            _save(state, session)
            _append_applied_event(session, pending, receipt, before_ids)
            _touch_run(session)
            receipt_path.unlink(missing_ok=True)
            completed += 1
        else:
            status = "limit"
        print(json.dumps({"status": status, "applied": completed,
                          "pending": session.pending, "action_key": session.action_key()},
                         ensure_ascii=False, indent=2))
        return 0 if not status.startswith("missing_executor:") else EXIT_STATE
    except (ExperimentError, LoopError, StageError, OSError, ValueError,
            subprocess.SubprocessError) as exc:
        try:
            failed = _load(state)
            failed.automation["execution_error"] = str(exc)
            failed.paused = True
            _save(state, failed)
        except (OSError, ValueError, LoopError):
            pass
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_STATE


def _mean(scores: Dict[str, Any]) -> Optional[float]:
    values = [float(value) for value in scores.values()
              if isinstance(value, (int, float)) and not isinstance(value, bool)]
    if not values:
        return None
    return round(sum(values) / len(values), 9)


def _loop_version(loop_id: str) -> str:
    try:
        return get_loop(loop_id).version
    except LoopError:
        return ""


def _arm_round(arm: Dict[str, Any]) -> Dict[str, Any]:
    """每臂一行：算法、预算、停止原因与选中候选。逐动作日志留在 decisions.jsonl。"""
    loop_id = str(arm.get("loop") or "")
    return {
        "arm": str(arm.get("arm") or ""),
        "loop": loop_id,
        "run_id": str(arm.get("run_id") or ""),
        "algorithm_version": _loop_version(loop_id),
        "calls": arm.get("calls"),
        "worker_calls": arm.get("worker_calls"),
        "budget": dict(arm.get("budget") or {}),
        "stop_reason": str(arm.get("stop_reason") or ""),
        "best_id": arm.get("best_id"),
        "best_score": arm.get("best_score"),
        "eval_score": arm.get("eval_score"),
        "seed_digest": arm.get("seed_digest"),
        "search_details": {key: arm[key] for key in (
            "pareto", "search_samples", "select_stage", "propose_stage", "population", "accepted",
            "rejected", "epochs", "epoch", "phase", "batches_done", "active_id",
            "initial_score", "seed_score", "eval_role", "eval_scores", "eval_calls",
            "audit_units", "utilities", "shrink_queue", "shrink_threshold",
            "dev_samples", "train_samples",
        ) if key in arm},
    }


def _candidate_entry(arm: Dict[str, Any], candidate_id: str, parent: Any,
                     scores: Dict[str, Any], mean: Any, text: str,
                     files: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    files = files if isinstance(files, dict) else {}
    return {
        "arm": str(arm.get("arm") or ""),
        "run_id": str(arm.get("run_id") or ""),
        "candidate_id": candidate_id,
        "parent": parent,
        "scores": dict(scores),
        "mean_score": mean,
        "text_digest": content_digest(files, text) if (files or text) else None,
        "files": sorted(str(path) for path in files),
    }


def _arm_candidates(arm: Dict[str, Any]) -> List[Dict[str, Any]]:
    """列出该臂可交接的候选；没有文本的循环只记身份与分数，摘要留空。"""
    rows: List[Dict[str, Any]] = []
    raw = arm.get("candidates")
    if isinstance(raw, list) and raw:
        for item in raw:
            if not isinstance(item, dict):
                continue
            scores = {str(key): float(value)
                      for key, value in (item.get("scores") or {}).items()
                      if isinstance(value, (int, float)) and not isinstance(value, bool)}
            entry = _candidate_entry(
                arm, str(item.get("id") or ""), item.get("parent"),
                scores, _mean(scores), str(item.get("text") or item.get("skill") or ""),
                item.get("files") if isinstance(item.get("files"), dict) else {})
            if isinstance(item.get("feedback"), dict):
                entry["feedback"] = dict(item["feedback"])
            rows.append(entry)
        return rows
    history = arm.get("history")
    if isinstance(history, list) and history:
        # 这类循环的 result() 只给 id/parent/分数；选中候选的文本仍可从
        # best_skill 取到，其余候选的摘要留空，交接校验会因此拒绝关联。
        best_id = str(arm.get("best_id") or "")
        best_skill = str(arm.get("best_skill") or "")
        best_files = arm.get("best_files") if isinstance(arm.get("best_files"), dict) else {}
        for item in history:
            if not isinstance(item, dict):
                continue
            candidate_id = str(item.get("id") or "")
            text = best_skill if candidate_id and candidate_id == best_id else ""
            files = best_files if candidate_id == best_id else {}
            entry = _candidate_entry(
                arm, candidate_id, item.get("parent"), dict(item.get("scores") or {}),
                item.get("score"), text, files)
            if isinstance(item.get("decision"), dict):
                entry["decision"] = dict(item["decision"])
            rows.append(entry)
        return rows
    best_id = str(arm.get("best_id") or "")
    if best_id:
        entry = _candidate_entry(arm, best_id, None, dict(arm.get("scores") or {}),
                                     arm.get("best_score"),
                                     str(arm.get("best_skill") or ""),
                                     arm.get("best_files") if isinstance(arm.get("best_files"), dict) else {})
        if isinstance(arm.get("feedback"), dict):
            entry["feedback"] = dict(arm["feedback"])
        rows.append(entry)
    return rows


def _usage(arms: List[Dict[str, Any]]) -> Dict[str, Any]:
    values: Dict[str, Any] = {"target_runs": 0, "worker_calls": 0}
    tokens = 0
    tokens_known = bool(arms)
    for arm in arms:
        used = (arm.get("budget") or {}).get("used") or {}
        # 每臂跑完后在 dev/eval 上补评一遍，这项执行不在循环预算里，另加。
        values["target_runs"] += int(used.get("target_runs") or 0)
        values["target_runs"] += int(arm.get("eval_calls") or 0)
        values["worker_calls"] += int(used.get("worker_calls") or 0)
        if "tokens" in used:
            tokens += int(used.get("tokens") or 0)
        else:
            tokens_known = False
    if tokens_known:
        values["tokens"] = tokens
    missing = [] if tokens_known else ["tokens"]
    return {"values": values, "missing": missing}


def _trace_name(session: ExperimentSession) -> str:
    """实验配置包 manifest 里记录的短名；手写 spec 没有这份 manifest 时返回空。"""
    path = str((session.prep or {}).get("manifest") or "")
    if not path:
        return ""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("traceName") or "").strip() if isinstance(data, dict) else ""


def _search_record(session: ExperimentSession, result: Dict[str, Any]) -> Dict[str, Any]:
    """把一次已完成的搜索实验整理成一条 Store 记录的主体。

    预算、用量、候选与停止原因都从 ``result()`` 原样取，不重算分数。模型由外部
    驱动调用，记录里留空并标进 missing。
    """
    spec = session.spec
    arms = [arm for arm in (result.get("arms") or []) if isinstance(arm, dict)]
    rounds = [_arm_round(arm) for arm in arms]
    candidates: List[Dict[str, Any]] = []
    for arm in arms:
        candidates.extend(_arm_candidates(arm))
    usage = _usage(arms)
    primary = str(result.get("primary_arm") or "")
    primary_arm = next((arm for arm in arms if arm.get("arm") == primary),
                       arms[0] if arms else {})
    loop_id = str(primary_arm.get("loop") or "")
    record_source = dict(session.record_source)
    missing = ["model"] + list(usage.get("missing") or [])
    for key in ("actor", "purpose", "source_revision"):
        if not record_source.get(key):
            missing.append(key)
    record = {
        "target": spec.target,
        "component": spec.component,
        "composition": spec.composition,
        "scope_regions": list(spec.scope_regions),
        "primary_arm": primary,
        "stop_reason": str(result.get("stop_reason") or ""),
        "spec_snapshot": spec.to_dict(),
        "config_snapshot": dict(session.config_snapshot),
        "dataset": dict(session.dataset),
        "random_seed": spec.seed,
        "initial_candidate_digest": content_digest(spec.seed_files, spec.seed_text),
        "initial_candidate_files": sorted(spec.seed_files),
        "algorithm": {"id": loop_id, "version": _loop_version(loop_id)},
        "model": {"id": "", "revision": ""},
        "budget": {str(arm.get("arm") or ""): dict(arm.get("budget") or {})
                   for arm in arms},
        "usage": usage,
        "rounds": rounds,
        "candidates": candidates,
        "missing": missing,
    }
    trace_name = _trace_name(session)
    if trace_name:
        record["trace_name"] = trace_name
    for key in ("actor", "purpose", "source_revision"):
        if record_source.get(key):
            record[key] = str(record_source[key])
    if session.prep:
        # 记录与实验配置包的对应关系：面板据此从记录反查实验配置包。
        record["prep"] = {key: session.prep.get(key) for key in
                          ("id", "bundle", "manifest", "spec", "started_at")}
    return record


@_state_locked
def cmd_arms_result(args: argparse.Namespace) -> int:
    try:
        session = _load(Path(args.state))
        result = session.result()
        if result.get("done") and not args.no_record:
            event = open_store(evolve_base(args)).record_search(
                _search_record(session, result),
                experiment_id=session.spec.id,
                run_id=str(result.get("run_id") or ""),
            )
            print(f"search record: {event.get('event_id')}", file=sys.stderr)
            try:
                _update_run_registration(session, event, result)
            except OSError as exc:
                print(f"warning: 运行登记文件没有更新：{exc}", file=sys.stderr)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ExperimentError, LoopError, RSIStoreError, RecordError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_STATE
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    return 0


def register(experiment_subparsers: argparse._SubParsersAction) -> None:
    arms = experiment_subparsers.add_parser(
        "arms", help="多组对照/顺序链组合实验：init / next / apply / result")
    sub = arms.add_subparsers(dest="arms_command", required=True)

    init = sub.add_parser("init", help="按 spec 新建实验状态")
    init.add_argument("--spec", required=True, help="实验 spec YAML")
    init.add_argument("--state", required=True, help="状态 JSON 路径")
    init.add_argument("--seed-file", default=None, help="覆盖 spec 的 seed 文本")
    init.add_argument("--records", default=None, help="决策记录 JSONL；默认 <state>.decisions.jsonl")
    init.add_argument("--root", default=None, help="策略根目录（默认当前目录）")
    init.add_argument("--policy", default=None, help="显式策略文件")
    init.add_argument("--profile", default=None)
    init.add_argument("--pipeline", default=None)
    init.add_argument("--actor", default=None, help="执行者（写进搜索记录，必填才记）")
    init.add_argument("--purpose", default=None, help="本次搜索目的（写进搜索记录）")
    init.add_argument("--source-revision", default=None,
                      help="起始提交（默认取 --root 或当前目录的 HEAD；取不到就不记）")
    init.add_argument("--overwrite", action="store_true")
    init.add_argument("--automation-mode", choices=("manual", "assisted", "automatic"),
                      default="manual")
    init.add_argument("--max-seconds", type=float, default=None)
    init.add_argument("--target-score", type=float, default=None)
    init.add_argument("--approve-kind", action="append", default=[],
                      help="半自动运行中需审批的动作 kind，可重复指定")
    init.set_defaults(func=cmd_arms_init)

    nxt = sub.add_parser("next", help="取下一个 {arm, loop, action}")
    nxt.add_argument("--state", required=True)
    nxt.set_defaults(func=cmd_arms_next)

    heartbeat = sub.add_parser("heartbeat", help="刷新运行心跳，不改变实验状态")
    heartbeat.add_argument("--state", required=True)
    heartbeat.set_defaults(func=cmd_arms_heartbeat)

    for name in ("status", "pause", "resume", "approve", "stop"):
        control = sub.add_parser(name, help="查看或控制实验运行状态")
        control.add_argument("--state", required=True)
        if name == "approve":
            control.add_argument("--action-key", required=True)
        control.set_defaults(func=cmd_arms_control, command=name)

    apply_p = sub.add_parser("apply", help="按动作回写结果")
    apply_p.add_argument("--state", required=True)
    add_action_result_args(apply_p)
    apply_p.set_defaults(func=cmd_arms_apply)

    drive = sub.add_parser("drive", help="用外部执行命令推进已初始化实验")
    drive.add_argument("--state", required=True)
    drive.add_argument("--target-command", default="", help="目标评估器 JSON argv")
    drive.add_argument("--worker-command", default="", help="优化 Worker JSON argv")
    drive.add_argument("--judge-command", default="", help="判分器 JSON argv")
    drive.add_argument("--cwd", default=None, help="外部命令的工作目录")
    drive.add_argument("--timeout", type=float, default=600)
    drive.add_argument("--max-actions", type=int, default=1)
    drive.set_defaults(func=cmd_arms_drive)

    result = sub.add_parser("result", help="输出每组结果与主组读数")
    result.add_argument("--state", required=True)
    result.add_argument("--root", default=None,
                        help="检出根（默认当前目录；决定搜索记录写进哪个 store）")
    result.add_argument("--no-record", action="store_true",
                        help="只读结果，不写搜索实验记录")
    result.set_defaults(func=cmd_arms_result)
