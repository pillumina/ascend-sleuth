# -*- coding: utf-8 -*-
"""实验约束集合：把 TargetSpec、Policy、评测面与实验覆盖拼成一份可查看的协议。

每条约束标一类执行方式：

- ``enforced``：程序会拦（路径白名单、spec 校验、预算停止、评分口径）；
- ``instruction``：只有执行者遵守（提示词里的禁令、语义要求）；
- ``review``：需要人确认（答案是否复核、判定者是否看过答案、自动化档位）。

工作区不新增规则；每条都指回它来自哪份配置或哪个注册表。
"""

from __future__ import annotations

from typing import Any, Dict, List

from .context import Workspace, WorkspaceError


def build_protocol(ws: Workspace, algorithm_id: str, target: str, component: str,
                   effective: Dict[str, Any], override: Dict[str, Any], policy_override=None) -> Dict[str, Any]:
    from ..evaluations.registry import get_eval_profile
    from ..targets.registry import TARGETS

    descriptor = ws.algorithm(algorithm_id)
    spec = TARGETS.get(target)
    if spec is None:
        raise WorkspaceError("E_UNKNOWN_TARGET", f"未知优化对象 {target!r}")
    profile = get_eval_profile(spec.eval_profile_id)
    policy = policy_override if policy_override is not None else ws.policy()
    objective = policy.get("objective") or {}
    cost = policy.get("cost") or {}
    autonomy = policy.get("autonomy") or {}
    samples_policy = policy.get("samples") or {}

    items: List[Dict[str, Any]] = []

    def add(item_id: str, title: str, detail: str, kind: str, source: str,
            rule: str = "") -> None:
        items.append({"id": item_id, "title": title, "detail": detail,
                      "kind": kind, "source": source, "rule": rule})

    goal = str(override.get("goal") or "").strip()
    add("goal", "实验目标", goal or "未填写",
        "instruction" if goal else "review", "本次实验覆盖",
        "" if goal else "在 Experiment Override 里写一句要验证什么；没有目标时报告无法回答「这次实验为了什么」。")

    add("object", "优化对象",
        f"{spec.id} · {spec.change_surface}；目标组件：{component or '未填写'}",
        "enforced" if component else "review",
        f"TargetSpec({spec.id})",
        "" if component else "目标组件用于判定自动化档位与报告归档；先填组件路径或标识。")

    add("allowed", "允许修改范围",
        "、".join(spec.allowed_paths) or "未登记",
        "enforced", f"TargetSpec({spec.id}).allowed_paths")

    add("forbidden", "禁止修改范围",
        "、".join(spec.forbidden_paths) or "未登记",
        "enforced", f"TargetSpec({spec.id}).forbidden_paths")

    add("checks", "正确性要求",
        "、".join(spec.required_checks) or "未登记",
        "enforced", f"TargetSpec({spec.id}).required_checks",
        "候选在 apply 前必须过这些检查；检查不过的候选不进入评分。")

    hard = objective.get("hard_constraints") or []
    add("hard", "硬约束",
        "、".join(str(item) for item in hard) or "未配置",
        "review", "sleuth.config.yaml · evolution.policy.objective.hard_constraints",
        "正式 Gate 验收时逐项验证；功能驱动完成不代表这些语义要求已通过。")

    add("regression", "回归要求",
        f"core 回归目标 {samples_policy.get('core_regression', '未配置')} 条；"
        f"test 目标 {samples_policy.get('test', '未配置')} 条（搜索不可读 test）。",
        "review", "sleuth.config.yaml · evolution.policy.samples")

    add("scoring", "评分方式",
        f"主指标 {objective.get('primary') or '未配置'}；评测面 {profile.id}"
        f"（{'已实现' if profile.implemented else '未实现'}）；主成本维度 "
        f"{cost.get('primary_dimension') or '未配置'}。",
        "enforced" if profile.implemented else "review",
        f"evaluator({profile.id}) + sleuth.config.yaml · evolution.policy",
        "" if profile.implemented else "评测面未实现时只能记录 exploratory 结论。")

    budget = effective.get("budget") or {}
    budget_text = "、".join(f"{key}={value}" for key, value in sorted(budget.items())) or "未设置"
    add("budget", "预算约束", budget_text,
        "enforced", f"recipe/全局配置 · {descriptor.id}",
        "预算按循环记账；用满即停，停止原因写进结果。")

    roles = sorted((override.get("samples") or {}).keys())
    add("visibility", "数据可见范围",
        f"本次实验声明的样本角色：{'、'.join(roles) or '未选择'}；test 角色不在搜索可见范围内。",
        "enforced", "ExperimentSpec.samples + loops.contract.SAMPLE_ROLES")

    add("isolation", "判定隔离",
        "程序只能确认 test 用途样本没有进入搜索角色，不能确认执行时 agent 是否读过测试答案。",
        "review", "dataset.check(dataset.leakage_isolation)")

    add("autonomy", "审批档位",
        f"{autonomy.get('default') or '未配置'}"
        f"（auto_merge={'开' if (autonomy.get('auto_merge') or {}).get('enabled') else '关'}）。",
        "review", "sleuth.config.yaml · evolution.policy.autonomy")

    user_rules = override.get("userRules") or []
    if isinstance(user_rules, list):
        for index, rule in enumerate(user_rules):
            text = str(rule).strip()
            if text:
                add(f"user-{index}", "用户补充要求", text, "instruction", "本次实验覆盖")

    for item in items:
        item["summary"] = _summary(item)

    counts = {kind: sum(1 for item in items if item["kind"] == kind)
              for kind in ("enforced", "instruction", "review")}
    return {
        "schema": "rsi-protocol-v1",
        "items": items,
        "counts": counts,
        "notes": [
            "程序可强制的约束由现有校验与预算执行；工作区不新增门禁。",
            "需要 agent 遵守的条目会原样写进执行包的 AGENT-TASK.md。",
            "需要人工审核的条目不会因为实验跑完而自动通过。",
        ],
    }


def _summary(item: Dict[str, Any]) -> str:
    if len(item["detail"]) <= 80:
        return item["detail"]
    return item["detail"][:80] + "…"
