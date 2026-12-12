# -*- coding: utf-8 -*-
"""Pipeline / Stage Inspector：只读展示当前六点流水线与搜索循环的关系。

数据来源是 ``sleuth_config`` 的 pipeline 解析、``evolve.stages`` 的注册表与
``loops.registry`` 的 LoopSpec；这里不执行 stage，也不复制 stage 逻辑。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .context import Workspace, WorkspaceError

STAGE_IO: Dict[str, Dict[str, Any]] = {
    "attribute": {
        "inputs": ["trace 事件", "metrics / replay 信号"],
        "outputs": ["组件证据（component evidence）"],
        "consumers": ["select_region", "propose"],
    },
    "select_region": {
        "inputs": ["组件证据", "REGIONS 注册表"],
        "outputs": ["可变异区（region）"],
        "consumers": ["select_candidate", "propose"],
    },
    "select_candidate": {
        "inputs": ["已评候选与逐样本分数"],
        "outputs": ["父候选（parent）"],
        "consumers": ["propose"],
    },
    "propose": {
        "inputs": ["父候选", "失败样本 / 反馈", "target prompt"],
        "outputs": ["候选草案（draft / diff）"],
        "consumers": ["judge"],
    },
    "judge": {
        "inputs": ["baseline 与 candidate 的运行输出", "rubric / expected"],
        "outputs": ["逐样本分数（0/1）", "成本"],
        "consumers": ["gate", "RSIStore"],
    },
    "gate": {
        "inputs": ["配对分数 b/c/n", "成本约束", "policy"],
        "outputs": ["decision（accept/reject/insufficient）"],
        "consumers": ["RSIStore", "PR / 人工审核"],
    },
}
POINTS = ("attribute", "select_region", "select_candidate", "propose", "judge", "gate")


def _target_policy(ws: Workspace) -> Dict[str, Any]:
    policy = ws.policy()
    return {
        "autonomy": (policy.get("autonomy") or {}).get("default"),
        "primaryMetric": (policy.get("objective") or {}).get("primary"),
        "hardConstraints": (policy.get("objective") or {}).get("hard_constraints") or [],
        "primaryCost": (policy.get("cost") or {}).get("primary_dimension"),
    }


def inspect_pipeline(ws: Workspace, algorithm_id: str = "") -> Dict[str, Any]:
    import sleuth_config as SC
    from ..loops.registry import LOOPS
    from ..stages import POINTS as STAGE_POINTS, get_stage, stage_ids

    config = ws.config()
    evolution = config.get("evolution") or {}
    active_name = str(evolution.get("pipeline") or "default")
    pipeline = SC.pipeline_for(config, active_name)
    stages = pipeline.get("stages") or {}
    rows = []
    for point in STAGE_POINTS:
        stage_id = str(stages.get(point) or "")
        if not stage_id:
            continue
        spec = get_stage(stage_id)
        rows.append({
            "point": point,
            "stageId": spec.id,
            "version": spec.version,
            "execution": spec.execution,
            "description": spec.description,
            "inputs": STAGE_IO.get(point, {}).get("inputs", []),
            "outputs": STAGE_IO.get(point, {}).get("outputs", []),
            "consumers": STAGE_IO.get(point, {}).get("consumers", []),
            "source": f"config/rsi/pipelines.yaml · stages.{point}",
            "alternatives": stage_ids(point),
        })

    presets = []
    for name in SC.pipeline_names(config):
        try:
            preset = SC.pipeline_for(config, name)
        except Exception:
            continue
        presets.append({"name": name, "description": preset.get("description", ""),
                        "stages": preset.get("stages") or {}})

    algorithm = None
    if algorithm_id:
        descriptor = ws.algorithm(algorithm_id)
        loop = LOOPS.get(descriptor.loop) if descriptor.loop else None
        algorithm = {
            "id": descriptor.id,
            "family": descriptor.family,
            "recipe": descriptor.recipe,
            "loop": descriptor.loop,
            "kind": descriptor.kind,
            "targets": list(descriptor.targets),
            "materials": [{"id": item.id, "role": item.role,
                           "state": item.state} for item in descriptor.materials],
            "budget": descriptor.budget.to_dict(),
            "stateSchema": (loop.state_schema if loop else ""),
            "actions": ([action.to_dict() for action in loop.actions] if loop else []),
        }
    return {
        "schema": "rsi-pipeline-v1",
        "active": active_name,
        "description": pipeline.get("description", ""),
        "stages": rows,
        "presets": presets,
        "algorithm": algorithm,
        "policy": _target_policy(ws),
        "sources": {
            "pipeline": "sleuth.config.yaml · evolution.pipeline",
            "pipelineConfig": evolution.get("pipeline_config") or [],
            "registry": "scripts/evolve/stages.py",
            "loops": "scripts/evolve/loops/registry.py",
        },
        "notes": [
            "Pipeline 只决定六个 stage 点各用哪个实现；搜索循环（轮次、候选池、预算）由 LoopSpec 决定。",
            "Stage 的输入输出与消费者来自注册表与本仓的调用关系；不执行、不改状态。",
            "当前 stage 组合会随 sleuth.config.yaml 的 pipeline/profile 变化，页面读的是解析后的值。",
        ],
    }
