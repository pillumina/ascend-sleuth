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
from .rrsi import (DEFAULT_COMPONENTS, DEFAULT_STRUCTURAL, RRSI_STATE_SCHEMA,
                   RrsiLoop)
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


def _rrsi_factory(cfg: Dict[str, Any]) -> RrsiLoop:
    data = cfg.get("data")
    if not isinstance(data, dict) or set(data) != {"train"} or not isinstance(data["train"], list):
        raise LoopError("RRSI accepts only data.train")
    seed_text = cfg.get("seed_text")
    if not isinstance(seed_text, str) or not seed_text.strip():
        raise LoopError("RRSI requires seed_text")
    params = {key: cfg.get(key, value) for key, value in RRSI_LOOP.params.items()}
    return RrsiLoop(
        seed_text, data["train"], **params,
        target=str(cfg.get("target") or ""),
        component=str(cfg.get("component") or ""),
        budget=_budget(cfg, 12),
        decision_log=DecisionLog(cfg["decision_log"]) if cfg.get("decision_log") else None,
        run_id=str(cfg.get("run_id") or ""),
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


def _help(label: str, description: str, impact: str, example: str = "", *,
          unit: str = "", values: Optional[Dict[str, str]] = None,
          freeform: bool = False) -> Dict[str, Any]:
    info: Dict[str, Any] = {"label": label, "description": description, "impact": impact}
    if example:
        info["example"] = example
    if unit:
        info["unit"] = unit
    if values:
        info["values"] = dict(values)
    if freeform:
        info["freeform"] = True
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
            "设为 4 时最多再生成 3 个候选。",
            unit="个候选（正整数，含初始版本 C0）"),
        "seed": _help(
            "随机种子",
            "记录实验的整数种子。",
            "当前 GEPA 按分数选择父版本，改变种子不会让同一父版本再次被选中。",
            "例如：7。只改变记录值，不改变当前选择结果。",
            unit="整数记录值"),
        "min_score": _help(
            "低分样本阈值",
            "得分小于或等于阈值的样本会交给 Agent 分析。",
            "调高会纳入更多样本，不会改变停止目标。",
            "设为 0.5 时，得分 0.5 的样本也会纳入。",
            unit="分数（0–1）；小于或等于阈值的得分进入反思"),
        "cost_increase_ratio": _help(
            "Token 增幅阈值",
            "满分样本与 C0 相比，Token 增幅超过此比例才触发成本反思。比例不能为负。",
            "调低会更敏感。缺少用量或基线为零时跳过。",
            "设为 0.1，基线为 1000 时，超过 1100 才触发。",
            unit="比例（非负数，0.1 表示 10%）"),
        "select_stage": _help(
            "父版本选择策略",
            "select.best 选可用版本中均分最高的。select.pareto 先排除被其他版本全面压过的候选。",
            "两者都跳过已反思的版本。select.none 只评初始版本。",
            "例如：select.best。",
            unit="枚举（父版本选择策略）",
            values={
                "select.best": "选可用版本中均分最高的未反思候选。",
                "select.pareto": "先排除被其他版本在样本上全面压过的候选，再选未反思版本。",
                "select.none": "不选新父版本，只评初始版本。",
            }),
        "propose_stage": _help(
            "候选生成方式",
            "propose.agent 让 Agent 按反馈改写，propose.reflection 是旧名称。",
            "propose.critique 要求逐条分析失败差异。propose.none 只评初始版本。",
            "例如：propose.agent。",
            unit="枚举（候选生成方式）",
            values={
                "propose.agent": "由 Agent 按失败反馈改写候选。",
                "propose.reflection": "propose.agent 的兼容旧名；历史实验仍可读取。",
                "propose.critique": "逐条对照期望、实际结果和反馈，只针对失败差异改写。",
                "propose.none": "不生成候选，只评初始版本。",
            }),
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
            "设为 3 最多改写 3 次。",
            unit="轮（正整数，不计初始版本）"),
        "optimizer_model": _help(
            "优化模型",
            "传给优化动作的模型名称。",
            "更换模型可能影响改写质量、耗时和费用。请填写执行端可用的模型。",
            "例如：填写执行端已配置的 qwen3-32b。",
            unit="文本，模型名称；空串表示由执行端选择可用模型",
            freeform=True),
        "failure_limit": _help(
            "反馈样本数上限",
            "每次最多提供多少个未满分样本，填正整数。",
            "调大能覆盖更多问题，也会增加反馈长度。",
            "设为 5 时优先提供分数最低的 5 条。",
            unit="条样本（正整数）"),
        "feedback_mode": _help(
            "反馈详细程度",
            "scores 只保留分数，feedback 增加文字反馈。",
            "full 还保留可用的预期结果、实际结果和 Trace，方便核对失败原因。",
            "例如：full。",
            unit="枚举（反馈详细程度）",
            values={
                "scores": "只保留每条样本的分数。",
                "feedback": "保留分数和文字反馈。",
                "full": "保留分数、文字反馈，以及可用的预期结果、实际结果和 Trace。",
            }),
        "rollback_policy": _help(
            "退化处理方式",
            "agent 交给 Agent 判断是否回退。",
            "on_regression 在训练均分低于父版本时自动回退，持平时不回退。",
            "例如：on_regression。",
            unit="枚举（退化处理方式）",
            values={
                "agent": "交给 Agent 根据证据判断是否回退。",
                "on_regression": "训练均分低于父版本时自动回退；持平不回退。",
            }),
        "seed": _help(
            "优化器随机种子",
            "传给优化动作的整数种子。",
            "执行端支持时，固定种子有助于复现实验，但不能保证模型回答相同。",
            "例如：7。",
            unit="整数种子"),
    },
    description="分析失败或低分样本的共同原因，根据反馈修改提示词并重新测试，最后选择已评版本中均分最高的。",
    state_schema=REAPO_STATE_SCHEMA,
    restore=ReapoLoop.from_dict,
)

RRSI_LOOP = LoopSpec(
    id="rrsi",
    version="v1",
    kind="search",
    targets=tuple(sorted(TARGETS)),
    required_roles=("train",),
    fixed_roles=("train",),
    actions=(
        ActionSpec("evaluate", "target", ("candidate_id", "sample_id", "phase", "skill"),
                   "在训练样本上跑 seed 或候选，返回 score 与可选的 tokens"),
        ActionSpec("propose", "worker",
                   ("candidate_id", "round", "slot", "max_edits", "skill"),
                   "按编辑预算与探索指令提出一个候选，返回文本与带组件的原子编辑"),
        ActionSpec("screen", "judge",
                   ("candidate_id", "skill", "edits", "components", "samples"),
                   "评估前读候选改动，判是否编码了训练集专有内容"),
    ),
    factory=_rrsi_factory,
    params={"rounds": 6, "candidates": 2, "b_min": 1, "b_max": 3,
            "stall_window": 3, "prune_window": 4, "exploration_slots": 1,
            "noise_band": 0.0, "noise_trials": 1, "noise_z": 2.0,
            "beta0": 0.10, "beta1": 40.0, "w_s": 100.0, "w_c": 15.0, "w_n": 0.5,
            "components": list(DEFAULT_COMPONENTS),
            "structural_components": list(DEFAULT_STRUCTURAL),
            "seed": 0},
    param_help={
        "rounds": _help(
            "搜索轮数上限",
            "最多进行几轮提议、筛查和评估，填正整数。",
            "调大通常增加候选与评估次数，仍受动作边界预算限制。",
            "设为 6 时最多完成 6 轮。",
            unit="轮（正整数）"),
        "candidates": _help(
            "每轮候选数",
            "每轮最多提出并评估几个候选，填正整数。",
            "调大后每轮覆盖更多改法，也会增加筛查与逐样本评估次数。",
            "设为 2 时每轮最多比较 2 个候选。",
            unit="个候选（正整数，每轮）"),
        "b_min": _help(
            "后期编辑数上限",
            "轮次靠后时，一个候选最多包含几处独立编辑，填正整数。",
            "调大让后期候选仍能一次修改多处，但更难判断哪处改动起作用。",
            "设为 1 时最后一轮最多含 1 处编辑。",
            unit="处独立编辑（正整数，末轮上限）"),
        "b_max": _help(
            "前期编辑数上限",
            "搜索开始时，一个候选最多包含几处独立编辑，填正整数且不小于 b_min。",
            "调大让早期更自由地改写；每轮的实际上限还会随轮次向 b_min 递减。",
            "设为 3 时第一轮最多含 3 处编辑。",
            unit="处独立编辑（正整数，首轮上限，且不小于 b_min）"),
        "stall_window": _help(
            "停滞判断窗口",
            "比较当前轮与多少轮之前的 incumbent 分数；变化不超过噪声带时视为停滞。",
            "调大后需要更久没进展才触发探索和精简提示，可能更保守。",
            "设为 3 时比较当前轮与 3 轮前。",
            unit="轮（正整数）"),
        "prune_window": _help(
            "精简观察窗口",
            "判断某个编辑组件近期是否值得保留时，回看最近多少轮的编辑记录。",
            "调大纳入更早的得失记录，调小更关注最近表现；只影响提示，不直接删内容。",
            "设为 4 时只看最近 4 轮。",
            unit="轮（正整数）"),
        "exploration_slots": _help(
            "探索候选名额",
            "检测到停滞后，每轮最多把前几个候选标成探索；填非负整数且不超过 candidates。",
            "调大增加跳出局部最优的机会；设为 0 关闭强制探索提示。",
            "设为 1 且停滞时，第 1 个候选带探索标记。",
            unit="个候选名额（非负整数，且不超过 candidates）"),
        "noise_band": _help(
            "默认噪声带",
            "分数变化不超过此值时不当作有效提升；只在 seed 只评一次时使用。",
            "调大提高接受门槛、减少追逐随机波动；设为 0 只在严格提升时接受。",
            "设为 0.05 时，提升不超过 0.05 不算突破。",
            unit="分数差（非负数，0.05 表示 0.05 分）"),
        "noise_trials": _help(
            "seed 重复评估次数",
            "每条训练样本把初始版本重复评估几次，填正整数。",
            "至少 2 次时会用重复分数估计噪声带；次数越多越能分辨波动，评估成本也按倍数增加。",
            "设为 1 时每样本只评一次，并采用 noise_band。",
            unit="次（正整数，每条样本对 seed 的评估次数）"),
        "noise_z": _help(
            "噪声带倍数",
            "重复评估 seed 时，用几倍标准差乘根号 2 作为噪声带；填非负数。",
            "调大更难接受小幅提升，调小更容易接受波动；重复次数小于 2 时不生效。",
            "设为 2 时，噪声带约为重复均分标准差的 2.83 倍。",
            unit="倍标准差（非负数）"),
        "beta0": _help(
            "基础成本容忍度",
            "分数明显提升超过噪声带时，允许成本比例增加的基础额度；填非负数。",
            "调大更愿意用更高 Token 换提升，调小更看重省成本。",
            "设为 0.1 且分数提升很小时，Token 可增加约 10%。",
            unit="比例（非负数，0.1 表示 10%）"),
        "beta1": _help(
            "成本容忍度增量",
            "分数每提升 1 分，在 beta0 之上额外允许的成本比例；填非负数。",
            "调大让大提升更容易接受较高成本，调小则更保守。",
            "设为 40 且分数提升 0.02 时，额外允许 80% 的成本增加。",
            unit="每 1 分提升的成本比例（非负数，乘以分数提升量）"),
        "w_s": _help(
            "小提升分数权重",
            "提升落在噪声带内时，综合评分里每 1 分改进的权重；填非负数。",
            "调大更偏好略高的分数；只有综合评分大于 0 才会接受。",
            "设为 100 时，分数提升 0.01 贡献 1 分。",
            unit="分数权重（非负数，每 1 分提升的得分）"),
        "w_c": _help(
            "成本惩罚权重",
            "提升落在噪声带内时，Token 成本每增加 100% 所扣的分数；填非负数。",
            "调大更排斥多花 Token 的小改动，调小更容易接受。",
            "设为 15 时，成本增加 50% 扣 7.5 分。",
            unit="分数权重（非负数，每 100% Token 成本增幅所扣的得分）"),
        "w_n": _help(
            "新组件奖励",
            "提升落在噪声带内时，候选尝试此前未用过的编辑组件所加的分数；填非负数。",
            "调大更鼓励换一种组件尝试，可能增加探索但未必提高分数。",
            "设为 0.5 且试了新组件时，综合评分加 0.5。",
            unit="综合评分（非负数，每尝试一个新组件的奖励）"),
        "components": _help(
            "可编辑组件",
            "允许候选改写的组件名称列表，需为非空且不重复的字符串。",
            "缩小列表会限制可改范围；扩大列表让 Agent 尝试更多组件。",
            "默认包含 prompt、control_flow、config、skill 等。",
            unit="组件名称列表（非空、不重复）",
            values={
                "prompt": "提示词类组件。",
                "control_flow": "控制流程类组件。",
                "config": "配置类组件。",
                "output_plumbing": "输出通路类组件。",
                "context_mgmt": "上下文管理类组件。",
                "client_tool": "客户端工具类组件。",
                "skill": "技能类组件。",
                "memory": "记忆类组件。",
                "subagent": "子代理类组件。",
            }),
        "structural_components": _help(
            "结构性组件",
            "components 中视为结构改动的子集；必须是 components 的子集。",
            "这个子集用于区分结构性尝试与普通组件编辑，不能包含列表外的名称。",
            "默认包含 client_tool、skill、memory、subagent。",
            unit="组件名称列表（必须是 components 的子集）",
            values={
                "prompt": "提示词类组件；列入时算结构性尝试。",
                "control_flow": "控制流程类组件；列入时算结构性尝试。",
                "config": "配置类组件；列入时算结构性尝试。",
                "output_plumbing": "输出通路类组件；列入时算结构性尝试。",
                "context_mgmt": "上下文管理类组件；列入时算结构性尝试。",
                "client_tool": "客户端工具类组件；列入时算结构性尝试。",
                "skill": "技能类组件；列入时算结构性尝试。",
                "memory": "记忆类组件；列入时算结构性尝试。",
                "subagent": "子代理类组件；列入时算结构性尝试。",
            }),
        "seed": _help(
            "随机种子记录值",
            "随实验保存的整数种子。",
            "当前 RRSI 的提议由 Agent 执行，筛查与接受步骤不使用该值；改它不会改变选择结果。",
            "例如：7。只改变记录值，不改变提议或选择结果。",
            unit="整数记录值"),
    },
    description="退火编辑预算 + 证据化信用分配 + 泄漏筛查 + 噪声带与成本约束的选择；只读训练集。",
    state_schema=RRSI_STATE_SCHEMA,
    restore=RrsiLoop.from_dict,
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
            "增加规则会增加对照评估次数。",
            "例如：[{\"id\": \"rule-route\", \"label\": \"路由规则\"}]。",
            unit="规则对象列表（可空；每项含 id，可选 label）"),
        "shrink_threshold": _help(
            "精简建议阈值",
            "规则效用等于保留规则与移除规则的平均分之差。",
            "效用不高于此值时建议精简。调高会纳入更多规则，不会直接删除。",
            "设为 0 时只建议精简没有提高均分的规则。",
            unit="分数差（实数；建议精简不高于该效用的规则）"),
        "audit_set": _help(
            "审计样本集名称",
            "报告中标记本次审计使用的样本集。",
            "改名方便区分报告，不会替换实际绑定的样本。",
            "例如：routing-audit-01。",
            unit="文本（报告标签；空串表示不标记名称）"),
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
            "每轮重新打乱样本。调大通常增加评估次数，仍受批次和预算限制。",
            "例如：2 表示完整遍历训练集两轮。",
            unit="轮（正整数，完整遍历训练集的次数）"),
        "batch_size": _help(
            "每批训练样本数",
            "每批取多少条训练样本，填正整数。",
            "调大后每批覆盖更多样本，每轮批次减少。",
            "12 条样本每批 4 条，每轮共 3 批。",
            unit="条训练样本（正整数，每批）"),
        "reflection_minibatch": _help(
            "每次反思样本数",
            "成功和失败样本分开反思，每组最多包含这么多条，填正整数。",
            "调小通常需要更多 Worker 调用。",
            "例如：2 表示每个成功或失败反思组最多取 2 条。",
            unit="条样本（正整数，每个反思组的上限）"),
        "success_threshold": _help(
            "成功分组阈值",
            "取值 0 到 1，得分严格高于阈值才归入成功组。",
            "调高会让更多样本进入失败组。",
            "设为 0.8 时，得分 0.8 仍归入失败组。",
            unit="分数阈值（0–1；得分严格高于阈值才算成功）"),
        "rejected_memory": _help(
            "保留的失败改写数",
            "保留最近多少份未被接受的改写供后续参考，填非负整数。",
            "调大会增加上下文长度。设为 0 不保留。",
            "例如：5 保留最近 5 份未被接受的改写。",
            unit="份改写（非负整数，0 表示不保留）"),
        "max_steps": _help(
            "训练批次上限",
            "整个训练过程最多处理多少批，填正整数或 null。",
            "null 不额外限制批次。设为 5 时完成第 5 批就停止，即使还没跑完所有轮次。",
            "例如：5；留空或填 null 表示不额外限制批次。",
            unit="批（正整数或 null；null 表示不额外限制）"),
        "seed": _help(
            "样本打乱种子",
            "用于每轮打乱训练样本的整数种子。",
            "固定种子和样本列表可复现分批顺序。换种子可能改变每批遇到的问题。",
            "例如：7 会改变各轮样本的打乱顺序。",
            unit="整数种子"),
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
PARAM_HELP_FIELDS = ("label", "description", "impact", "example", "unit")


def param_help_gaps(spec: LoopSpec) -> List[str]:
    """内置循环的参数说明缺口；每个实参都要有含义、作用、影响、单位、示例与默认解释。"""
    gaps: List[str] = []
    for name, default in spec.params.items():
        info = spec.param_help.get(name) or {}
        for key in PARAM_HELP_FIELDS:
            value = info.get(key)
            if not isinstance(value, str) or not value.strip():
                gaps.append(f"{spec.id}.{name}.{key}")
        if isinstance(default, str) and default and not info.get("freeform") and not info.get("values"):
            gaps.append(f"{spec.id}.{name}.values")
        values = info.get("values")
        if isinstance(values, dict):
            if isinstance(default, str) and default not in values:
                gaps.append(f"{spec.id}.{name}.values.default")
            if isinstance(default, list) and any(item not in values for item in default):
                gaps.append(f"{spec.id}.{name}.values.default")
    return gaps


_BUILTIN_LOOPS = (GEPA_LOOP, LOO_LOOP, BASELINE_LOOP, SKILLOPT_LOOP, REAPO_LOOP,
                  RRSI_LOOP)
for _spec in _BUILTIN_LOOPS:
    _spec.validate()
    _gaps = param_help_gaps(_spec)
    if _gaps:
        raise LoopError(f"built-in parameter help incomplete: {_gaps}")
LOOPS: Dict[str, LoopSpec] = {spec.id: spec for spec in _BUILTIN_LOOPS}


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
