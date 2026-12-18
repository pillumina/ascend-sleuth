# -*- coding: utf-8 -*-
"""搜索循环注册表：名字 → LoopSpec。静态登记，不做动态插件加载。

新增算法只加一条 ``LoopSpec``：声明它改哪些 target、需要哪些样本角色、产出哪些
动作、工厂怎么构造。实验层与驱动只读这张表，不为算法写特例。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .baseline import BaselineLoop
from .budget import Budget
from .contract import ActionSpec, LoopError, LoopSpec
from .decisions import DecisionLog
from .gepa import GepaSession
from .loo import AuditUnit, LooAudit
from .reapo import REAPO_STATE_SCHEMA, ReapoLoop
from .skillopt import SkillOptLoop
from ..targets.registry import TARGETS


def _data(cfg: Dict[str, Any]) -> Dict[str, List[str]]:
    data = cfg.get("data")
    if not isinstance(data, dict):
        return {}
    return {str(key): [str(item) for item in value]
            for key, value in data.items() if isinstance(value, (list, tuple))}


def _budget(cfg: Dict[str, Any], default: int) -> Budget:
    return Budget(target_runs=_target_runs(cfg, default),
                  worker_calls=cfg.get("worker_calls"),
                  tokens=cfg.get("tokens"))


def _target_runs(cfg: Dict[str, Any], default: int) -> int:
    value = cfg.get("target_runs")
    if value is None:
        value = cfg.get("max_metric_calls")
    if value is None:
        value = default
    return int(value)


def _gepa_factory(cfg: Dict[str, Any]) -> GepaSession:
    data = _data(cfg)
    log = DecisionLog(cfg["decision_log"]) if cfg.get("decision_log") else None
    samples = data.get("eval") or data.get("train") or []
    seed = cfg.get("seed_text") or cfg.get("seed_skill") or ""
    return GepaSession(
        seed, samples, seed_files=cfg.get("seed_files") or None,
        max_metric_calls=_target_runs(cfg, 12),
        population=int(cfg.get("population") or 4),
        seed=int(cfg.get("seed") or 0),
        min_score=float(cfg.get("min_score") or 0.0),
        cost_increase_ratio=float(cfg.get("cost_increase_ratio", 0.10)),
        target_skill=str(cfg.get("target") or ""),
        mutable_region=str(cfg.get("component") or ""),
        select_stage=str(cfg.get("select_stage") or "select.pareto"),
        propose_stage=str(cfg.get("propose_stage") or "propose.agent"),
        decision_log=log, run_id=str(cfg.get("run_id") or ""),
        budget=_budget(cfg, 12),
    )


def _reapo_factory(cfg: Dict[str, Any]) -> ReapoLoop:
    data = cfg.get("data")
    if not isinstance(data, dict) or set(data) != {"train"} or not isinstance(data["train"], list):
        raise LoopError("ReAPO accepts only data.train")
    params = {key: cfg.get(key, value) for key, value in REAPO_LOOP.params.items()}
    return ReapoLoop(
        cfg.get("seed_text"), data["train"], **params,
        target=str(cfg.get("target") or "skill"),
        component=str(cfg.get("component") or ""),
        budget=_budget(cfg, 12),
        decision_log=DecisionLog(cfg["decision_log"]) if cfg.get("decision_log") else None,
        run_id=str(cfg.get("run_id") or ""),
    )


def _loo_factory(cfg: Dict[str, Any]) -> LooAudit:
    data = _data(cfg)
    log = DecisionLog(cfg["decision_log"]) if cfg.get("decision_log") else None
    units = []
    for item in cfg.get("units") or []:
        if isinstance(item, AuditUnit):
            units.append(item)
        elif isinstance(item, dict) and item.get("id"):
            units.append(AuditUnit(id=str(item["id"]), label=str(item.get("label") or "")))
        else:
            raise LoopError("units entries must be objects with id")
    samples = data.get("audit") or data.get("eval") or []
    return LooAudit(
        units=units, samples=samples,
        max_audit_calls=_target_runs(cfg, 12),
        shrink_threshold=float(cfg.get("shrink_threshold") or 0.0),
        target_kind=str(cfg.get("target") or ""),
        audit_set=str(cfg.get("audit_set") or ""),
        decision_log=log, run_id=str(cfg.get("run_id") or ""),
        budget=_budget(cfg, 12),
    )


def _skillopt_factory(cfg: Dict[str, Any]) -> SkillOptLoop:
    data = _data(cfg)
    log = DecisionLog(cfg["decision_log"]) if cfg.get("decision_log") else None
    return SkillOptLoop(
        seed_skill=cfg.get("seed_text") or cfg.get("seed_skill") or "",
        train_samples=data.get("train") or [],
        dev_samples=data.get("dev") or [],
        epochs=int(cfg.get("epochs") or 3),
        batch_size=int(cfg.get("batch_size") or 4),
        reflection_minibatch=int(cfg.get("reflection_minibatch") or 2),
        success_threshold=float(cfg.get("success_threshold") or 0.0),
        rejected_memory=int(cfg.get("rejected_memory") or 5),
        max_steps=cfg.get("max_steps"),
        seed=int(cfg.get("seed") or 0),
        target=str(cfg.get("target") or ""),
        component=str(cfg.get("component") or ""),
        budget=_budget(cfg, 12),
        decision_log=log, run_id=str(cfg.get("run_id") or ""),
    )


def _baseline_factory(cfg: Dict[str, Any]) -> BaselineLoop:
    data = _data(cfg)
    samples = data.get("eval") or data.get("train") or []
    return BaselineLoop(
        seed_skill=cfg.get("seed_text") or cfg.get("seed_skill") or "",
        seed_files=cfg.get("seed_files") or None,
        samples=samples,
        target=str(cfg.get("target") or ""),
        component=str(cfg.get("component") or ""),
        max_target_runs=_target_runs(cfg, 12) if cfg.get("target_runs") else None,
        budget=Budget(target_runs=_target_runs(cfg, 12)) if cfg.get("target_runs") else None,
    )


def _help(label: str, description: str, impact: str, example: str = "") -> Dict[str, str]:
    info = {"label": label, "description": description, "impact": impact}
    if example:
        info["example"] = example
    return info


GEPA_LOOP = LoopSpec(
    id="gepa",
    version="v2",
    kind="search",
    targets=tuple(sorted(TARGETS)),
    required_roles=("eval",),
    actions=(
        ActionSpec("evaluate", "target", ("candidate_id", "sample_id"),
                   "在样本上运行指定候选（单文本 skill 或完整 files 快照），返回 score 与 feedback"),
        ActionSpec("reflect", "worker", ("candidate_id",),
                   "对失败样例做反思，返回变异后的候选文本或完整 files 快照"),
    ),
    factory=_gepa_factory,
    params={"population": 4, "seed": 0, "min_score": 0.0,
            "cost_increase_ratio": 0.10,
            "select_stage": "select.pareto", "propose_stage": "propose.agent"},
    param_help={
        "population": _help(
            "候选总数上限",
            "正整数，包含初始版本 C0。",
            "调大可尝试更多版本，预算耗尽或没有可选父版本时仍会提前停止。",
            "设为 4 时最多再生成 3 个候选。"),
        "seed": _help(
            "随机种子",
            "记录实验的整数种子。",
            "当前 GEPA 按分数选择父版本，改变种子不会让同一父版本再次被选中。"),
        "min_score": _help(
            "低分样本阈值",
            "得分小于或等于阈值的样本会交给 Agent 分析。",
            "调高会纳入更多样本，不会改变停止目标。",
            "设为 0.5 时，得分 0.5 的样本也会纳入。"),
        "cost_increase_ratio": _help(
            "Token 增幅阈值",
            "满分样本与 C0 相比，Token 增幅超过此比例才触发成本反思。比例不能为负。",
            "调低会更敏感。缺少用量或基线为零时跳过。",
            "设为 0.1，基线为 1000 时，超过 1100 才触发。"),
        "select_stage": _help(
            "父版本选择策略",
            "select.best 选可用版本中均分最高的。select.pareto 先排除被其他版本全面压过的候选。",
            "两者都跳过已反思的版本。select.none 只评初始版本。"),
        "propose_stage": _help(
            "候选生成方式",
            "propose.agent 让 Agent 按反馈改写，propose.reflection 是旧名称。",
            "propose.critique 要求逐条分析失败差异。propose.none 只评初始版本。"),
    },
    description="根据失败反馈尝试多个改法，默认保留在不同样本上各有长处的版本继续改进。",
    state_schema="agent-gepa-v1",
    restore=GepaSession.from_dict,
    supports_files=True,
)

REAPO_LOOP = LoopSpec(
    id="reapo",
    version="v1",
    kind="search",
    targets=("skill",),
    required_roles=("train",),
    fixed_roles=("train",),
    actions=(
        ActionSpec("evaluate", "target", ("action_id", "candidate_id", "sample_id", "skill"),
                   "评估一个训练样本，返回 score 与可选的训练证据"),
        ActionSpec("optimize", "worker", ("action_id", "candidate_id", "tools", "observation"),
                   "读取上一次工具结果，选择下一项优化工具"),
    ),
    factory=_reapo_factory,
    params={"rounds": 3, "optimizer_model": "", "failure_limit": 15,
            "feedback_mode": "full", "rollback_policy": "agent", "seed": 0},
    param_help={
        "rounds": _help(
            "改写轮数上限",
            "最多改写几轮，填正整数，不计初始版本。",
            "调大可尝试更多改写，每轮还要重新评估。",
            "设为 3 最多改写 3 次。"),
        "optimizer_model": _help(
            "优化模型",
            "传给优化动作的模型名称。",
            "更换模型可能影响改写质量、耗时和费用。请填写执行端可用的模型。"),
        "failure_limit": _help(
            "反馈样本数上限",
            "每次最多提供多少个未满分样本，填正整数。",
            "调大能覆盖更多问题，也会增加反馈长度。",
            "设为 5 时优先提供分数最低的 5 条。"),
        "feedback_mode": _help(
            "反馈详细程度",
            "scores 只保留分数，feedback 增加文字反馈。",
            "full 还保留可用的预期结果、实际结果和 Trace，方便核对失败原因。"),
        "rollback_policy": _help(
            "退化处理方式",
            "agent 交给 Agent 判断是否回退。",
            "on_regression 在训练均分低于父版本时自动回退，持平时不回退。"),
        "seed": _help(
            "优化器随机种子",
            "传给优化动作的整数种子。",
            "执行端支持时，固定种子有助于复现实验，但不能保证模型回答相同。"),
    },
    description="分析失败或低分样本的共同原因，根据反馈修改提示词并重新测试，最后选择已评版本中均分最高的。",
    state_schema=REAPO_STATE_SCHEMA,
    restore=ReapoLoop.from_dict,
)

LOO_LOOP = LoopSpec(
    id="loo",
    version="v2",
    kind="audit",
    targets=("skill", "knowledge", "tooling"),
    required_roles=("audit",),
    actions=(
        ActionSpec("evaluate", "target", ("unit_id", "variant", "sample_id"),
                   "运行 full 或 without:<unit> 变体，返回 score"),
    ),
    factory=_loo_factory,
    params={"units": [], "shrink_threshold": 0.0, "audit_set": ""},
    param_help={
        "units": _help(
            "待审计规则",
            "逐条移除并重新评估的规则列表。每条须有 id，可填写 label。",
            "增加规则会增加对照评估次数。"),
        "shrink_threshold": _help(
            "精简建议阈值",
            "规则效用等于保留规则与移除规则的平均分之差。",
            "效用不高于此值时建议精简。调高会纳入更多规则，不会直接删除。",
            "设为 0 时只建议精简没有提高均分的规则。"),
        "audit_set": _help(
            "审计样本集名称",
            "报告中标记本次审计使用的样本集。",
            "改名方便区分报告，不会替换实际绑定的样本。"),
    },
    description="逐个比较保留和去掉某条规则后的效果，判断哪些内容有帮助，哪些可以考虑精简。",
    state_schema="loo-audit-v1",
    restore=LooAudit.from_dict,
)

SKILLOPT_LOOP = LoopSpec(
    id="skillopt",
    version="v1",
    kind="search",
    targets=tuple(sorted(TARGETS)),
    required_roles=("train", "dev"),
    actions=(
        ActionSpec("evaluate", "target", ("candidate_id", "sample_id", "phase", "skill"),
                   "在训练批或 dev 上运行候选，返回 score；phase 取 train / dev"),
        ActionSpec("reflect", "worker", ("candidate_id", "group", "items"),
                   "对成功或失败组做定向编辑，返回文本提案"),
        ActionSpec("merge", "worker", ("candidate_id", "proposals"),
                   "合并多组提案，返回合并后的文本"),
    ),
    factory=_skillopt_factory,
    params={"epochs": 3, "batch_size": 4, "reflection_minibatch": 2,
            "success_threshold": 0.0, "rejected_memory": 5,
            "max_steps": None, "seed": 0},
    param_help={
        "epochs": _help(
            "训练轮数上限",
            "最多完整遍历训练集几轮，填正整数。",
            "每轮重新打乱样本。调大通常增加评估次数，仍受批次和预算限制。"),
        "batch_size": _help(
            "每批训练样本数",
            "每批取多少条训练样本，填正整数。",
            "调大后每批覆盖更多样本，每轮批次减少。",
            "12 条样本每批 4 条，每轮共 3 批。"),
        "reflection_minibatch": _help(
            "每次反思样本数",
            "成功和失败样本分开反思，每组最多包含这么多条，填正整数。",
            "调小通常需要更多 Worker 调用。"),
        "success_threshold": _help(
            "成功分组阈值",
            "取值 0 到 1，得分严格高于阈值才归入成功组。",
            "调高会让更多样本进入失败组。",
            "设为 0.8 时，得分 0.8 仍归入失败组。"),
        "rejected_memory": _help(
            "保留的失败改写数",
            "保留最近多少份未被接受的改写供后续参考，填非负整数。",
            "调大会增加上下文长度。设为 0 不保留。"),
        "max_steps": _help(
            "训练批次上限",
            "整个训练过程最多处理多少批，填正整数或 null。",
            "null 不额外限制批次。设为 5 时完成第 5 批就停止，即使还没跑完所有轮次。"),
        "seed": _help(
            "样本打乱种子",
            "用于每轮打乱训练样本的整数种子。",
            "固定种子和样本列表可复现分批顺序。换种子可能改变每批遇到的问题。"),
    },
    description="按小批样本总结成功和失败，再改说明；用另一组样本检查，均分严格提高才保留。当前只含快更新。",
    state_schema="skillopt-fast-v1",
    restore=SkillOptLoop.from_dict,
)

BASELINE_LOOP = LoopSpec(
    id="baseline",
    version="v1",
    kind="control",
    targets=tuple(sorted(TARGETS)),
    required_roles=("eval",),
    actions=(
        ActionSpec("evaluate", "target", ("sample_id",),
                   "把 seed 在样本上评一遍，返回 score"),
    ),
    factory=_baseline_factory,
    params={},
    description="对照组：只评 seed，不提案、不选新候选。",
    state_schema="baseline-control-v1",
    restore=BaselineLoop.from_dict,
    supports_files=True,
)

# 接入验收（所有搜索循环）：
# A：LoopSpec 实现、注册、recipe、确定性 mock 测试、准备页可见、文档含来源/预算/角色/偏差。
# B：行为质量有变化的算法，在真实样本与同一 evaluator 上做 baseline/candidate 对照。
# C：生产加固——断点恢复、训练/评测隔离、measurements 覆盖、失败与停止路径、生产文档。
# B/C 是待办，不阻塞 A；新循环在模块顶部加一行指向本节。
LOOPS: Dict[str, LoopSpec] = {
    spec.id: spec.validate()
    for spec in (GEPA_LOOP, LOO_LOOP, BASELINE_LOOP, SKILLOPT_LOOP, REAPO_LOOP)
}


def get_loop(name: str) -> LoopSpec:
    try:
        return LOOPS[name]
    except KeyError as exc:
        raise LoopError(
            f"unknown loop {name!r}; expected one of {sorted(LOOPS)}"
        ) from exc


def loop_ids() -> List[str]:
    return sorted(LOOPS)


def loop_table() -> List[Dict[str, Any]]:
    return [
        {"id": spec.id, "version": spec.version, "kind": spec.kind,
         "targets": list(spec.targets), "roles": list(spec.required_roles),
         "supportsFiles": spec.supports_files, "paramHelp": spec.param_help,
         "actions": [action.to_dict() for action in spec.actions],
         "description": spec.description}
        for spec in (LOOPS[key] for key in sorted(LOOPS))
    ]


def list_loops(kind: Optional[str] = None) -> List[LoopSpec]:
    return [spec for spec in LOOPS.values() if kind is None or spec.kind == kind]


def restore_loop(loop_id: str, state: Dict[str, Any]):
    spec = get_loop(loop_id)
    if spec.restore is None:
        raise LoopError(f"loop {loop_id!r} has no state restore")
    return spec.restore(state)
