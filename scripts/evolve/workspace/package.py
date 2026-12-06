# -*- coding: utf-8 -*-
"""实验执行包：把一次实验的配置、种子、样本、约束与入口写成可交付目录。

包只用现有目录与结构：ExperimentSpec 仍是实验描述，命令仍是 ``evolve.py`` 的
``loop`` / ``experiment arms``，结果仍写回 RSIStore。工作区不引入新的调度器。
"""

from __future__ import annotations

import json
import re
import copy
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from .context import (Workspace, WorkspaceError, dump_yaml, now_iso, sha256_text,
                      write_text_atomic)
from .config import effective_config
from .dataset import inspect_dataset
from .materials import material_status
from .protocol import build_protocol
from .seeds import head_rev, inspect_seed, materialize_seed

PACKAGE_SCHEMA = "rsi-experiment-package-v1"
from .integrity import exclusive, execution_files, dependencies, digest as content_digest

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
# Published IDs include the input digest and may include legacy migration suffixes.
# Leave room below filesystem component limits for lock/export suffixes.
PACKAGE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")


def _draft_id(draft: Dict[str, Any]) -> str:
    raw = str(draft.get("id") or "").strip()
    if raw:
        if not NAME_RE.match(raw):
            raise WorkspaceError("E_ARGS", "草稿 id 只接受字母、数字与 . _ -")
        return raw
    payload = json.dumps(draft, sort_keys=True, ensure_ascii=False)
    return "pkg-" + sha256_text(payload)[:12]


def _custom_arms(draft: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = draft.get("arms")
    if not isinstance(raw, list) or not raw:
        return []
    arms = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise WorkspaceError("E_ARMS", f"arms[{index}] 必须是对象")
        if item.get("enabled") is False:
            continue
        name = str(item.get("name") or "").strip()
        loop = str(item.get("loop") or "").strip()
        if not name or not loop:
            raise WorkspaceError("E_ARMS", f"arms[{index}] 缺 name 或 loop")
        arm = {"name": name, "loop": loop}
        if item.get("recipe"):
            arm["recipe"] = str(item["recipe"])
        if isinstance(item.get("params"), dict):
            arm["params"] = dict(item["params"])
        if isinstance(item.get("budget"), dict):
            arm["budget"] = dict(item["budget"])
        if isinstance(item.get("roles"), dict):
            arm["roles"] = dict(item["roles"])
        arms.append(arm)
    return arms


def _arm_spec(draft: Dict[str, Any], descriptor: Any,
              effective: Dict[str, Any], selection: Dict[str, List[str]]) -> Dict[str, Any]:
    custom = _custom_arms(draft)
    if custom:
        spec = {
            "id": _draft_id(draft),
            "target": draft.get("target"),
            "component": draft.get("component"),
            "composition": str(draft.get("composition") or "parallel"),
            "samples": {role: list(ids) for role, ids in selection.items() if ids},
            "seed_text": "",
            "seed": int((draft.get("override") or {}).get("seed") or 0),
            "arms": custom,
        }
        if spec["composition"] != "sequential":
            spec["primary_arm"] = str(draft.get("primaryArm") or custom[0]["name"])
        if draft.get("evalRole"):
            spec["eval_role"] = draft["evalRole"]
        elif selection.get("eval"):
            spec["eval_role"] = "eval"
        elif selection.get("dev"):
            spec["eval_role"] = "dev"
        return spec
    arms: List[Dict[str, Any]] = []
    eval_ids = selection.get("eval") or []
    is_control = descriptor.kind == "control"
    is_audit = descriptor.kind == "audit"
    if not is_control and not is_audit:
        # 对照臂用 evaluate 角色；算法没有 eval 时退到 dev，仍保持同一组样本。
        control_role = draft.get("evalRole") or ("eval" if eval_ids else (
            "dev" if selection.get("dev") else "eval"))
        control: Dict[str, Any] = {
            "name": "control",
            "loop": "baseline",
            "recipe": "control",
            "budget": {"target_runs": max(1, len(selection.get(control_role) or []))},
        }
        if control_role != "eval":
            control["roles"] = {"eval": control_role}
        arms.append(control)
    # 用生效值写臂，而不是只写覆盖项：recipe 默认、全局默认与覆盖已经在
    # effective_config 里合并，执行入口读到的必须与配置页显示一致。
    arm: Dict[str, Any] = {
        "name": "control" if is_control else "candidate",
        "loop": descriptor.loop,
        "params": dict(effective.get("params") or {}),
        "budget": dict(effective.get("budget") or {}),
    }
    chosen_recipe = str(draft.get("recipe") or "").strip()
    if chosen_recipe:
        arm["recipe"] = chosen_recipe
    elif descriptor.recipe:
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
    if is_audit:
        return spec
    if not is_control:
        spec["primary_arm"] = "candidate"
    if draft.get("evalRole"):
        spec["eval_role"] = draft["evalRole"]
    elif eval_ids:
        spec["eval_role"] = "eval"
    elif selection.get("dev"):
        spec["eval_role"] = "dev"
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


def _experiment_name(draft: Dict[str, Any]) -> str:
    name = str(draft.get("experimentName") or draft.get("goal") or "").strip()
    if not name:
        name = str(draft.get("id") or "experiment").strip()
    return " ".join(name.split())[:80]


def _display_name(draft: Dict[str, Any], descriptor: Any, digest: str) -> str:
    return (f"{now_iso()[:10]} · {descriptor.id} · "
            f"{_experiment_name(draft)} · {digest[:8]}")


def _task_markdown(draft: Dict[str, Any], descriptor: Any, pkg: Path,
                   spec: Optional[Dict[str, Any]], protocol: Dict[str, Any],
                   sample_ids: Dict[str, List[str]], store_path: str = "",
                   config_files: Optional[Dict[str, str]] = None,
                   root: str = "", base: str = "") -> str:
    commands = descriptor.execution
    lines = [
        f"# 实验任务：{_experiment_name(draft)}",
        "",
        f"> 实验类型：{'functional 功能验收（不证明算法效果）' if str(draft.get('experimentKind') or 'real') == 'functional' else '真实模型实验'}",
        f"> Package ID：`{pkg.name}`",
        f"> 执行包目录：`{pkg}`",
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
    run_dir = (pkg.parent.parent / "runs" / pkg.name).resolve()
    state_path = str(run_dir / "state.json").replace("\\", "/")
    run_dir_text = str(run_dir).replace("\\", "/")
    seed_path = str((pkg / "seed" / ("candidate" + (Path(str((draft.get("seed") or {}).get("path") or "")).suffix or ".txt"))).resolve()).replace("\\", "/") if draft.get("seed") else ""
    if descriptor.family == "loop" and spec is not None:
        init = (commands["multiArm"]
                .replace("<spec.yaml>", spec_path)
                .replace("<state.json>", state_path))
        if seed_path:
            init += " --seed-file " + seed_path
        init += " --policy " + str((pkg / "config" / "policy.yaml").resolve()).replace("\\", "/")
        lines += [
            "```bash",
            "# 从仓库根执行，命令里的 Python 入口按仓库根解析。",
            f'python -c "from pathlib import Path; Path(r\'{run_dir_text}\').mkdir(parents=True, exist_ok=True)"',
            f"# 1. 建多臂实验状态（{len((spec or {}).get('arms') or [])} 个 Arm 共用同一组评估样本）",
            init,
            "",
            "# 2. 反复取动作；evaluate 用同一评测面评分，reflect 由 worker 子代理完成",
            f"python3 scripts/evolve.py experiment arms next --state {state_path}",
            f"python3 scripts/evolve.py experiment arms apply --state {state_path} "
            "--score <该样本实际评估结果 0 或 1> --feedback '<该样本的失败原因或空>'",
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
        run_cmd = run_cmd.replace("{package}", pkg.name)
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
        "python3 scripts/rsi_workspace.py record --file <Run目录>/results.json --origin execution --package " + pkg.name,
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
    if descriptor.family == "loop" and str(draft.get("experimentKind") or "real") == "functional":
        lines = [f"# 实验任务：{_experiment_name(draft)}", "",
                 "> 实验类型：functional 功能验收（不证明算法效果）" if str(draft.get("experimentKind") or "real") == "functional" else "> 实验类型：真实模型实验",
                 f"> Package ID：`{pkg.name}`", f"> 执行包目录：`{pkg}`", "",
                 "从当前仓库根执行。功能驱动只接受明确的功能材料，不给业务样本伪评分。", "",
                 "```bash", f'python scripts/rsi_workspace.py run --package {pkg.name} --driver functional --root "{root}" --base "{base}"', "```", "",
                 "该入口验证输入并生成独立 Run，保存每个动作、各 Arm 状态和实际参数，完成后自动回写。",
                 "真实模型搜索继续使用 experiment arms init/next/apply/result；从独立 Run 副本执行。",
                 "Gate/发布/PR 均需独立证据；功能验收只记 insufficient。"]
    return "\n".join(lines)


def _seed_path(pkg: Path) -> str:
    seed_dir = pkg / "seed"
    if seed_dir.is_dir():
        for path in sorted(seed_dir.glob("candidate.*")):
            return str(path.resolve()).replace("\\", "/")
    return str((pkg / "seed" / "candidate.md").resolve()).replace("\\", "/")


def _config_snapshots(ws: Workspace, descriptor: Any,
                      override: Dict[str, Any]) -> List[Dict[str, Any]]:
    """读取声明配置并生成快照；首份按 paramMap 合并本次覆盖。"""
    raw_files = (descriptor.execution.get("configFiles")
                 if isinstance(descriptor.execution, dict) else None)
    mapping = (descriptor.execution.get("paramMap")
               if isinstance(descriptor.execution, dict) else None) or {}
    snapshots: List[Dict[str, Any]] = []
    for index, item in enumerate(raw_files or []):
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        path = ws.inside_root(item["path"])
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        resolved = text
        applied: Dict[str, Any] = {}
        if index == 0 and isinstance(mapping, dict):
            params = (override.get("params") or {})
            if isinstance(params, dict):
                try:
                    data = yaml.safe_load(text)
                except yaml.YAMLError:
                    data = None
                if isinstance(data, dict):
                    for key, value in params.items():
                        target = mapping.get(key)
                        if isinstance(target, str) and target:
                            data[target] = value
                            applied[target] = value
                    resolved = dump_yaml(data)
        snapshots.append({
            "path": item["path"],
            "label": str(item.get("label") or item["path"]),
            "source": text,
            "resolved": resolved,
            "applied": applied,
            "sha256": sha256_text(resolved),
        })
    return snapshots


def _sample_digests(ws: Workspace, selection: Dict[str, List[str]]) -> List[Dict[str, str]]:
    store = ws.sample_store()
    rows = []
    for role, ids in selection.items():
        for sample_id in ids:
            path = store.path_for(sample_id)
            if not path.is_file():
                path = store.core_path_for(sample_id)
            digest = ""
            if path.is_file():
                digest = sha256_text(path.read_text(encoding="utf-8"))
            rows.append({"id": sample_id, "role": role,
                         "path": ws.rel(path) if path.is_file() else "",
                         "sha256": digest})
    return rows


def _evaluator_binding(ws: Workspace, effective: Dict[str, Any]) -> Dict[str, Any]:
    profile = str((effective.get("target") or {}).get("evalProfile") or "")
    files = dependencies(ws.root)
    return {"profile": profile, "files": files, "sha256": content_digest(files)}


def _input_digest(snapshot: Dict[str, Any]) -> str:
    return sha256_text(json.dumps(snapshot, sort_keys=True, ensure_ascii=False))


def compile_design(ws: Workspace, draft: Dict[str, Any]):
    return _build_package(ws, copy.deepcopy(draft), dry_run=True)


def build_package(ws: Workspace, draft: Dict[str, Any], provenance=None):
    with exclusive(ws.runtime_path("locks", "package-" + _draft_id(draft) + ".lock")):
        return _build_package(ws, copy.deepcopy(draft), provenance)


def _build_package(ws: Workspace, draft: Dict[str, Any],
                  provenance: Optional[Dict[str, Any]] = None, dry_run=False) -> Dict[str, Any]:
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
    effective = draft.get("frozenEffective")
    if not isinstance(effective, dict):
        effective = effective_config(ws, algorithm_id, override=override,
                                     recipe=str(draft.get("recipe") or ""),
                                     target=target, component=component)
    if draft.get("frozenPolicy") is not None:
        # 派生包继续使用父包的策略；不以当前部署默认值替换。
        policy_snapshot = copy.deepcopy(draft["frozenPolicy"])
    else:
        policy_snapshot = ws.policy()
    dataset = inspect_dataset(ws, selection, target=target, algorithm=algorithm_id)
    materials = material_status(ws, descriptor, draft, dataset)
    protocol = build_protocol(ws, algorithm_id, target, component, effective, override, policy_override=policy_snapshot)

    blocking: List[str] = []
    if (str(draft.get("experimentKind") or "real") == "functional"
            and descriptor.family != "loop"):
        blocking.append("functional 驱动只支持 LoopSpec；该算法必须按真实入口执行")
    blocking.extend(effective["validation"]["errors"])
    blocking.extend(f"{row['id']}: {row['detail']}" for row in dataset["checks"]
                    if row["level"] == "error")
    blocking.extend(row["label"] + "：" + (row["statusDetail"] or row["nextAction"])
                    for row in materials["materials"] if row["status"] == "missing")
    seed = draft.get("seed") or {}
    if descriptor.family == "policy" and seed:
        raise WorkspaceError(
            "E_SEED_UNCONSUMED",
            "AlphaEvolve 当前入口从场景构造初始表达式，未消费自定义 Seed；"
            "自定义 Seed 的真实程序入口尚未接通，不能生成可运行包。")
    if not seed and descriptor.material("seed") and descriptor.material("seed").state == "required":
        blocking.append("没有选种子候选")

    pkg_draft_id = _draft_id(draft)
    spec = None
    spec_errors: List[str] = []
    if descriptor.family == "loop":
        spec = _arm_spec(draft, descriptor, effective, selection)

    material_bindings = []
    for name, supplied in (draft.get("materials") or {}).items():
        path = supplied.get("path") if isinstance(supplied, dict) else None
        if path:
            resolved = Path(path) if Path(path).is_absolute() else ws.root / path
            resolved = resolved.resolve()
            if not (resolved.is_relative_to(ws.root) or resolved.is_relative_to(ws.base)) or not resolved.is_file() or resolved.is_symlink():
                raise WorkspaceError("E_MATERIAL", "材料路径不存在或越界：" + str(path))
            from .integrity import file_sha
            material_bindings.append({"id": name, "path": str(resolved), "sha256": file_sha(resolved)})
    config_snapshots = _config_snapshots(ws, descriptor, override)
    sample_rows = _sample_digests(ws, selection)
    seed_info = inspect_seed(ws, seed) if seed else None
    if spec is not None:
        from ..experiment_spec import ExperimentSpec
        from ..loops import get_loop
        for arm in spec["arms"]:
            if (draft.get("arms") or "seed" in (override.get("params") or {})) and "seed" in arm.get("params", {}) and arm["params"]["seed"] != spec["seed"]:
                raise WorkspaceError("E_ARMS", "Arm seed 与共享随机种子冲突")
            defaults = dict(get_loop(arm["loop"]).params)
            recipe = ws.recipes().get(arm.get("recipe"))
            if recipe and not draft.get("frozenEffective"):
                if recipe.loop != arm["loop"]:
                    raise WorkspaceError("E_ARMS", "Recipe 与 Loop 不匹配")
                defaults.update(recipe.params)
                arm["budget"] = {**recipe.budget, **arm.get("budget", {})}
                arm["roles"] = {**recipe.roles, **arm.get("roles", {})}
            defaults.update(arm.get("params", {}))
            if "seed" in defaults:
                defaults["seed"] = spec["seed"]
            arm["params"] = defaults
        try:
            spec = ExperimentSpec.from_dict(spec).validate().to_dict()
        except ValueError as exc:
            if str(exc) not in blocking:
                blocking.append(str(exc))
        spec["frozen"] = True
        scope = {"target": target, "component": component,
                 "region": seed.get("region"), "selection": seed.get("selection"),
                 "context_text": (seed_info or {}).get("sourceText")}
        spec["mutation_scope"] = copy.deepcopy(draft.get("mutationScope") or scope)
        if seed_info:
            from .seeds import slice_seed
            spec["seed_text"] = slice_seed(seed_info["sourceText"], seed_info.get("selection"))
        effective["arms"] = copy.deepcopy(spec["arms"])
        effective["randomSeed"] = spec["seed"]
        try:
            ExperimentSpec.from_dict(spec).validate()
        except ValueError as exc:
            if str(exc) not in blocking:
                blocking.append(str(exc))
    snapshot = {
        "head": head_rev(ws),
        "dependencies": dependencies(ws.root),
        "materialBindings": material_bindings,
        "experimentSpec": spec,
        "materials": draft.get("materials") or {},
        "draft": {
            "algorithm": descriptor.id,
            "experimentName": _experiment_name(draft),
            "experimentKind": str(draft.get("experimentKind") or "real"),
            "recipe": draft.get("recipe") or descriptor.recipe,
            "target": target, "component": component,
            "goal": draft.get("goal") or "",
            "seed": draft.get("seed") or {},
            "samples": {role: list(ids) for role, ids in selection.items()},
            "override": override,
            "arms": copy.deepcopy(draft.get("arms") or []),
            "composition": draft.get("composition") or "parallel",
            "primaryArm": draft.get("primaryArm") or "",
            "evalRole": draft.get("evalRole") or "",
            "materials": draft.get("materials") or {},
        },
        "algorithm": {"id": descriptor.id, "version": descriptor.version,
                      "source": descriptor.source},
        "seed": ({"path": seed_info.get("path"), "rev": seed_info.get("rev"),
                  "sha256": seed_info.get("digest")} if seed_info else None),
        "seedBinding": {
            "consumed": bool(seed_info) and descriptor.family == "loop",
            "mode": ("loop_seed_file" if descriptor.family == "loop" else
                     "alpha_scenario" if descriptor.id == "alphaevolve" else "unknown"),
            "reason": (None if descriptor.family == "loop" else
                       "AlphaEvolve 演示入口不读 seed 文件" if descriptor.id == "alphaevolve"
                       else "该入口未声明 Seed 消费"),
        },
        "config": [{"path": item["path"], "sha256": item["sha256"],
                    "applied": item["applied"]} for item in config_snapshots],
        "samples": [{"id": row["id"], "role": row["role"], "sha256": row["sha256"]}
                    for row in sample_rows],
        "effectiveSha": sha256_text(json.dumps(effective, sort_keys=True,
                                               ensure_ascii=False)),
        "policySha": sha256_text(json.dumps(policy_snapshot, sort_keys=True,
                                            ensure_ascii=False)),
        "evaluatorSha": _evaluator_binding(ws, effective),
    }
    if dry_run:
        return {"effective": effective, "spec": spec, "blocking": blocking}
    input_digest = _input_digest(snapshot)
    pkg_id = f"{pkg_draft_id}-{input_digest[:8]}"
    pkg_dir = ws.runtime_path("packages", pkg_id)
    manifest_path = pkg_dir / "package.yaml"
    if manifest_path.is_file():
        # 相同输入重放：不覆盖既有包，直接复用它的清单与文件列表。
        existing = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        if isinstance(existing, dict) and existing.get("inputDigest") == input_digest:
            from .package_lifecycle import inspect_package
            if inspect_package(ws, pkg_id)["integrity"]["status"] not in ("reproducible", "blocked"):
                raise WorkspaceError("E_PACKAGE_TAMPERED", "既有包不完整，不能复用")
            return {
                "schema": PACKAGE_SCHEMA, "id": pkg_id, "path": str(pkg_dir),
                "relative": ws.rel(pkg_dir), "digest": existing.get("digest", ""),
                "ready": bool(existing.get("ready")), "blocking": existing.get("blocking") or [],
                "files": sorted(path.name for path in pkg_dir.rglob("*") if path.is_file()),
                "agentTask": (pkg_dir / "AGENT-TASK.md").read_text(encoding="utf-8")
                if (pkg_dir / "AGENT-TASK.md").is_file() else "",
                "agentTaskPath": str(pkg_dir / "AGENT-TASK.md"),
                "experimentName": existing.get("experimentName") or existing.get("draftId") or pkg_id,
                "displayName": existing.get("displayName") or existing.get("draftId") or pkg_id,
                "manifest": existing, "reused": True,
            }
    final_dir = pkg_dir
    pkg_dir = final_dir.with_name(".build-" + uuid.uuid4().hex)
    pkg_dir.mkdir(parents=True, exist_ok=False)
    seed_meta = materialize_seed(ws, seed, pkg_dir, info=seed_info) if seed else None
    if seed_info and (seed_meta["digest"] != seed_info["digest"] or
                      (seed.get("digest") and seed["digest"] != seed_info["digest"])):
        raise WorkspaceError("E_SEED_CHANGED", "Seed 在预览后已变化，请重新选择")

    manifest = {
        "schema": PACKAGE_SCHEMA,
        "id": pkg_id,
        "draftId": pkg_draft_id,
        "suggestedRunId": pkg_id,
        "experimentName": _experiment_name(draft),
        "displayName": _display_name(draft, descriptor, input_digest),
        "experimentKind": str(draft.get("experimentKind") or "real"),
        "agentTaskPath": str(final_dir / "AGENT-TASK.md"),
        "inputDigest": input_digest,
        "snapshot": snapshot,
        "createdAt": now_iso(),
        "root": str(ws.root),
        "base": str(ws.base),
        **({"provenance": provenance} if provenance else {}),
        "algorithm": descriptor.to_dict(),
        "target": target,
        "component": component,
        "goal": draft.get("goal") or "",
        "recipe": draft.get("recipe") or descriptor.recipe,
        "configFiles": [
            {"path": item["path"], "sha256": item["sha256"],
             "applied": item["applied"]}
            for item in config_snapshots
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
        "functional": str(draft.get("experimentKind") or "real") == "functional",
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

    write("effective-config.json", json.dumps(effective, ensure_ascii=False, indent=2) + "\n")
    write("protocol.md", _protocol_markdown(protocol))
    write("materials.json", json.dumps(materials, ensure_ascii=False, indent=2) + "\n")
    write("dataset-checks.json", json.dumps(dataset, ensure_ascii=False, indent=2) + "\n")
    write("samples.json", json.dumps(sample_rows, ensure_ascii=False, indent=2) + "\n")
    for row in sample_rows:
        store = ws.sample_store()
        source = store.path_for(row["id"])
        if not source.is_file():
            source = store.core_path_for(row["id"])
        if source.is_file():
            write("samples/" + row["id"] + ".yaml", source.read_text(encoding="utf-8"))
    global_cfg = ws.global_config_path
    if global_cfg.is_file():
        write("config/sleuth.config.yaml", global_cfg.read_text(encoding="utf-8"))
    recipe_cfg = effective.get("recipe")
    if recipe_cfg and recipe_cfg.get("path"):
        path = Path(recipe_cfg["path"])
        if path.is_file():
            write("config/recipe.yaml", path.read_text(encoding="utf-8"))
    config_files: Dict[str, str] = {}
    for index, item in enumerate(config_snapshots):
        source = Path(item["path"])
        rel = "config/" + source.name
        write(rel, item["resolved"] if index == 0 else item["source"])
        config_files[item["path"]] = rel
    write("config/policy.yaml", dump_yaml(policy_snapshot))
    agent_task = _task_markdown(
        draft, descriptor, final_dir, spec, protocol,
        {role: ids for role, ids in selection.items()}, str(ws.store().path),
        config_files, str(ws.root), str(ws.base))
    write("AGENT-TASK.md", agent_task)
    if spec is not None:
        write("experiment.yaml", dump_yaml(spec))
    write("results.template.json", _result_template(draft, descriptor, sample_rows) + "\n")
    write("run.md", _run_markdown(draft, descriptor, spec))

    manifest["files"] = execution_files(pkg_dir)
    manifest["digest"] = content_digest({k: v for k, v in manifest.items() if k != "digest"})
    write("package.yaml", dump_yaml(manifest))
    pkg_dir.rename(final_dir)
    pkg_dir = final_dir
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
        "agentTaskPath": str(pkg_dir / "AGENT-TASK.md"),
        "experimentName": manifest["experimentName"],
        "displayName": manifest["displayName"],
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


RECORD_ORIGINS = ("execution", "manual", "import", "probe")


def verify_package(ws: Workspace, package_id: str) -> Dict[str, Any]:
    path = ws.runtime_path("packages", package_id) / "package.yaml"
    if not path.is_file():
        raise WorkspaceError("E_NO_PACKAGE", f"执行包 {package_id!r} 不存在")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise WorkspaceError("E_PACKAGE", "执行包清单不是对象")
    claimed = str(data.pop("digest", ""))
    actual = sha256_text(json.dumps(data, sort_keys=True, ensure_ascii=False))
    if not claimed or claimed != actual:
        raise WorkspaceError(
            "E_PACKAGE_TAMPERED",
            "执行包清单的摘要与内容不一致；包可能在生成后被改过。",
            {"claimed": claimed, "actual": actual},
        )
    info = __import__("evolve.workspace.package_lifecycle", fromlist=["inspect_package"]).inspect_package(ws, package_id)
    if info["integrity"]["status"] != "reproducible":
        raise WorkspaceError("E_PACKAGE_TAMPERED", "包完整性检查失败：" + info["integrity"]["status"])
    return {"manifest": data, "digest": claimed, "path": str(path)}


def _record_digest(payload: Dict[str, Any]) -> str:
    """结果摘要只覆盖实验内容，不含记录时回填的 at/proposal_snapshot 等字段。"""
    import copy
    value = copy.deepcopy(payload)
    experiment = value.get("experiment")
    if isinstance(experiment, dict):
        for key in ("at", "proposal_snapshot", "proposal"):
            experiment.pop(key, None)
    proposal = value.get("proposal")
    if isinstance(proposal, dict):
        for key in ("record_origin", "run_id", "package_id", "package_digest"):
            proposal.pop(key, None)
    conclusion = value.get("conclusion")
    if isinstance(conclusion, dict):
        metrics = conclusion.get("metrics")
        if isinstance(metrics, dict):
            for key in ("record_origin", "run_id"):
                metrics.pop(key, None)
            if not metrics:
                conclusion.pop("metrics", None)
    value.pop("runId", None)
    return sha256_text(json.dumps(value, sort_keys=True, ensure_ascii=False))


def record_result(ws: Workspace, payload: Dict[str, Any], origin="manual",
                  package_id="", evidence="", candidate_source=None):
    with exclusive(ws.runtime_path("locks", "record.lock")):
        return _record_result(ws, copy.deepcopy(payload), origin, package_id, evidence, candidate_source)


def _record_result(ws: Workspace, payload: Dict[str, Any], origin: str = "manual",
                  package_id: str = "", evidence: str = "",
                  candidate_source: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把一份结果写回 RSIStore，并把来源、执行包与证据绑定到记录上。

    ``origin`` 必填：execution（执行包真实运行）、manual（人工补录）、
    import（历史导入）、probe（离线探针）。execution 必须给出可校验的执行包；
    manual/import 必须给出证据说明；不接受“只有一份符合 Schema 的 JSON”的记录。
    """
    from ..experiments import validate_experiment
    from ..contracts import now_iso as contract_now

    if origin not in RECORD_ORIGINS:
        raise WorkspaceError("E_ARGS", f"origin 必须是 {list(RECORD_ORIGINS)}")
    if not isinstance(payload, dict):
        raise WorkspaceError("E_ARGS", "结果文件必须是对象")
    package = None
    if origin == "execution":
        if not package_id:
            raise WorkspaceError("E_ARGS", "origin=execution 必须给 package_id")
        package = verify_package(ws, package_id)
        run_id = str(payload.get("runId") or "")
        run_path = ws.runtime_path("runs", run_id)
        run_meta = run_path / "run.yaml"
        meta = yaml.safe_load(run_meta.read_text(encoding="utf-8")) if run_meta.is_file() else {}
        if (meta.get("status") not in ("completed", "recorded") or
                meta.get("parentPackageId") != package_id or
                meta.get("parentPackageDigest") != package["digest"] or
                meta.get("resultDigest") != _record_digest(payload)):
            raise WorkspaceError("E_EXECUTION_EVIDENCE", "缺少已完成 Run 或结果/输入绑定不一致")
        from .execution import verify_run
        meta = verify_run(ws, run_id, package_id, package["digest"], payload)
        if meta.get("functional") and (payload.get("decision") != "insufficient"):
            raise WorkspaceError("E_EXECUTION_EVIDENCE", "功能验收不得写成正式 Gate accept")
        snapshot = payload.get("inputs") or package["manifest"].get("snapshot") or {}
    else:
        if not str(evidence).strip():
            raise WorkspaceError("E_EVIDENCE", f"origin={origin} 必须给出证据说明")
        snapshot = payload.get("inputs") or {}
    if candidate_source is not None:
        snapshot = {**snapshot, "candidateSource": candidate_source}
    if package_id and package is None:
        package = verify_package(ws, package_id)
        snapshot = payload.get("inputs") or package["manifest"].get("snapshot") or {}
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

    run_id = str(payload.get("runId") or "").strip() or (
        f"{package_id or origin}-{contract_now().replace(':', '').replace('+', '')}")
    binding = {
        "origin": origin,
        "runId": run_id,
        "packageId": package_id or "",
        "packageDigest": package["digest"] if package else "",
        "evidence": str(evidence or ""),
        "recordedAt": contract_now(),
        "resultDigest": _record_digest(payload),
    }
    proposal["record_origin"] = origin
    proposal["run_id"] = run_id
    if package:
        proposal["package_id"] = package_id
        proposal["package_digest"] = binding["packageDigest"]
    metrics = conclusion.setdefault("metrics", {})
    if not isinstance(metrics, dict):
        raise WorkspaceError("E_ARGS", "conclusion.metrics 必须是对象")
    metrics["record_origin"] = origin
    metrics["run_id"] = run_id
    experiment["proposal_snapshot"] = {
        "binding": binding,
        "inputs": snapshot,
    }
    store = ws.store()
    if str(payload.get("runId") or "").strip():
        for existing in store.read(kind="experiment"):
            data = existing.get("data") or {}
            previous = ((data.get("experiment") or {}).get("proposal_snapshot")
                        or {}).get("binding") or {}
            if previous.get("runId") == run_id and previous.get("packageId") == (package_id or "") \
                    and previous.get("origin") == origin:
                if previous.get("resultDigest") != binding["resultDigest"]:
                    raise WorkspaceError(
                        "E_RUN_CONFLICT",
                        "相同 runId 已提交过不同结果，或旧记录没有结果摘要；拒绝静默复用。")
                return {"recorded": False, "reused": True,
                        "eventId": existing.get("event_id"),
                        "experimentId": existing.get("experiment_id"),
                        "origin": origin, "runId": run_id,
                        "packageId": package_id or "",
                        "packageDigest": previous.get("packageDigest") or "",
                        "path": str(store.path)}
    event = store.record_experiment(proposal, experiment, conclusion, tasks, collected, decision)
    run_dir = ws.runtime_path("runs", run_id)
    run_meta = run_dir / "run.yaml"
    if run_meta.is_file():
        try:
            meta = yaml.safe_load(run_meta.read_text(encoding="utf-8")) or {}
            meta["status"] = "recorded"
            meta["recordedEventId"] = event.get("event_id")
            run_meta.write_text(yaml.safe_dump(meta, allow_unicode=True, sort_keys=False),
                                encoding="utf-8")
        except (OSError, yaml.YAMLError):
            pass
    return {"recorded": True, "eventId": event.get("event_id"),
            "experimentId": event.get("experiment_id"), "origin": origin,
            "runId": run_id, "packageId": package_id or "",
            "packageDigest": binding["packageDigest"], "path": str(store.path)}
