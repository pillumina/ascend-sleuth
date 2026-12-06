# -*- coding: utf-8 -*-
"""实验读数与比较：只从 RSIStore 的事件取数，缺的标未知，不补 0。

比较分三类研究问题（算法 / 参数 / 消融），但三类共用同一份「条件差异 → 分数 →
逐样本 → 资源 → 可比性」的结构。工作区不替用户判断哪个算法更好；它只把可比与
不可比的点摊开。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from .context import Workspace, WorkspaceError

CONDITION_KEYS = ("algorithm", "algorithmVersion", "target", "component",
                  "evalProfile", "sampleCount", "execution", "exploratory",
                  "budget", "seed", "arms", "initialSeedDigest", "sampleDigests", "evaluatorDigest")


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _per_sample(experiment: Dict[str, Any], side: str) -> Dict[str, int]:
    row = _dict(experiment.get(side))
    per = row.get("per_sample")
    if not isinstance(per, dict):
        return {}
    out: Dict[str, int] = {}
    for key, value in per.items():
        if value in (0, 1):
            out[str(key)] = int(value)
    return out


def summarize_event(event: Dict[str, Any]) -> Dict[str, Any]:
    data = _dict(event.get("data"))
    experiment = _dict(data.get("experiment"))
    conclusion = _dict(data.get("conclusion"))
    proposal = _dict(data.get("proposal"))
    baseline = _dict(experiment.get("baseline"))
    candidate = _dict(experiment.get("candidate"))
    before = _per_sample(experiment, "baseline")
    after = _per_sample(experiment, "candidate")
    ids = list(experiment.get("samples") or [])
    if not ids:
        ids = sorted(set(before) | set(after) | set(baseline.get("samples") or []))
    gaps: List[str] = []
    if not before or not after:
        gaps.append("no_per_sample")
    if not conclusion:
        gaps.append("no_conclusion")
    elif not (conclusion.get("cost") or
              _dict(conclusion.get("metrics")).get("cost_dimensions")):
        gaps.append("no_cost")
    if not (experiment.get("algorithm") or proposal.get("algorithm")):
        gaps.append("unknown_algorithm")
    snapshot = _dict(experiment.get("proposal_snapshot"))
    binding = _dict(snapshot.get("binding"))
    metrics = _dict(conclusion.get("metrics"))
    origin = (str(binding.get("origin") or metrics.get("record_origin")
                  or proposal.get("record_origin") or ""))
    run_id = str(binding.get("runId") or metrics.get("run_id")
                 or proposal.get("run_id") or "")
    package_id = str(binding.get("packageId") or proposal.get("package_id") or "")
    package_digest = str(binding.get("packageDigest")
                         or proposal.get("package_digest") or "")
    return {
        "eventId": str(event.get("event_id") or ""),
        "experimentId": str(event.get("experiment_id") or ""),
        "at": str(event.get("at") or experiment.get("at") or ""),
        "title": str(experiment.get("summary") or proposal.get("summary") or "(未命名实验)"),
        "origin": origin,
        "runId": run_id,
        "packageId": package_id,
        "packageDigest": package_digest,
        "inputs": _dict(snapshot.get("inputs")),
        "arms": (_dict(_dict(snapshot.get("inputs")).get("experimentSpec")).get("arms")),
        "initialSeedDigest": _dict(_dict(snapshot.get("inputs")).get("seed")).get("sha256"),
        "sampleDigests": _dict(snapshot.get("inputs")).get("samples"),
        "evaluatorDigest": _dict(_dict(snapshot.get("inputs")).get("evaluatorSha")).get("sha256"),
        "algorithm": str(experiment.get("algorithm") or proposal.get("algorithm") or ""),
        "algorithmVersion": str(experiment.get("algorithm_version")
                                or proposal.get("algorithm_version") or ""),
        "target": str(experiment.get("target_kind") or proposal.get("target") or ""),
        "component": str(experiment.get("target_component")
                         or proposal.get("component") or ""),
        "decision": str(experiment.get("decision") or conclusion.get("decision") or ""),
        "evalProfile": str(experiment.get("eval_profile_id") or ""),
        "execution": str(experiment.get("execution") or ""),
        "exploratory": bool(experiment.get("exploratory")),
        "samples": ids,
        "baselineScore": _num(baseline.get("score")),
        "candidateScore": _num(candidate.get("score")),
        "perSample": {"baseline": before, "candidate": after},
        "paired": _paired(before, after, conclusion),
        "costs": _costs(conclusion),
        "budget": experiment.get("budget") or {},
        "seed": experiment.get("seed"),
        "reason": str(conclusion.get("reason") or ""),
        "gaps": gaps,
        "proposalId": str(event.get("proposal_id") or proposal.get("id") or ""),
    }


def _paired(before: Dict[str, int], after: Dict[str, int],
            conclusion: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    common = sorted(set(before) & set(after))
    if common:
        b = sum(1 for sid in common if before[sid] == 0 and after[sid] == 1)
        c = sum(1 for sid in common if before[sid] == 1 and after[sid] == 0)
        return {"b": b, "c": c, "n": len(common), "source": "per_sample"}
    if all(key in conclusion for key in ("b", "c", "n")):
        return {"b": conclusion.get("b"), "c": conclusion.get("c"),
                "n": conclusion.get("n"), "source": "conclusion"}
    return None


def _costs(conclusion: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    metrics = _dict(conclusion.get("metrics"))
    dimensions = _dict(metrics.get("cost_dimensions"))
    out: Dict[str, Dict[str, Any]] = {}
    for name, value in dimensions.items():
        row = _dict(value)
        out[str(name)] = {"baseline": _num(row.get("baseline")),
                          "candidate": _num(row.get("candidate"))}
    return out


def list_experiments(ws: Workspace) -> Dict[str, Any]:
    try:
        rows = ws.store().read(kind="experiment")
    except Exception as exc:
        raise WorkspaceError("E_STORE", f"RSIStore 读不出：{exc}") from exc
    items = [summarize_event(row) for row in rows]
    items.sort(key=lambda item: (item["at"], item["eventId"]), reverse=True)
    return {
        "schema": "rsi-experiments-v1",
        "count": len(items),
        "experiments": items,
        "source": {"base": str(ws.base), "path": str(ws.store().path)},
        "algorithms": sorted({item["algorithm"] for item in items if item["algorithm"]}),
        "warnings": ([] if items else ["store 里还没有实验记录"]),
    }


def _find(rows: List[Dict[str, Any]], key: str) -> Dict[str, Any]:
    for row in rows:
        if key in (row["eventId"], row["experimentId"]):
            return row
    raise WorkspaceError("E_NOT_FOUND", f"store 里没有实验 {key!r}")


def experiment_detail(ws: Workspace, key: str) -> Dict[str, Any]:
    rows = [summarize_event(row) for row in ws.store().read(kind="experiment")]
    row = _find(rows, key)
    history = []
    try:
        history = ws.store().history(experiment_id=row["experimentId"])
    except Exception:
        history = []
    return {
        "schema": "rsi-experiment-detail-v1",
        "experiment": row,
        "history": [{"eventId": item.get("event_id"), "kind": item.get("kind"),
                     "at": item.get("at")} for item in history],
        "gaps": row["gaps"],
    }


def compare(ws: Workspace, keys: Iterable[str],
            goal_variable: str = "") -> Dict[str, Any]:
    keys = [str(key) for key in keys if str(key).strip()]
    if len(keys) < 2:
        raise WorkspaceError("E_ARGS", "至少选两个实验")
    rows = [summarize_event(row) for row in ws.store().read(kind="experiment")]
    selected = [_find(rows, key) for key in keys]

    conditions = _condition_table(selected)
    differences = [row for row in conditions["rows"] if row["differs"]]
    declared = str(goal_variable or "").strip()
    unexpected = [row for row in differences if row["key"] != declared]

    sample_sets = [set(row["samples"]) for row in selected]
    common_samples = sorted(set.intersection(*sample_sets)) if sample_sets else []
    all_samples = sorted(set.union(*sample_sets)) if sample_sets else []

    matrix_rows = []
    comparable_samples = bool(common_samples) and all(
        row["perSample"]["baseline"] and row["perSample"]["candidate"]
        for row in selected)
    for sid in common_samples:
        cells = []
        for row in selected:
            before = row["perSample"]["baseline"].get(sid)
            after = row["perSample"]["candidate"].get(sid)
            cells.append({"experiment": row["eventId"], "baseline": before,
                          "candidate": after,
                          "delta": None if before is None or after is None else after - before})
        matrix_rows.append({"sample": sid, "cells": cells})

    score_rows = []
    for row in selected:
        score_rows.append({
            "experiment": row["experimentId"] or row["eventId"],
            "eventId": row["eventId"], "title": row["title"],
            "algorithm": row["algorithm"], "decision": row["decision"],
            "baseline": row["baselineScore"], "candidate": row["candidateScore"],
            "delta": (None if row["baselineScore"] is None or row["candidateScore"] is None
                      else round(row["candidateScore"] - row["baselineScore"], 6)),
            "paired": row["paired"],
        })

    checks = _comparability(selected, common_samples, all_samples, differences,
                            declared, comparable_samples)
    verdict = ("不可直接比较" if any(item["level"] == "error" for item in checks)
               else "有条件可比" if any(item["level"] in ("warn", "manual") for item in checks)
               else "条件一致，可直接比较")
    return {
        "schema": "rsi-compare-v1",
        "goalVariable": declared,
        "experiments": selected,
        "conditions": conditions,
        "differences": differences,
        "unexpectedDifferences": unexpected,
        "scores": score_rows,
        "perSample": {
            "available": comparable_samples,
            "commonSamples": common_samples,
            "allSamples": all_samples,
            "rows": matrix_rows,
            "reason": ("" if comparable_samples else
                       "至少一个实验没有逐样本分数，或没有共同样本；不生成配对表。"),
        },
        "resources": _resource_table(selected),
        "regressions": _regressions(selected),
        "comparability": {"verdict": verdict, "checks": checks},
        "notes": [
            "只有评估条件一致的分数才能直接做配对比较。",
            "不同算法的 target_runs 不等价，不能只按轮数或执行次数判定预算公平。",
            "配对检验只数方向不一致的样本对；一致对子不含判别信息。",
        ],
    }


def _condition_table(selected: List[Dict[str, Any]]) -> Dict[str, Any]:
    rows = []
    for key in CONDITION_KEYS:
        values = [row.get(key) for row in selected]
        if key == "sampleCount":
            values = [len(row.get("samples") or []) for row in selected]
        distinct = {_stable(value) for value in values}
        rows.append({"key": key, "values": values, "differs": len(distinct) > 1})
    return {"rows": rows}


def _stable(value: Any) -> str:
    return repr(value)


def _comparability(selected: List[Dict[str, Any]], common: List[str],
                   all_samples: List[str], differences: List[Dict[str, Any]],
                   declared: str, per_sample_ok: bool) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    targets = {row["target"] for row in selected}
    components = {row["component"] for row in selected}
    profiles = {row["evalProfile"] for row in selected}
    algorithms = {row["algorithm"] for row in selected}

    if len(targets) > 1:
        checks.append({"id": "target", "level": "error", "title": "优化对象不同",
                       "detail": "、".join(sorted(targets)),
                       "advice": "不同 target 的评测面不同，分数不可直接比；拆成两组比。"})
    if len(components) > 1:
        checks.append({"id": "component", "level": "warn", "title": "目标组件不同",
                       "detail": "、".join(sorted(components)),
                       "advice": "组件不同意味着改动面不同；只能比较方法，不能把它当成同一对象的改善。"})
    if len(profiles) > 1:
        checks.append({"id": "evaluator", "level": "error", "title": "评测面不同",
                       "detail": "、".join(sorted(profiles)),
                       "advice": "先统一评测面，或明确这是跨评测面的观察而不是配对比较。"})
    if len(all_samples) != len(common):
        checks.append({"id": "samples", "level": "warn", "title": "样本集不完全相同",
                       "detail": f"并集 {len(all_samples)} 条，交集 {len(common)} 条",
                       "advice": "配对表只覆盖交集；分数差里混入了样本构成差异。"})
    if not per_sample_ok:
        checks.append({"id": "per_sample", "level": "manual", "title": "缺逐样本分数",
                       "detail": "至少一个实验没有 per_sample，或没有共同样本。",
                       "advice": "只能比总体分与资源；要做配对比较，重跑时记录逐样本 0/1。"})
    if len(algorithms) > 1:
        checks.append({"id": "algorithm", "level": "info", "title": "算法不同",
                       "detail": "、".join(sorted(algorithms)),
                       "advice": "这是算法比较；预算口径不同，不能按轮数判定公平。"})
    if declared:
        expected = {"algorithm": "algorithm", "param": "arms",
                    "ablation": "component"}.get(declared, declared)
        unknown = [row["key"] for row in differences if row["key"] != expected]
        recorded = all(row.get(expected) is not None and row.get(expected) != {}
                       for row in selected)
        if not recorded:
            checks.append({"id": "declared", "level": "manual",
                           "title": "声明变量没有完整记录",
                           "detail": f"至少一个实验未记录 {expected}。",
                           "advice": "从原执行包核对，不能用缺失值证明条件一致。"})
        elif unknown:
            checks.append({"id": "declared", "level": "warn", "title": "声明变量之外还有差异",
                           "detail": "、".join(unknown),
                           "advice": "这些差异会混进结论；把它们固定住，或在报告里声明为混杂因素。"})
        else:
            checks.append({"id": "declared", "level": "info", "title": "差异与声明变量一致",
                           "detail": f"除 {expected} 外，条件表里没有其他差异。",
                           "advice": "仍要核对没有进入条件表的因素（模型、提示词、运行环境）。"})
    else:
        checks.append({"id": "declared", "level": "manual", "title": "没有声明目标变量",
                       "detail": "无法判断哪些差异是研究变量、哪些是意外变化。",
                       "advice": "在比较页选择本次研究的目标变量（算法 / 参数 / 消融）。"})

    budgets = [row.get("budget") for row in selected]
    if all(not row for row in budgets):
        checks.append({"id": "budget", "level": "manual", "title": "预算未记录",
                       "detail": "这几条事件没有 budget 字段；不同算法 target_runs 也不等价。",
                       "advice": "从执行包或配置里核对预算，并在报告里写明每个臂的预算。"})
    elif len({_stable(row) for row in budgets}) > 1:
        checks.append({"id": "budget", "level": "warn", "title": "预算不同",
                       "detail": "、".join(_stable(row) for row in budgets),
                       "advice": "预算不同时分数差不能全部归因于算法或参数；补齐同预算对照。"})
    else:
        checks.append({"id": "budget", "level": "info", "title": "预算一致",
                       "detail": _stable(budgets[0]), "advice": ""})

    seeds = [row.get("seed") for row in selected]
    if all(seed is None for seed in seeds):
        checks.append({"id": "seed", "level": "manual", "title": "随机种子未记录",
                       "detail": "事件里没有 seed；无法排除随机波动。",
                       "advice": "做参数比较时固定 seed 并写进实验记录。"})
    elif len({_stable(seed) for seed in seeds}) > 1:
        checks.append({"id": "seed", "level": "warn", "title": "随机种子不同",
                       "detail": "、".join(_stable(seed) for seed in seeds),
                       "advice": "种子不同会把随机波动混进比较；需要固定种子重跑。"})

    checks.append({"id": "initial_candidate", "level": "manual",
                   "title": "起点候选未记录",
                   "detail": "事件记了候选 artifact，没有记基线起点内容；不同起点的改善幅度不可直接比。",
                   "advice": "比较前从执行包的 seed/ 或 git 提交核对两个实验是否从同一版本出发。"})
    return checks


def _resource_table(selected: List[Dict[str, Any]]) -> Dict[str, Any]:
    names: List[str] = []
    for row in selected:
        for name in row["costs"]:
            if name not in names:
                names.append(name)
    if not names:
        return {"available": False, "names": [],
                "reason": "事件里没有成本维度；本项记未知，不填 0。"}
    rows = []
    for name in names:
        rows.append({"name": name, "values": [
            (row["costs"].get(name) or {"baseline": None, "candidate": None})
            for row in selected]})
    return {"available": True, "names": names, "rows": rows}


def _regressions(selected: List[Dict[str, Any]]) -> Dict[str, Any]:
    rows = []
    for row in selected:
        before = row["perSample"]["baseline"]
        after = row["perSample"]["candidate"]
        worse = sorted(sid for sid in set(before) & set(after)
                       if before[sid] == 1 and after[sid] == 0)
        better = sorted(sid for sid in set(before) & set(after)
                        if before[sid] == 0 and after[sid] == 1)
        rows.append({"experiment": row["eventId"], "worse": worse, "better": better,
                     "regressions": len(worse), "improvements": len(better)})
    return {"available": any(row["worse"] or row["better"] for row in rows),
            "rows": rows}


def draft_from_experiment(ws: Workspace, key: str) -> Dict[str, Any]:
    detail = experiment_detail(ws, key)
    row = detail["experiment"]
    known = {field: row[field] for field in
             ("algorithm", "target", "component", "evalProfile", "samples",
              "origin", "packageId", "runId")}
    inputs = dict(row.get("inputs") or {})
    draft_inputs = dict(inputs.get("draft") or {})
    warnings: List[str] = []
    if not row["algorithm"]:
        warnings.append("事件没记算法；草稿里的算法要重新选。")
    if not row["samples"]:
        warnings.append("事件没记样本；草稿里的样本要重新选。")
    if not draft_inputs:
        warnings.append("这条记录没有输入快照（旧记录）：recipe、seed、参数、预算与样本角色无法恢复。")
    else:
        if not draft_inputs.get("seed"):
            warnings.append("输入快照里没有种子候选；草稿需要重新选。")
    base = {
        "schema": "rsi-workspace-draft-v1",
        "id": "draft-from-" + (row["experimentId"] or row["eventId"]),
        "fromExperiment": row["eventId"],
        "fromPackage": row.get("packageId") or "",
        "algorithm": draft_inputs.get("algorithm") or row["algorithm"],
        "target": draft_inputs.get("target") or row["target"],
        "component": draft_inputs.get("component") or row["component"],
        "goal": draft_inputs.get("goal") or ("复现并比较：" + row["title"]),
        "recipe": draft_inputs.get("recipe") or "",
        "seed": draft_inputs.get("seed") or {},
        "samples": (draft_inputs["samples"] if "samples" in draft_inputs
                    else {"eval": list(row["samples"])}),
        "override": draft_inputs.get("override") or {
            "params": {}, "budget": {}, "seed": 0, "userRules": []},
        "known": known,
        "warnings": warnings,
    }
    if not draft_inputs:
        base["recovered"] = False
    else:
        base["recovered"] = True
    return base
