# -*- coding: utf-8 -*-
"""实验执行包：把一次实验的配置、种子、样本、约束与入口写成可交付目录。

包只用现有目录与结构：ExperimentSpec 仍是实验描述，命令仍是 ``evolve.py`` 的
``loop`` / ``experiment arms``，结果仍写回 RSIStore。工作区不引入新的调度器。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .context import (Workspace, WorkspaceError, dump_yaml, now_iso, sha256_text,
                      write_text_atomic)
from .config import effective_config
from .dataset import inspect_dataset
from .materials import material_status
from .protocol import build_protocol
from .seeds import materialize_seed

PACKAGE_SCHEMA = "rsi-experiment-package-v1"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


def _draft_id(draft: Dict[str, Any]) -> str:
    raw = str(draft.get("id") or "").strip()
    if raw:
        if not NAME_RE.match(raw):
            raise WorkspaceError("E_ARGS", "草稿 id 只接受字母、数字与 . _ -")
        return raw
    payload = json.dumps(draft, sort_keys=True, ensure_ascii=False)
    return "pkg-" + sha256_text(payload)[:12]


def _arm_spec(draft: Dict[str, Any], descriptor: Any,
              effective: Dict[str, Any], selection: Dict[str, List[str]]) -> Dict[str, Any]:
    arms: List[Dict[str, Any]] = []
    eval_ids = selection.get("eval") or []
    is_control = descriptor.kind == "control"
    if not is_control:
        arms.append({
            "name": "control",
            "loop": "baseline",
            "recipe": "control",
            "budget": {"target_runs": max(1, len(eval_ids))},
        })
    arm: Dict[str, Any] = {
        "name": "control" if is_control else "candidate",
        "loop": descriptor.loop,
        "params": dict((draft.get("override") or {}).get("params") or {}),
        "budget": dict((draft.get("override") or {}).get("budget") or {}),
    }
    if descriptor.recipe:
        arm["recipe"] = descriptor.recipe
    arms.append(arm)
    spec = {
        "id": _draft_id(draft) if not is_control else _draft_id(draft) + "-control",
        "target": draft.get("target"),
        "component": draft.get("component"),
        "composition": "parallel",
        "samples": {role: list(ids) for role, ids in selection.items() if ids},
        "seed_text": "",
        "seed": int((draft.get("override") or {}).get("seed") or 0),
        "arms": arms,
    }
    if not is_control:
        spec["primary_arm"] = "candidate"
    if eval_ids:
        spec["eval_role"] = "eval"
    return spec


def _validate_spec(spec: Dict[str, Any]) -> List[str]:
    from ..experiment_spec import ExperimentSpec, ExperimentSpecError
    try:
        ExperimentSpec.from_dict(spec).validate()
    except (ExperimentSpecError, ValueError) as exc:
        return [str(exc)]
    return []


def _protocol_markdown(protocol: Dict[str, Any]) -> str:
    lines = ["# 实验约束", ""]
    for kind, title in (("enforced", "程序强制执行"), ("instruction", "执行者需要遵守"),
                        ("review", "需要人工审核")):
        rows = [item for item in protocol["items"] if item["kind"] == kind]
        lines.append(f"## {title}")
        lines.append("")
        if not rows:
            lines.append("（没有这一类条目）")
            lines.append("")
            continue
        for item in rows:
            lines.append(f"- **{item['title']}**：{item['detail']}")
            lines.append(f"  来源：`{item['source']}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _task_markdown(draft: Dict[str, Any], descriptor: Any, pkg: Path,
                   spec: Optional[Dict[str, Any]], protocol: Dict[str, Any],
                   sample_ids: Dict[str, List[str]], store_path: str = "",
                   config_files: Optional[Dict[str, str]] = None) -> str:
    commands = descriptor.execution
    lines = [
        "# 实验任务",
        "",
        f"执行 {descriptor.title} 的一次小规模实验，遵守本包内的约束，把结果写回 RSIStore。",
        "",
        "## 输入",
        "",
        f"- 算法：{descriptor.id}（{descriptor.family}，版本 {descriptor.version or '未标注'}）",
        f"- 优化对象：{draft.get('target')} · {draft.get('component')}",
        f"- 目标：{draft.get('goal') or '未填写'}",
        f"- 种子：`seed/`（摘要见 `seed/seed.json`）",
        f"- 样本：" + ("`samples.json`（角色：" + "、".join(
            f"{role} {len(ids)}" for role, ids in sample_ids.items() if ids) + "）"
            if any(sample_ids.values()) else
            "由算法场景提供（见 `config/` 下的场景配置），不在样本库选择"),
        f"- 生效配置：`effective-config.json`；完整差异见 `package.yaml`",
        "",
        "## 执行入口",
        "",
    ]
    spec_path = str((pkg / "experiment.yaml").resolve()).replace("\\", "/")
    state_path = str((pkg / "state.json").resolve()).replace("\\", "/")
    seed_path = _seed_path(pkg)
    if descriptor.family == "loop" and spec is not None:
        init = (commands["multiArm"]
                .replace("<spec.yaml>", spec_path)
                .replace("<state.json>", state_path))
        if seed_path:
            init += " --seed-file " + seed_path
        lines += [
            "```bash",
            "# 从仓库根执行，命令里的 Python 入口按仓库根解析。",
            "# 1. 建多臂实验状态（control 与 candidate 用同一组评估样本）",
            init,
            "",
            "# 2. 反复取动作；evaluate 用同一评测面评分，reflect 由 worker 子代理完成",
            f"python3 scripts/evolve.py experiment arms next --state {state_path}",
            f"python3 scripts/evolve.py experiment arms apply --state {state_path} "
            "--score 1 --feedback '<失败原因>'",
            "",
            "# 3. 读结果",
            f"python3 scripts/evolve.py experiment arms result --state {state_path}",
            "```",
            "",
            "具体动作字段以 `next` 返回为准；`apply` 的参数按该动作的 required 字段回写。"
            "动作协议见 `scripts/evolve/experiment_session.py`。",
        ]
    else:
        run_cmd = str(commands.get("run") or commands.get("init")
                      or "# 见 package.yaml execution")
        if config_files:
            first = next(iter(config_files.values()), "")
            if first:
                run_cmd = run_cmd.replace(
                    "{config}", str((pkg / first).resolve()).replace("\\", "/"))
        run_cmd = run_cmd.replace("{label}", str(draft.get("id") or "workspace"))
        lines += [
            "这个算法不是 `LoopSpec`，不能写进 `experiment arms` 的臂。按它自己的入口执行：",
            "",
            "```bash",
            run_cmd,
            "```",
            "",
            "它仍要把比较结果写回同一个 RSIStore；入口带 `--record` 时由它自己写回。",
            "标题前缀是本次草稿 id，用来区分这次执行与历史导入；下面的 results 模板只用于手工补记录。",
        ]
    lines += [
        "",
        "## 约束",
        "",
    ]
    for item in protocol["items"]:
        if item["kind"] == "instruction":
            lines.append(f"- {item['title']}：{item['detail']}")
    lines += [
        "",
        "程序强制的条目见 `protocol.md`；不要修改评分器、样本与知识内容来取得更好读数。",
        "",
        "## 结果回写",
        "",
        "把结果填进 `results.template.json`，再执行：",
        "",
        "```bash",
        "python3 scripts/rsi_workspace.py record --file results.json",
        "```",
        "",
        "要求：",
        "",
        "- `baseline` 与 `candidate` 必须评同一组样本；逐样本只收 0/1。",
        "- 缺样本、缺成本或没跑完时把 `decision` 写成 `insufficient`，并在 `conclusion.reason` 写明缺什么。",
        "- 没测到的值写 `null` 或省略，不要填 0；Observatory 会把缺失显示为未知。",
        f"- 记录目录：`{store_path or 'RSIStore 默认目录'}`；执行机与记录机不同时，用 `--base` 指到同一份。",
        "",
        "## 复现",
        "",
        f"- 包内配置是生成时的快照；命令仍从仓库根执行。",
        f"- 包摘要：`{sha256_text(json.dumps(draft, sort_keys=True, ensure_ascii=False))[:16]}`",
        "",
    ]
    return "\n".join(lines)


def _seed_path(pkg: Path) -> str:
    seed_dir = pkg / "seed"
    if seed_dir.is_dir():
        for path in sorted(seed_dir.glob("candidate.*")):
            return str(path.resolve()).replace("\\", "/")
    return ""


def build_package(ws: Workspace, draft: Dict[str, Any]) -> Dict[str, Any]:
    algorithm_id = str(draft.get("algorithm") or "").strip()
    if not algorithm_id:
        raise WorkspaceError("E_ARGS", "draft.algorithm is required")
    descriptor = ws.algorithm(algorithm_id)
    target = str(draft.get("target") or "").strip()
    component = str(draft.get("component") or "").strip()
    if not target:
        raise WorkspaceError("E_ARGS", "draft.target is required")
    if not component:
        raise WorkspaceError("E_ARGS", "draft.component is required")
    selection = draft.get("samples") or {}
    requires_samples = bool(descriptor.capabilities.get("requiresSamples", True))
    if requires_samples and (not isinstance(selection, dict) or not any(selection.values())):
        raise WorkspaceError("E_ARGS", "至少选择一组实验样本")
    if not isinstance(selection, dict):
        raise WorkspaceError("E_ARGS", "samples 必须是 角色→样本 id 列表 的对象")

    override = draft.get("override") or {}
    effective = effective_config(ws, algorithm_id, override=override,
                                 recipe=str(draft.get("recipe") or ""),
                                 target=target, component=component)
    dataset = inspect_dataset(ws, selection, target=target, algorithm=algorithm_id)
    materials = material_status(ws, descriptor, draft, dataset)
    protocol = build_protocol(ws, algorithm_id, target, component, effective, override)

    blocking: List[str] = []
    blocking.extend(effective["validation"]["errors"])
    blocking.extend(f"{row['id']}: {row['detail']}" for row in dataset["checks"]
                    if row["level"] == "error")
    blocking.extend(row["label"] + "：" + (row["statusDetail"] or row["nextAction"])
                    for row in materials["materials"] if row["status"] == "missing")
    seed = draft.get("seed") or {}
    if not seed and descriptor.material("seed") and descriptor.material("seed").state == "required":
        blocking.append("没有选种子候选")

    pkg_id = _draft_id(draft)
    pkg_dir = ws.runtime_path("packages", pkg_id)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    seed_meta = materialize_seed(ws, seed, pkg_dir) if seed else None

    spec = None
    spec_errors: List[str] = []
    if descriptor.family == "loop":
        spec = _arm_spec(draft, descriptor, effective, selection)
        spec_errors = _validate_spec(spec)
        if spec_errors:
            blocking.extend(spec_errors)

    sample_rows = []
    store = ws.sample_store()
    for role, ids in selection.items():
        for sample_id in ids:
            path = store.path_for(sample_id)
            if not path.is_file():
                path = store.core_path_for(sample_id)
            sample_rows.append({"id": sample_id, "role": role,
                                "path": ws.rel(path) if path.is_file() else ""})

    manifest = {
        "schema": PACKAGE_SCHEMA,
        "id": pkg_id,
        "createdAt": now_iso(),
        "root": str(ws.root),
        "base": str(ws.base),
        "algorithm": descriptor.to_dict(),
        "target": target,
        "component": component,
        "goal": draft.get("goal") or "",
        "recipe": draft.get("recipe") or descriptor.recipe,
        "configFiles": [
            item["path"] for item in (
                descriptor.execution.get("configFiles")
                if isinstance(descriptor.execution, dict) else []) or []
            if isinstance(item, dict) and isinstance(item.get("path"), str)
        ],
        "seed": seed_meta,
        "samples": sample_rows,
        "selection": {role: list(ids) for role, ids in selection.items()},
        "effective": effective,
        "protocol": protocol,
        "materials": materials,
        "dataset": {"summary": dataset["summary"], "verdict": dataset["verdict"]},
        "experimentSpec": spec,
        "blocking": blocking,
        "ready": not blocking,
        "commands": {
            "init": "python3 scripts/rsi_workspace.py package --draft <draft.json>",
            "record": "python3 scripts/rsi_workspace.py record --file results.json",
        },
    }
    manifest["digest"] = sha256_text(json.dumps(manifest, sort_keys=True, ensure_ascii=False))

    files: List[str] = []

    def write(rel: str, text: str) -> None:
        path = pkg_dir / rel
        write_text_atomic(path, text)
        files.append(rel)

    write("package.yaml", dump_yaml(manifest))
    write("effective-config.json", json.dumps(effective, ensure_ascii=False, indent=2) + "\n")
    write("protocol.md", _protocol_markdown(protocol))
    write("materials.json", json.dumps(materials, ensure_ascii=False, indent=2) + "\n")
    write("dataset-checks.json", json.dumps(dataset, ensure_ascii=False, indent=2) + "\n")
    write("samples.json", json.dumps(sample_rows, ensure_ascii=False, indent=2) + "\n")
    global_cfg = ws.global_config_path
    if global_cfg.is_file():
        write("config/sleuth.config.yaml", global_cfg.read_text(encoding="utf-8"))
    recipe_cfg = effective.get("recipe")
    if recipe_cfg and recipe_cfg.get("path"):
        path = Path(recipe_cfg["path"])
        if path.is_file():
            write("config/recipe.yaml", path.read_text(encoding="utf-8"))
    config_files: Dict[str, str] = {}
    raw_config_files = (descriptor.execution.get("configFiles")
                        if isinstance(descriptor.execution, dict) else None)
    for item in raw_config_files or []:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        source = ws.inside_root(item["path"])
        if not source.is_file():
            continue
        rel = "config/" + source.name
        write(rel, source.read_text(encoding="utf-8"))
        config_files[item["path"]] = rel
    agent_task = _task_markdown(
        draft, descriptor, pkg_dir, spec, protocol,
        {role: ids for role, ids in selection.items()}, str(ws.store().path),
        config_files)
    write("AGENT-TASK.md", agent_task)
    if spec is not None:
        write("experiment.yaml", dump_yaml(spec))
    write("results.template.json", _result_template(draft, descriptor, sample_rows) + "\n")
    write("run.md", _run_markdown(draft, descriptor, spec))

    return {
        "schema": PACKAGE_SCHEMA,
        "id": pkg_id,
        "path": str(pkg_dir),
        "relative": ws.rel(pkg_dir),
        "digest": manifest["digest"],
        "ready": not blocking,
        "blocking": blocking,
        "files": files,
        "agentTask": agent_task,
        "manifest": manifest,
    }


def _run_markdown(draft: Dict[str, Any], descriptor: Any,
                  spec: Optional[Dict[str, Any]]) -> str:
    lines = [
        "# 执行步骤",
        "",
        "1. 从仓库根进入本包目录（命令里的相对路径按仓库根解析）。",
        "2. 检查 `package.yaml` 的 `blocking` 为空、`ready: true`。",
        "3. 按 `AGENT-TASK.md` 的入口执行；算法内部怎么搜索不改，只按接口回写。",
        "4. 填 `results.template.json`，用 `record` 写回 RSIStore。",
        "5. 在 Observatory 打开这条实验，核对样本数、分数与成本。",
        "",
        "## ExperimentSpec",
        "",
        "```yaml",
        dump_yaml(spec) if spec is not None else "（本算法不使用 ExperimentSpec）",
        "```",
        "",
    ]
    return "\n".join(lines)


def _result_template(draft: Dict[str, Any], descriptor: Any,
                     sample_rows: List[Dict[str, Any]]) -> str:
    by_role: Dict[str, List[str]] = {}
    for row in sample_rows:
        by_role.setdefault(row["role"], []).append(row["id"])
    ids = sorted({row["id"] for row in sample_rows})
    template = {
        "proposal": {
            "id": "P-<生成或沿用>",
            "target": draft.get("target"),
            "component": draft.get("component"),
            "summary": draft.get("goal") or "",
            "artifact_kind": "skill" if draft.get("target") == "skill" else
                             "knowledge" if draft.get("target") == "knowledge" else "code",
            "expected": "",
            "risk": "",
            "rollback": "",
            "status": "evaluated",
        },
        "experiment": {
            "target_kind": draft.get("target"),
            "target_component": draft.get("component"),
            "algorithm": descriptor.id,
            "algorithm_version": descriptor.version or "unknown",
            "execution": "manual",
            "eval_profile_id": (effective_profile(draft) or ""),
            "eval_ready": True,
            "exploratory": True,
            "decision": "insufficient",
            "summary": draft.get("goal") or "",
            "samples": ids,
            "baseline": {"score": None, "samples": ids,
                         "per_sample": {sid: None for sid in ids}},
            "candidate": {"score": None, "samples": ids,
                          "per_sample": {sid: None for sid in ids}},
            "proposal": "P-<生成或沿用>",
        },
        "conclusion": {"decision": "insufficient", "reason": "", "b": None, "c": None,
                       "n": len(ids)},
        "tasks": {"samples": [{"id": sample_id} for sample_id in ids]},
        "collected": {"arms": {"baseline": list(ids), "candidate": list(ids)}},
        "decision": "insufficient",
        "_notes": [
            "per_sample 只收 0/1；没测到的样本删掉，不要填 0。",
            "baseline 与 candidate 必须评同一组样本。",
            "决定不了时用 insufficient，并在 conclusion.reason 写缺什么。",
        ],
    }
    return json.dumps(template, ensure_ascii=False, indent=2)


def effective_profile(draft: Dict[str, Any]) -> str:
    from ..targets.registry import TARGETS
    spec = TARGETS.get(str(draft.get("target") or ""))
    return spec.eval_profile_id if spec else ""


def record_result(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    """把一份结果写回 RSIStore。校验沿用 experiments.validate_experiment。"""
    from ..experiments import validate_experiment
    from ..contracts import now_iso as contract_now

    if not isinstance(payload, dict):
        raise WorkspaceError("E_ARGS", "结果文件必须是对象")
    proposal = payload.get("proposal")
    experiment = payload.get("experiment")
    conclusion = payload.get("conclusion")
    tasks = payload.get("tasks") or {}
    collected = payload.get("collected") or {}
    decision = payload.get("decision") or (experiment or {}).get("decision")
    for name, value in (("proposal", proposal), ("experiment", experiment),
                        ("conclusion", conclusion)):
        if not isinstance(value, dict):
            raise WorkspaceError("E_ARGS", f"{name} 必须是对象")
    if decision not in ("accept", "reject", "insufficient", "unknown"):
        raise WorkspaceError("E_ARGS", "decision 必须是 accept/reject/insufficient/unknown")
    try:
        experiment = validate_experiment(experiment)
    except Exception as exc:
        raise WorkspaceError("E_RESULT_INVALID", f"experiment 校验失败：{exc}") from exc
    experiment["at"] = contract_now()
    proposal_id = str(proposal.get("id") or "")
    if not proposal_id:
        proposal_id = "P-" + sha256_text(json.dumps(payload, sort_keys=True))[:12]
        proposal["id"] = proposal_id
    if experiment.get("proposal") in (None, "", "P-<生成或沿用>"):
        experiment["proposal"] = proposal_id
    store = ws.store()
    event = store.record_experiment(proposal, experiment, conclusion, tasks, collected, decision)
    return {"recorded": True, "eventId": event.get("event_id"),
            "experimentId": event.get("experiment_id"), "path": str(store.path)}
