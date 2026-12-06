"""冻结包的 CLI 驱动：复用 ExperimentSession，Web 不调度任务。"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import uuid
import yaml

from ..experiment_session import init_session, ExperimentSession
from ..loops.baseline import BaselineLoop
from ..experiments import validate_experiment
from .context import Workspace, WorkspaceError, write_text_atomic, dump_yaml
from .integrity import exclusive, file_sha, digest
from . import package as packages
from . import package_lifecycle as lifecycle

MARKER = "<!-- RSI-FUNCTIONAL-STEP -->"


def _semantic_state(value):
    """只排除计量中的墙钟；算法输入、状态、用量及动作必须逐项一致。"""
    if isinstance(value, list):
        return [_semantic_state(item) for item in value]
    if isinstance(value, dict):
        return {key: _semantic_state(item) for key, item in value.items()
                if key not in ("started", "finished", "wall_clock_ms")}
    return value


def _initial_session(ws, directory, manifest, run_id):
    seed = (manifest.get("seed") or {}).get("file")
    return init_session(str(directory / "experiment.yaml"),
                        seed_file=str(directory / seed) if seed else None,
                        run_id=run_id, root=str(ws.root))


def _sample(directory, action):
    if action["kind"] != "evaluate":
        return {}
    path = directory / "samples" / (str(action["sample_id"]) + ".yaml")
    if not path.resolve().is_relative_to((directory / "samples").resolve()):
        raise WorkspaceError("E_SAMPLE", "样本路径越界")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _replay(ws, directory, manifest, run_id, stored):
    """从冻结输入重放功能动作；不把可编辑的 State 当成执行证据。"""
    replay = _initial_session(ws, directory, manifest, run_id)
    history = stored.get("action_history") or []
    actions_path = directory / "actions.json"
    if actions_path.is_file() and json.loads(actions_path.read_text(encoding="utf-8")) != history:
        raise WorkspaceError("E_EXECUTION_EVIDENCE", "动作日志与状态不一致")
    try:
        for entry in history:
            pending = replay.next_action()
            if pending.get("kind") == "stop" or pending != entry["pending"]:
                raise ValueError("动作与冻结状态机不一致")
            measured = functional_action(pending["action"], _sample(directory, pending["action"]))
            if measured != entry["result"]:
                raise ValueError("动作输出与功能 Evaluator/Proposer 不一致")
            replay.apply(pending, measured)
            if _semantic_state(replay.action_history[-1]) != _semantic_state(entry):
                raise ValueError("候选状态与动作输出不一致")
        if stored.get("pending") is not None or stored.get("phase") == "done":
            replay.next_action()
        if _semantic_state(replay.to_dict()) != _semantic_state(stored):
            raise ValueError("恢复状态不是冻结输入与动作的推导结果")
        if stored.get("phase") == "done" and not history:
            raise ValueError("缺少实验执行动作")
    except (KeyError, ValueError, TypeError) as exc:
        raise WorkspaceError("E_EXECUTION_EVIDENCE", str(exc)) from exc
    return ExperimentSession.from_dict(stored)


def functional_action(action, sample):
    """公开的确定性功能驱动；不读取或推测业务 Ground Truth。"""
    if action["kind"] == "evaluate":
        config = (sample.get("input") or {}).get("functional") or {}
        if config.get("schema") != "rsi-functional-count-v1":
            raise WorkspaceError("E_FUNCTIONAL_SAMPLE", "功能驱动只接受显式功能材料，不能给业务样本伪评分")
        generation = action["skill"].count(MARKER)
        required = config.get("requiredGeneration")
        if type(required) is not int or required < 1:
            raise WorkspaceError("E_FUNCTIONAL_SAMPLE", "功能材料缺少确定的计数规则")
        return {"score": int(generation >= required),
                "feedback": f"functional: generation={generation}; required={required}",
                "usage": {"tokens": 0, "elapsed_ms": 0, "api_cost_usd": 0}}
    if action["kind"] == "reflect":
        return {"text": action["skill"] + "\n" + MARKER + "\n",
                "usage": {"tokens": 0, "elapsed_ms": 0, "api_cost_usd": 0}}
    raise WorkspaceError("E_FUNCTIONAL_ACTION", "功能驱动不支持动作：" + str(action.get("kind")))


def _result_payload(session, manifest, before, after):
    run_id = session.run_id
    arms = session.result()["arms"]
    primary = next((a for a in arms if a["arm"] == session.spec.primary_arm), arms[-1])
    ids = sorted(after)
    experiment = validate_experiment({
        "target_kind": session.spec.target, "target_component": session.spec.component,
        "algorithm": primary["loop"], "algorithm_version": "functional-driver-v1",
        "execution": "library", "eval_profile_id": "arena", "eval_ready": True,
        "exploratory": True, "decision": "insufficient", "samples": ids,
        "summary": "确定性功能验收 · " + run_id,
        "baseline": {"score": sum(before.values()) / len(ids), "samples": ids, "per_sample": before},
        "candidate": {"score": sum(after.values()) / len(ids), "samples": ids, "per_sample": after},
        "seed": session.spec.seed, "budget": {a.name: a.budget for a in session.spec.arms},
    })
    payload = {
        "runId": run_id,
        "proposal": {"id": "P-" + run_id, "target": session.spec.target,
                     "component": session.spec.component, "status": "evaluated",
                     "summary": "Functional run output; no release authorization"},
        "experiment": experiment,
        "conclusion": {"decision": "insufficient", "reason": "确定性功能验收，不证明模型效果或正式 Gate 通过",
                       "cost": {"functional": True},
                       "metrics": {"functional": True, "arms": arms,
                                   "cost_dimensions": {"tokens": {"baseline": 0, "candidate": sum((a.get("measurements") or {}).get("tokens") or 0 for a in arms)}}}},
        "tasks": {"samples": [{"id": sid} for sid in ids]},
        "collected": {"arms": {"baseline": ids, "candidate": ids}},
        "decision": "insufficient",
        "inputs": copy.deepcopy(manifest["snapshot"]),
    }
    return payload


def verify_run(ws, run_id, package_id, package_digest, payload):
    directory = ws.runtime_path("runs", run_id)
    path = directory / "run.yaml"
    meta = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if (meta.get("status") not in ("completed", "recorded") or
            meta.get("parentPackageId") != package_id or
            meta.get("parentPackageDigest") != package_digest or
            meta.get("resultDigest") != packages._record_digest(payload)):
        raise WorkspaceError("E_EXECUTION_EVIDENCE", "缺少已完成 Run 或 Package/结果绑定不一致")
    required = {"state.json", "actions.json", "results.json"}
    if not required.issubset(meta.get("evidence") or {}):
        raise WorkspaceError("E_EXECUTION_EVIDENCE", "运行证据清单不完整")
    for name in meta["evidence"]:
        if Path(name).name != name:
            raise WorkspaceError("E_EXECUTION_EVIDENCE", "证据路径越界")
        file = directory / name
        if not file.is_file() or file_sha(file) != (meta.get("evidence") or {}).get(name):
            raise WorkspaceError("E_EXECUTION_EVIDENCE", "运行证据缺失或变化：" + name)
    state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
    if state.get("phase") != "done" or state.get("run_id") != run_id:
        raise WorkspaceError("E_EXECUTION_EVIDENCE", "状态未完成或 Run ID 不符")
    checked = packages.verify_package(ws, package_id)
    manifest = checked["manifest"]
    for rel, expected in manifest["files"].items():
        if not (directory / rel).is_file() or file_sha(directory / rel) != expected:
            raise WorkspaceError("E_EXECUTION_EVIDENCE", "运行冻结输入已变化：" + rel)
    session = _replay(ws, directory, manifest, run_id, state)
    arms = session.result()["arms"]
    if not arms or len(arms) != len(session.spec.arms):
        raise WorkspaceError("E_EXECUTION_EVIDENCE", "完成状态缺少 Arm")
    metrics = ((payload.get("conclusion") or {}).get("metrics") or {})
    if (_semantic_state(metrics.get("arms")) != _semantic_state(arms) or
            payload.get("decision") != "insufficient" or not meta.get("functional")):
        raise WorkspaceError("E_EXECUTION_EVIDENCE", "结果与已重放状态不一致")
    primary = next((a for a in arms if a["arm"] == session.spec.primary_arm), arms[-1])
    after = primary.get("eval_scores") or primary.get("scores") or {}
    before = {sid: functional_action({"kind": "evaluate", "skill": session.spec.seed_text},
                                    _sample(directory, {"kind": "evaluate", "sample_id": sid}))["score"]
              for sid in after}
    experiment = payload.get("experiment") or {}
    for key, expected in (("baseline", before), ("candidate", after)):
        actual = experiment.get(key) or {}
        if not expected or actual.get("per_sample") != expected or actual.get("score") != sum(expected.values()) / len(expected):
            raise WorkspaceError("E_EXECUTION_EVIDENCE", "逐样本结果与实际动作不一致")
    if payload != _result_payload(session, manifest, before, after):
        raise WorkspaceError("E_EXECUTION_EVIDENCE", "结果身份、配置、预算或证据与实际运行不一致")
    return meta


def execute(ws: Workspace, package_id="", run_id="", driver="functional"):
    if driver != "functional":
        raise WorkspaceError("E_DRIVER", "当前自动驱动仅提供明确标记的 functional；真实模型按原有 arms CLI 驱动")
    if not run_id:
        run = lifecycle.rerun_plan(ws, package_id)
        run_id = run["runId"]
    directory = ws.runtime_path("runs", run_id)
    with exclusive(ws.runtime_path("locks", "run-" + run_id + ".lock")):
        meta_path = directory / "run.yaml"
        if not meta_path.is_file():
            raise WorkspaceError("E_RUN", "Run 不存在")
        meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
        package_id = meta["parentPackageId"]
        checked = packages.verify_package(ws, package_id)
        if meta["parentPackageDigest"] != checked["digest"]:
            raise WorkspaceError("E_RUN", "原包摘要已变化")
        manifest = checked["manifest"]
        for rel, expected in manifest["files"].items():
            path = directory / rel
            if not path.is_file() or file_sha(path) != expected:
                raise WorkspaceError("E_RUN", "Run 输入已变化：" + rel)
        if meta.get("status") in ("completed", "recorded"):
            payload = json.loads((directory / "results.json").read_text(encoding="utf-8"))
            verify_run(ws, run_id, package_id, checked["digest"], payload)
            recorded = packages.record_result(ws, payload, origin="execution", package_id=package_id)
            state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
            return {**recorded, "runPath": str(directory),
                    "result": ExperimentSession.from_dict(state).result(), "functional": True}
        state_path = directory / "state.json"
        if state_path.is_file():
            session = _replay(ws, directory, manifest, run_id,
                              json.loads(state_path.read_text(encoding="utf-8")))
            if session.run_id != run_id:
                raise WorkspaceError("E_RUN", "恢复状态属于其他 Run")
        else:
            session = _initial_session(ws, directory, manifest, run_id)
        meta.update(status="running", functional=True, driver=driver)
        write_text_atomic(meta_path, dump_yaml(meta))
        try:
            while True:
                pending = session.next_action()
                write_text_atomic(state_path, json.dumps(session.to_dict(), ensure_ascii=False, indent=2))
                if pending.get("kind") == "stop":
                    break
                action = pending["action"]
                sample = {}
                if action["kind"] == "evaluate":
                    sid = str(action["sample_id"])
                    sample_path = directory / "samples" / (sid + ".yaml")
                    if not sample_path.resolve().is_relative_to((directory / "samples").resolve()):
                        raise WorkspaceError("E_SAMPLE", "样本路径越界")
                    sample = yaml.safe_load(sample_path.read_text(encoding="utf-8"))
                result = functional_action(action, sample)
                session.apply(pending, result)
                write_text_atomic(state_path, json.dumps(session.to_dict(), ensure_ascii=False, indent=2))
                write_text_atomic(directory / "actions.json", json.dumps(session.action_history, ensure_ascii=False, indent=2))
            result = session.result()
            if not result.get("done"):
                raise WorkspaceError("E_RUN", "算法状态未完成")
            arms = result["arms"]
            if not arms:
                raise WorkspaceError("E_RUN", "没有已完成 Arm")
            primary = next((a for a in arms if a["arm"] == result.get("primary_arm")), arms[-1])
            native = primary.get("loop_state") or {}
            candidates = native.get("candidates") or []
            baseline_scores = (candidates[0].get("scores") if candidates else {}) or {}
            candidate_scores = primary.get("eval_scores") or primary.get("scores") or {}
            ids = sorted(candidate_scores)
            if ids and not all(sid in baseline_scores for sid in ids):
                baseline = BaselineLoop(seed_skill=session.spec.seed_text, samples=ids,
                                        target=session.spec.target, component=session.spec.component)
                review_actions = []
                while True:
                    action = baseline.next_action()
                    if action["kind"] == "stop":
                        break
                    sample = yaml.safe_load((directory / "samples" / (action["sample_id"] + ".yaml")).read_text(encoding="utf-8"))
                    measured = functional_action(action, sample)
                    baseline.apply(action, measured)
                    review_actions.append({"action": action, "result": measured})
                baseline_scores = baseline.result()["scores"]
                write_text_atomic(directory / "seed-review.json", json.dumps({"state": baseline.to_dict(), "actions": review_actions}, ensure_ascii=False))
            if not ids or not all(sid in baseline_scores for sid in ids):
                raise WorkspaceError("E_RESULT", "缺少同样本基线评分")
            before = {sid: baseline_scores[sid] for sid in ids}
            after = {sid: candidate_scores[sid] for sid in ids}
            payload = _result_payload(session, manifest, before, after)
            write_text_atomic(directory / "results.json", json.dumps(payload, ensure_ascii=False, indent=2))
            meta.update(status="completed", resultDigest=packages._record_digest(payload),
                        consumed={"packageDigest": checked["digest"], "spec": session.spec.to_dict(),
                                  "seedSha256": file_sha(directory / manifest["seed"]["file"])},
                        evidence={name: file_sha(directory / name) for name in ("state.json", "actions.json", "results.json")})
            write_text_atomic(meta_path, dump_yaml(meta))
            if (directory / "seed-review.json").is_file():
                meta["evidence"]["seed-review.json"] = file_sha(directory / "seed-review.json")
                write_text_atomic(meta_path, dump_yaml(meta))
            recorded = packages.record_result(ws, payload, origin="execution", package_id=package_id)
            write_text_atomic(directory / "recorded.json", json.dumps({"experiment_id": recorded["experimentId"]}))
            return {**recorded, "runPath": str(directory), "result": result, "functional": True}
        except Exception as exc:
            meta.update(status="failed", error=str(exc))
            write_text_atomic(meta_path, dump_yaml(meta))
            raise
