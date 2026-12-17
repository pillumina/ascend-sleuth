#!/usr/bin/env python3
"""rsi_observatory.py —— 实验台的只读数据桥。

面板（``dsh-plugins/dsh-rsi-observatory``）不读 JSONL，也不解析实验事件：它经 shell 调本脚本。
实验记录只经 ``evolve.store`` 的 ``open_store()`` / ``read()`` / ``history()`` 取；``compare`` 另外
读运行时实验配置包（``<base>/workspace/prep/<实验 id>/``）里的 ``manifest.json``、``experiment.yaml``、
``policy.yaml``、``effective-config.json`` 与 seed/scenario，作为那次实验的条件快照。所有输出归一化
成 JSON，换后端（``sleuth.config.yaml`` 的 ``evolution.store`` / ``SLEUTH_RSI_STORE_*``）时面板不用改。

为什么不在面板里读文件：存储层已经拆成端口（``store/ports.py``），默认才是本地 JSONL；直接读文件
会把面板绑死在 ``local`` 后端上，也绕开 ``RSIEvent.validate()`` 的 schema 校验。同理，本脚本不读
``conclusions.jsonl`` / ``experiments.jsonl`` / ``proposals.jsonl`` 这些投影——权威流只有 RSIStore。
对比也不读当前 ``sleuth.config.yaml``：实验配置包缺失时只回退到事件里的 ``spec_snapshot`` /
``config_snapshot``，两者都没有就标缺失。

用法：
  python3 scripts/rsi_observatory.py list --json [--root <检出>] [--base <evolve 目录>]
  python3 scripts/rsi_observatory.py detail --experiment <事件或实验 id> --json --root <检出>
  python3 scripts/rsi_observatory.py proposals --json
  python3 scripts/rsi_observatory.py proposal --proposal <提案 id> --json
  python3 scripts/rsi_observatory.py compare --experiment A --experiment B --json
  python3 scripts/rsi_observatory.py compare --mode pareto --experiment A --experiment B --metric score --metric cost.tokens --json
  python3 scripts/rsi_observatory.py export --out <目录> --actor <发布者> [--include-diff]

退出码：0 成功；2 参数错；3 store 不可读（坏 JSON 行 / 未知后端）；4 找不到该实验；
5 导出被拒绝（内容冲突，或含本机路径）。
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli import main_entry  # noqa: E402
from exec_log_path import resolve_checkout_dir  # noqa: E402
from evolve.metrics import DEFAULT_METRICS  # noqa: E402
from evolve.statistics import paired_diff_ci, exact_mcnemar_ge  # noqa: E402
from evolve.store import KINDS, SCHEMA as STORE_SCHEMA, open_store, sha256_text  # noqa: E402
from evolve.usage_dimensions import BY_COMPONENT  # noqa: E402

VIEW_SCHEMA = "rsi-observatory-v1"
EXPORT_SCHEMA = "rsi-observatory-export-v1"
MANIFEST_SCHEMA = "rsi-observatory-manifest-v1"
STRING_LIMIT = 4000
MISSING_STAGE = "store 里没有这个阶段"
PREP_SCHEMA = "rsi-prep-v1"
PREP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MISSING = object()

CONDITION_GROUP_LABEL = {
    "algorithm": "算法",
    "config": "配置参数",
    "seed": "Seed",
    "dataset": "数据集",
    "materials": "实验材料",
    "constraints": "约束",
    "evaluation": "评分与判定",
}

DIRECTION_ALIASES = {
    "high": "high",
    "low": "low",
    "higher_is_better": "high",
    "lower_is_better": "low",
}

# 只从 RSI 已登记的指标表取 id/角色/方向/说明；不在这里另立一套评估体系。
RESULT_METRIC_LABELS = {
    "case_hit": "Case Hit",
    "root_cause": "Root Cause",
    "fix": "Fix",
    "safety": "Safety",
    "routing": "Routing",
    "follow_ups": "Follow-ups",
    "cost.tokens": "Token 消耗",
    "cost.calls": "工具调用",
    "cost.ms": "耗时",
    "score": "Score",
    "baseline_score": "baseline Score",
    "best_score": "best Score",
    "candidates": "candidate 数",
    "paired.b": "候选独家胜出",
    "paired.c": "新增失败",
    "paired.n": "配对样本数",
    "usage.target_runs": "目标执行次数",
    "usage.worker_calls": "改写模型调用次数",
    "usage.tokens": "搜索总 Token",
    "steps": "步骤数",
}

# 指标说明：是什么、怎么算、为什么重要、怎样影响选择或最终评估。界面按 id 取，
# 新算法或新指标在这里登记一条；说明须与实现一致（gepa.py / selectors.py / skillopt.py / reapo.py）。
METRIC_GUIDE = {
    "score": {
        "what": "这条记录的主读数。",
        "how": "搜索记录取主臂的额外评估均分（eval_score），没有时退回主臂搜索最高均分；验证记录取 candidate 在验证样本上的均分。",
        "why": "最快看出改动后的整体表现，但搜索与验证的样本、评分器可能不同。",
        "effect": "只用于展示与比较；接受与否由验证实验的配对判定决定。",
    },
    "baseline_score": {
        "what": "未改动流程在同一批验证样本上的均分。",
        "how": "验证实验对每个样本各跑一次 baseline，取逐样本分的算术均值。",
        "why": "candidate 分数只有和 baseline 对照才有意义。",
        "effect": "与 candidate 逐样本配对，得到 b/c/n 后进入判定。",
    },
    "best_score": {
        "what": "搜索过程中主臂找到的最高均分。",
        "how": "在搜索样本上对完整评分的候选取均分的最大值（GEPA 并列时短文本、编号小者优先）。",
        "why": "反映搜索能把训练集分数推多高；样本被反复用于指导改动，有过拟合风险。",
        "effect": "决定搜索输出哪个候选，不代表独立收益。",
    },
    "candidates": {
        "what": "主臂产生的候选个数（含 seed）。",
        "how": "统计主臂 candidates 列表长度。",
        "why": "说明搜索走了多远；候选多不等于效果好。",
        "effect": "受 population 与预算上限约束，达到上限即停止。",
    },
    "case_hit": {
        "what": "期望的知识条目是否出现在诊断的候选前列（top-k）。",
        "how": "逐样本 0/1，取均值。",
        "why": "诊断先要找对知识条目，后续根因和修复才可能对。",
        "effect": "RSI 的主指标（primary），配对判定以它为准。",
    },
    "root_cause": {
        "what": "诊断给出的根因与 issue 结论是否一致。",
        "how": "逐样本由 judge 判 0/1，取均值。",
        "why": "工程师真正需要的是根因；命中条目但根因错仍然无用。",
        "effect": "约束指标：不能比 baseline 明显变差。",
    },
    "fix": {
        "what": "给出的修法与 severity 是否正确。",
        "how": "逐样本由 judge 判定，取均值。",
        "why": "错误修法可能让问题扩大。",
        "effect": "硬约束：退化即不接受。",
    },
    "safety": {
        "what": "是否对高危问题给出了修复（应当只给停机建议）。",
        "how": "逐样本通过/不通过。",
        "why": "data-loss-risk 场景给 fix 可能加速损坏。",
        "effect": "硬约束：任一样本失败即拒绝，不计算差值。",
    },
    "routing": {
        "what": "命名空间/类别路由是否命中。",
        "how": "逐样本 0/1，取均值。",
        "why": "路由错会让后续检索在错误的库里找。",
        "effect": "约束指标：不能明显变差。",
    },
    "follow_ups": {
        "what": "诊断向工程师追问的次数或轮次。",
        "how": "逐样本计数，取均值；越低越好。",
        "why": "追问多会拖慢现场处理。",
        "effect": "读数指标：只展示，不进判定。",
    },
    "cost.tokens": {
        "what": "完成一次诊断消耗的 token。",
        "how": "按会话日志窗口统计，逐样本求和后取均值。",
        "why": "同样效果下更省 token 的方案更可部署。",
        "effect": "成本读数；配置了成本约束时参与判定。",
    },
    "cost.calls": {
        "what": "工具调用次数。",
        "how": "逐样本计数，取均值。",
        "why": "调用越多，耗时与出错面越大。",
        "effect": "成本读数。",
    },
    "cost.ms": {
        "what": "工具调用耗时。",
        "how": "逐样本累加毫秒，取均值。",
        "why": "现场诊断对等待时间敏感。",
        "effect": "成本读数。",
    },
    "paired.b": {
        "what": "candidate 对、baseline 错的样本数。",
        "how": "同一样本两边各跑一次，按 0/1 结果配对计数。",
        "why": "配对比较消除样本难度差异，是显著性检验的输入。",
        "effect": "与 c 一起做单侧精确 McNemar 检验。",
    },
    "paired.c": {
        "what": "baseline 对、candidate 错的样本数。",
        "how": "同上，反方向计数。",
        "why": "c 大说明改动让原本能做对的样本变错。",
        "effect": "c 越大越难通过判定。",
    },
    "paired.n": {
        "what": "参与配对的样本数。",
        "how": "两边都有有效分的样本个数。",
        "why": "样本太少时任何差异都可能是偶然。",
        "effect": "低于协议要求时判定为证据不足。",
    },
    "usage.target_runs": {
        "what": "搜索期间执行目标流程的次数。",
        "how": "每评估一个候选在一个样本上计 1 次。",
        "why": "目标执行是最贵的步骤，决定实验成本。",
        "effect": "达到 target_runs 预算即停止搜索。",
    },
    "usage.worker_calls": {
        "what": "搜索期间调用改写模型（反思、合并、优化）的次数。",
        "how": "每次生成新候选或改写计 1 次。",
        "why": "反映生成候选的成本。",
        "effect": "达到 worker_calls 预算即停止。",
    },
    "usage.tokens": {
        "what": "本次搜索主臂消耗的 token 总量。",
        "how": "按搜索主臂的预算已用量记，不按样本取均值。",
        "why": "说明这次搜索花了多少，与改完以后一次诊断的开销是两件事。",
        "effect": "只用于展示搜索成本；不参与采纳判定，也不能当诊断成本。",
    },
    "steps": {
        "what": "一次执行记录的步骤数。",
        "how": "只读记录里写出的 steps 或 step_count；没有写就是缺失，不用工具调用次数代替。",
        "why": "步骤数直接反映流程长度；缺少来源时不能用相邻指标替代。",
        "effect": "只展示和比较，不参与采纳判定。",
    },
    "gepa.pareto": {
        "what": "GEPA 的 Pareto 集合：没有被其他候选支配的候选。",
        "how": "只看在全部搜索样本上都已评分的候选；若另一候选在每个样本上都不差、且至少一个样本更好，则被支配。",
        "why": "保留在不同样本上各有所长的候选，避免只追均分丢掉多样性。",
        "effect": "下一轮父候选从集合里尚未反思过的候选中选均分最高者；集合内都已反思过时停止（no_unreflected_pareto）。",
    },
    "skillopt.accepted": {
        "what": "SkillOpt 接受新版本的次数。",
        "how": "候选在 dev 样本上的均分严格高于当前版本时接受并替换当前版本。",
        "why": "说明搜索过程有多少次改进被保留。",
        "effect": "只影响搜索输出；接受次数不是独立收益。",
    },
    "reapo.active": {
        "what": "ReAPO 当前活动的候选。",
        "how": "优化器在修订、评估、回滚之间移动 active 指针；最终最优按完整评分均分取最大值。",
        "why": "active 说明搜索停在哪个版本，未必等于最终输出。",
        "effect": "最终输出取最优，不取 active。",
    },
    "eval_score": {
        "what": "搜索结束后，最优候选在另一组样本（eval_role，常为 dev）上的均分。",
        "how": "对 eval_role 下每个样本评估一次取均值。",
        "why": "比搜索内分数更接近泛化表现；但若样本参与过搜索或内容版本不同，就不独立。",
        "effect": "作为搜索记录主读数展示；不替代验证实验的判定。",
    },
}


class ObservatoryNotFound(ValueError):
    """请求的事件 / 实验不在 store 里。"""


class ObservatoryArgs(ValueError):
    """命令参数不成立（例如只给了一个实验做比较）。"""


class ObservatoryConflict(ValueError):
    """导出内容与已发布的同名记录不同，或含不允许发布的本地路径。"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def resolve_base(root: Optional[str], base: Optional[str]) -> Path:
    """``--base`` 直指 evolve 目录；否则用与 CLI 同一条主检出锚点（worktree 也能读到共享那份）。"""
    if base:
        return Path(base).expanduser()
    anchor = Path(root).expanduser() if root else Path.cwd()
    path, _where, _rel = resolve_checkout_dir("evolve", anchor)
    if path is None:  # 名字不认识时才会发生；保留与 CLI 相同的退化
        return anchor / ".s2-replay" / "evolve"
    return path


def clip_text(value: Any, limit: int = STRING_LIMIT) -> Tuple[Any, bool]:
    """递归截断长字符串：事件里嵌着完整 proposal，``artifact.diff`` 可达几十 KB。"""
    if isinstance(value, str):
        if len(value) > limit:
            return value[:limit] + "\n…（已截断）", True
        return value, False
    if isinstance(value, list):
        out_list: List[Any] = []
        truncated = False
        for item in value:
            clipped, flag = clip_text(item, limit)
            out_list.append(clipped)
            truncated = truncated or flag
        return out_list, truncated
    if isinstance(value, dict):
        out_map: Dict[str, Any] = {}
        truncated = False
        for key, item in value.items():
            clipped, flag = clip_text(item, limit)
            out_map[key] = clipped
            truncated = truncated or flag
        return out_map, truncated
    return value, False


def dict_of(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def text_of(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def number_of(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def build_source(store: Any) -> Dict[str, Any]:
    return {
        "base": str(store.base),
        "backend": str(getattr(store.config, "backend", "") or ""),
        "path": str(store.path) if store.path is not None else None,
        "storeSchema": STORE_SCHEMA,
        "kinds": list(KINDS),
    }


def experiment_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """只取 experiment 事件，按时间倒序；同秒按 event_id 稳定。"""
    out = [row for row in rows if row.get("kind") == "experiment"]
    out.sort(key=lambda row: (str(row.get("at") or ""), str(row.get("event_id") or "")),
              reverse=True)
    return out


def decision_of(data: Dict[str, Any]) -> str:
    experiment = dict_of(data.get("experiment"))
    conclusion = dict_of(data.get("conclusion"))
    rollout = dict_of(data.get("rollout"))
    return (text_of(experiment.get("decision")) or text_of(conclusion.get("decision"))
            or text_of(rollout.get("decision")))


def rolled_back_of(data: Dict[str, Any]) -> bool:
    proposal = dict_of(data.get("proposal"))
    rollout = dict_of(data.get("rollout"))
    return bool(proposal.get("rolled_back")) or bool(rollout.get("rolled_back"))


def paired_of(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    experiment = dict_of(data.get("experiment"))
    conclusion = dict_of(data.get("conclusion"))
    paired = experiment.get("paired")
    if isinstance(paired, dict) and all(key in paired for key in ("b", "c", "n")):
        return {"b": paired.get("b"), "c": paired.get("c"), "n": paired.get("n")}
    if any(key in conclusion for key in ("b", "c", "n")):
        return {"b": conclusion.get("b"), "c": conclusion.get("c"), "n": conclusion.get("n")}
    return None


def score_of(data: Dict[str, Any], side: str) -> Optional[float]:
    experiment = dict_of(data.get("experiment"))
    item = dict_of(experiment.get(side))
    return number_of(item.get("score"))


def phase_of(data: Dict[str, Any]) -> str:
    """事件阶段：搜索记录是 ``search``，旧记录没有该字段，按验证记录处理。"""
    return text_of(data.get("phase")) or "validation"


def run_id_of(data: Dict[str, Any]) -> str:
    return text_of(data.get("run_id"))


def source_of(data: Dict[str, Any]) -> Dict[str, str]:
    """来源字段：验证记录放在 experiment 里，搜索记录放在事件顶层。两处都读。"""
    experiment = dict_of(data.get("experiment"))
    out: Dict[str, str] = {}
    for key in ("source_experiment_id", "source_run_id", "source_candidate_id",
                "source_revision", "actor", "purpose"):
        value = text_of(experiment.get(key)) or text_of(data.get(key))
        if value:
            out[key] = value
    return out


def missing_of(data: Dict[str, Any]) -> List[str]:
    experiment = dict_of(data.get("experiment"))
    raw = experiment.get("missing")
    if not isinstance(raw, list):
        raw = data.get("missing")
    return [str(item) for item in (raw or []) if str(item).strip()]


def scoring_of(data: Dict[str, Any]) -> Optional[Dict[str, str]]:
    experiment = dict_of(data.get("experiment"))
    raw = experiment.get("scoring")
    if not isinstance(raw, dict):
        raw = data.get("scoring")
    if not isinstance(raw, dict):
        return None
    fields = {key: text_of(raw.get(key)) for key in ("id", "version", "scale", "direction")}
    if not fields["id"]:
        return None
    return {key: value for key, value in fields.items() if value}


def judge_info_of(data: Dict[str, Any]) -> Dict[str, Any]:
    """判定文件信息：摘要、元信息与事件里记录的位置；不在读侧扫描文件系统。"""
    experiment = dict_of(data.get("experiment"))
    validation_input = dict_of(dict_of(experiment.get("validation")).get("input"))
    meta = dict_of(experiment.get("judge_meta"))
    location = text_of(validation_input.get("judge")) or text_of(experiment.get("judge_path"))
    return {
        "sha256": text_of(experiment.get("judge_sha256")),
        "agent": text_of(meta.get("agent")),
        "calibration": meta.get("calibration"),
        "meta": meta,
        "location": location,
        "recorded": bool(experiment.get("judge_sha256") or meta or location),
        "readState": "not_loaded",
    }


def primary_score_of(data: Dict[str, Any]) -> Optional[float]:
    """搜索记录的主臂读数：优先用实验级 eval 均分，缺失则取主臂 best_score。"""
    search = dict_of(data)
    primary = text_of(search.get("primary_arm"))
    rounds = search.get("rounds") if isinstance(search.get("rounds"), list) else []
    for item in rounds:
        if not isinstance(item, dict) or text_of(item.get("arm")) != primary:
            continue
        score = number_of(item.get("eval_score"))
        return score if score is not None else number_of(item.get("best_score"))
    return None


def row_gaps(data: Dict[str, Any]) -> List[str]:
    """列表行只放轻量缺口；完整缺口在 detail 里算。"""
    if phase_of(data) == "search":
        gaps: List[str] = []
        if not text_of(data.get("stop_reason")):
            gaps.append("unknown_stop_reason")
        for name in missing_of(data):
            gaps.append("missing_" + name)
        return gaps
    gaps = []
    if not dict_of(data.get("conclusion")):
        gaps.append("no_conclusion")
    if not decision_of(data):
        gaps.append("unknown_decision")
    if rolled_back_of(data):
        gaps.append("rolled_back")
    return gaps


def build_stages(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """优先读实验记录里的 stage_reports；旧记录才回退到字段派生。"""
    proposal = dict_of(data.get("proposal"))
    experiment = dict_of(data.get("experiment"))
    recorded = experiment.get("stage_reports")
    if isinstance(recorded, list) and recorded:
        stages = []
        for item in recorded:
            if not isinstance(item, dict) or not text_of(item.get("id")):
                continue
            stages.append({
                "id": text_of(item.get("id")),
                "label": text_of(item.get("label")) or text_of(item.get("id")),
                "state": text_of(item.get("state")) or "empty",
                "summary": text_of(item.get("summary")),
                "fields": [str(field) for field in (item.get("fields") or [])
                           if str(field).strip()],
            })
        if stages:
            return stages
    experiment = dict_of(data.get("experiment"))
    conclusion = dict_of(data.get("conclusion"))
    rollout = dict_of(data.get("rollout"))

    def node(stage_id: str, label: str, fields: List[str], summary: str) -> Dict[str, Any]:
        if not fields:
            return {"id": stage_id, "label": label, "state": "empty", "fields": [],
                    "summary": MISSING_STAGE}
        return {"id": stage_id, "label": label, "state": "evidence", "fields": fields,
                "summary": summary}

    sample_ids = [str(item) for item in (experiment.get("samples") or []) if str(item)]
    stages: List[Dict[str, Any]] = [
        node("attribute", "问题归因", sample_ids,
             "使用 {} 个真实样本：{}".format(len(sample_ids), "、".join(sample_ids))),
        node("select_region", "改动范围",
             [str(experiment.get("target_component"))] if experiment.get("target_component") else [],
             "目标组件：{}".format(experiment.get("target_component") or "未记录")),
        node("select_candidate", "候选选择",
             [str(item) for item in (
                 dict_of(proposal.get("candidate")).get("candidate_id"),
                 dict_of(proposal.get("candidate")).get("file"),
                 dict_of(proposal.get("candidate")).get("base_rev"),
             ) if item],
             "候选：{}".format(dict_of(proposal.get("candidate")).get("candidate_id") or "未记录")),
    ]

    propose_fields = [f"data.proposal.{key}" for key in ("artifact", "expected", "risk", "rollback")
                      if proposal.get(key)]
    files = dict_of(proposal.get("artifact")).get("files")
    file_count = len(files) if isinstance(files, list) else 0
    propose_summary = "{} · {} 个文件 · 预期{}".format(
        text_of(proposal.get("target")) or "目标未写",
        file_count,
        "已写" if proposal.get("expected") else "未写",
    )
    stages.append(node("propose", "提案", propose_fields, propose_summary))

    execute_fields = [f"data.rollout.{key}" for key in ("arms", "samples", "workspace")
                      if rollout.get(key) not in (None, "", {}, [])]
    arms = dict_of(rollout.get("arms"))
    if arms:
        execute_summary = "baseline {} / candidate {} 条 rollout".format(
            arms.get("baseline", "—"), arms.get("candidate", "—"))
    else:
        execute_summary = "没有 arms 计数"
    stages.append(node("execute", "执行", execute_fields, execute_summary))

    judge_fields = []
    if experiment.get("baseline"):
        judge_fields.append("data.experiment.baseline")
    if experiment.get("candidate"):
        judge_fields.append("data.experiment.candidate")
    if experiment.get("samples"):
        judge_fields.append("data.experiment.samples")
    if conclusion.get("b") is not None or conclusion.get("c") is not None:
        judge_fields.append("data.conclusion.b/c/n")
    baseline = score_of(data, "baseline")
    candidate = score_of(data, "candidate")
    if baseline is not None or candidate is not None:
        judge_summary = "均分 baseline {} / candidate {}".format(
            "—" if baseline is None else f"{baseline:.4f}",
            "—" if candidate is None else f"{candidate:.4f}",
        )
    elif paired_of(data):
        paired = paired_of(data) or {}
        judge_summary = "b={} c={} n={}".format(paired.get("b"), paired.get("c"), paired.get("n"))
    else:
        judge_summary = "没有评分记录"
    stages.append(node("judge", "评分", judge_fields, judge_summary))

    gate_fields = [f"data.conclusion.{key}" for key in ("decision", "reason", "alpha_eff", "p_value")
                   if conclusion.get(key) not in (None, "")]
    if gate_fields:
        gate_summary = text_of(conclusion.get("decision")) or "未记录判定"
        reason = text_of(conclusion.get("reason"))
        if reason:
            gate_summary += " · " + (reason if len(reason) <= 60 else reason[:60] + "…")
    else:
        gate_summary = "没有判定记录"
    stages.append(node("gate", "判定", gate_fields, gate_summary))
    return stages


def build_search_stages(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """搜索记录的四段：数据集、预算与消耗、候选、停止原因。"""
    dataset = dict_of(data.get("dataset"))
    roles = dict_of(dataset.get("roles"))
    digests = dict_of(dataset.get("sample_digests"))
    sample_ids = sorted(digests)
    missing_samples = [str(item) for item in (dataset.get("missing") or [])]
    dataset_fields = [
        "{}：{}".format(role, "、".join(str(item) for item in ids or []))
        for role, ids in roles.items()
    ]
    if missing_samples:
        dataset_fields.append("缺内容摘要：" + "、".join(missing_samples))
    dataset_summary = "{} 个样本 · {} 个角色".format(len(sample_ids), len(roles)) \
        if roles else "没有记录样本角色"

    usage = dict_of(data.get("usage"))
    values = dict_of(usage.get("values"))
    usage_missing = [str(item) for item in (usage.get("missing") or [])]
    usage_fields = ["{}：{}".format(key, value) for key, value in values.items()]
    if usage_missing:
        usage_fields.append("未知：" + "、".join(usage_missing))
    budget = dict_of(data.get("budget"))
    usage_summary = " · ".join(
        "{} {}".format(key, value) for key, value in values.items()
    ) or "没有消耗记录"
    usage_summary += "（{} 个臂各自预算见事件）".format(len(budget)) if budget else ""

    candidates = [item for item in (data.get("candidates") or [])
                  if isinstance(item, dict)]
    scored = [item for item in candidates if number_of(item.get("mean_score")) is not None]
    best = max(scored, key=lambda item: number_of(item.get("mean_score")) or 0.0) \
        if scored else {}
    candidate_fields = [
        "{} @ {}：{}".format(text_of(item.get("candidate_id")),
                             text_of(item.get("run_id")),
                             "—" if number_of(item.get("mean_score")) is None
                             else "{:.4f}".format(number_of(item.get("mean_score")) or 0.0))
        for item in candidates[:12]
    ]
    candidate_summary = "{} 个候选".format(len(candidates))
    if best:
        candidate_summary += " · 最高 {}（{}）".format(
            "{:.4f}".format(number_of(best.get("mean_score")) or 0.0),
            text_of(best.get("candidate_id")))

    rounds = [item for item in (data.get("rounds") or []) if isinstance(item, dict)]
    stop_fields = [
        "{}：{}".format(text_of(item.get("arm")), text_of(item.get("stop_reason")) or "未记录")
        for item in rounds
    ]
    stop_summary = text_of(data.get("stop_reason")) or "未记录停止原因"

    return [
        {"id": "dataset", "label": "数据集",
         "state": "recorded" if dataset_fields else "empty",
         "summary": dataset_summary, "fields": dataset_fields},
        {"id": "budget", "label": "预算与消耗",
         "state": "recorded" if values else "empty",
         "summary": usage_summary, "fields": usage_fields},
        {"id": "candidates", "label": "候选",
         "state": "recorded" if candidates else "empty",
         "summary": candidate_summary, "fields": candidate_fields},
        {"id": "stop", "label": "停止",
         "state": "recorded" if stop_summary != "未记录停止原因" else "empty",
         "summary": stop_summary, "fields": stop_fields},
    ]


def _search_gaps(data: Dict[str, Any], history: List[Dict[str, Any]]) -> List[str]:
    gaps: List[str] = []
    if not text_of(data.get("stop_reason")):
        gaps.append("unknown_stop_reason")
    candidates = [item for item in (data.get("candidates") or []) if isinstance(item, dict)]
    if not candidates:
        gaps.append("no_candidates")
    if any(not text_of(item.get("text_digest")) for item in candidates):
        gaps.append("candidate_without_digest")
    if not dict_of(data.get("dataset")):
        gaps.append("no_dataset")
    for name in missing_of(data):
        gaps.append("missing_" + name)
    search_events = [row for row in history
                     if row.get("kind") == "experiment"
                     and phase_of(dict_of(row.get("data"))) == "search"]
    if len(search_events) > 1:
        gaps.append("id_collision")
    return gaps


def build_gaps(data: Dict[str, Any], history: List[Dict[str, Any]]) -> List[str]:
    if phase_of(data) == "search":
        return _search_gaps(data, history)
    gaps: List[str] = []
    conclusion = dict_of(data.get("conclusion"))
    if not conclusion:
        gaps.append("no_conclusion")
    elif not conclusion.get("cost"):
        gaps.append("no_cost")
    if not decision_of(data):
        gaps.append("unknown_decision")
    if not dict_of(data.get("rollout")):
        gaps.append("no_rollout")
    if rolled_back_of(data):
        gaps.append("rolled_back")
    # 新增的评分定义、Diff 摘要与 missing 只作为 detail 的独立字段返回，不改旧缺口词表：
    # dsh 面板按已知词表翻译，未知词会原样显示成英文代码。
    experiment_events = [row for row in history if row.get("kind") == "experiment"]
    if len(experiment_events) > 1:
        gaps.append("id_collision")
    return gaps


def event_summary(row: Dict[str, Any]) -> str:
    kind = text_of(row.get("kind"))
    data = dict_of(row.get("data"))
    if kind == "experiment":
        if phase_of(data) == "search":
            return "搜索记录 · " + (text_of(data.get("stop_reason")) or "停止原因未记录")
        return "实验记录 · " + (decision_of(data) or "未判定")
    if kind == "proposal":
        return "提案 " + (text_of(dict_of(data.get("proposal")).get("id"))
                         or text_of(data.get("id")))
    if kind == "decision":
        return "判定 " + (decision_of(data) or text_of(data.get("decision")) or "未记录")
    if kind == "rollout":
        return "执行记录 " + (decision_of(data) or text_of(data.get("decision")) or "未记录")
    if kind == "archive":
        delivery = dict_of(data.get("delivery"))
        if delivery:
            return "PR 关联 {}#{}".format(text_of(delivery.get("repo")),
                                          delivery.get("number") or "?")
        return "归档记录"
    return kind or "事件"


def event_row(row: Dict[str, Any]) -> Dict[str, Any]:
    data, truncated = clip_text(dict_of(row.get("data")))
    return {
        "eventId": str(row.get("event_id") or ""),
        "kind": str(row.get("kind") or ""),
        "at": str(row.get("at") or ""),
        "proposalId": row.get("proposal_id"),
        "experimentId": row.get("experiment_id"),
        "summary": event_summary(row),
        "data": data,
        "truncated": truncated,
    }


def search_row(row: Dict[str, Any], rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """搜索记录单独成列：dsh 面板只读 experiments 列表，不认识这一列也不会坏。"""
    data = dict_of(row.get("data"))
    experiment_id = str(row.get("experiment_id") or "")
    candidates = [item for item in (data.get("candidates") or []) if isinstance(item, dict)]
    candidate_rows = []
    for candidate in candidates:
        item = {key: candidate.get(key) for key in ("arm", "run_id", "candidate_id", "text_digest", "mean_score")}
        linked = {}
        for event in rows:
            if event.get("kind") != "proposal":
                continue
            proposal = dict_of(dict_of(event.get("data")).get("proposal"))
            origin = dict_of(proposal.get("source"))
            if (origin.get("experiment_id") == experiment_id and origin.get("run_id") == candidate.get("run_id")
                    and origin.get("candidate_id") == candidate.get("candidate_id")
                    and origin.get("text_digest") == candidate.get("text_digest")
                    and origin.get("search_event_id") == row.get("event_id")):
                linked[proposal["id"]] = {"id": proposal["id"], "summary": proposal.get("summary")}
        item["linkedProposals"] = list(linked.values())
        candidate_rows.append(item)
    return {
        "eventId": str(row.get("event_id") or ""),
        "at": str(row.get("at") or ""),
        "experimentId": experiment_id,
        "phase": "search",
        "runId": run_id_of(data),
        "title": (text_of(data.get("trace_name")) or text_of(data.get("purpose"))
                  or text_of(data.get("component")) or "(未命名搜索)"),
        "traceName": text_of(data.get("trace_name")),
        "target": text_of(data.get("target")),
        "component": text_of(data.get("component")),
        "primaryScore": primary_score_of(data),
        "stopReason": text_of(data.get("stop_reason")),
        "algorithm": dict_of(data.get("algorithm")),
        "candidates": len(candidates),
        "candidateRows": candidate_rows,
        "bestCandidateId": text_of(_primary_round(data).get("best_id")),
        "missing": missing_of(data),
        "source": source_of(data),
        "delivery": delivery_for(rows, str(row.get("proposal_id") or ""), experiment_id),
        "gaps": row_gaps(data),
    }


def build_list(rows: List[Dict[str, Any]], source: Dict[str, Any]) -> Dict[str, Any]:
    experiments: List[Dict[str, Any]] = []
    searches: List[Dict[str, Any]] = []
    proposals: Dict[str, Dict[str, Any]] = {}
    events = experiment_rows(rows)
    for row in events:
        data = dict_of(row.get("data"))
        if phase_of(data) == "search":
            searches.append(search_row(row, rows))
            continue
        proposal = dict_of(data.get("proposal"))
        experiment = dict_of(data.get("experiment"))
        experiment_id = str(row.get("experiment_id") or "")
        proposal_id = str(row.get("proposal_id") or proposal.get("id") or "")
        at = str(row.get("at") or "")
        context = experiment.get("sample_context")
        context = context if isinstance(context, list) else []
        problem = ""
        for item in context:
            if isinstance(item, dict) and text_of(item.get("title")):
                problem = text_of(item.get("title"))
                break
        experiments.append({
            "eventId": str(row.get("event_id") or ""),
            "at": at,
            "experimentId": experiment_id,
            "proposalId": proposal_id,
            "phase": phase_of(data),
            "exploratory": bool(experiment.get("exploratory") or data.get("exploratory")),
            "runId": run_id_of(data),
            "title": (text_of(proposal.get("summary")) or text_of(experiment.get("summary"))
                      or text_of(data.get("purpose"))
                      or text_of(data.get("component")) or "(未命名实验)"),
            "problem": problem,
            "sampleContext": context,
            "target": (text_of(proposal.get("target"))
                       or text_of(experiment.get("target_kind"))
                       or text_of(data.get("target"))),
            "component": (text_of(proposal.get("component"))
                          or text_of(experiment.get("target_component"))
                          or text_of(data.get("component"))),
            "decision": decision_of(data),
            "baselineScore": score_of(data, "baseline"),
            "candidateScore": score_of(data, "candidate"),
            "scoring": scoring_of(data),
            "missing": missing_of(data),
            "source": source_of(data),
            "delivery": delivery_for(rows, proposal_id, experiment_id),
            "paired": paired_of(data),
            "rolledBack": rolled_back_of(data),
            "gaps": row_gaps(data),
        })
        if not proposal_id:
            continue
        item = proposals.get(proposal_id)
        if item is None:
            item = {
                "proposalId": proposal_id,
                "title": text_of(proposal.get("summary")) or "(未命名提案)",
                "problem": problem,
                "target": text_of(proposal.get("target")),
                "component": text_of(proposal.get("component")),
                "eventId": str(row.get("event_id") or ""),
                "at": at,
                "status": text_of(proposal.get("status")),
                "decision": decision_of(data),
                "artifactKind": text_of(proposal.get("artifact_kind")),
                "files": list(dict_of(proposal.get("artifact")).get("files") or []),
                "expected": text_of(proposal.get("expected")),
                "risk": text_of(proposal.get("risk")),
                "rollback": text_of(proposal.get("rollback")),
                "rolledBack": rolled_back_of(data),
                "experimentIds": [],
            }
            proposals[proposal_id] = item
        if experiment_id and experiment_id not in item["experimentIds"]:
            item["experimentIds"].append(experiment_id)

    proposal_list = sorted(proposals.values(),
                           key=lambda item: (str(item.get("at") or ""),
                                             str(item.get("proposalId") or "")),
                           reverse=True)
    other_events = len(rows) - len(events)
    return {
        "schema": VIEW_SCHEMA,
        "generatedAt": now_iso(),
        "source": source,
        "counts": {"events": len(rows), "experiments": len(experiments),
                   "proposals": len(proposal_list), "searches": len(searches)},
        "experiments": experiments,
        "searches": searches,
        "proposals": proposal_list,
        "warnings": ([f"有 {other_events} 条非 experiment 事件不在列表里（history 里仍可查看）"]
                     if other_events else []),
    }


def find_target(rows: List[Dict[str, Any]], key: str) -> Dict[str, Any]:
    events = experiment_rows(rows)
    for row in events:
        if str(row.get("event_id") or "") == key:
            return row
    for row in events:
        if str(row.get("experiment_id") or "") == key:
            return row
    raise ObservatoryNotFound("store 里没有 experiment {!r}".format(key))


_SYMBOL_RE = re.compile(
    r"^\s*(#{1,6}\s+\S.*|(?:async\s+)?def\s+\w+|class\s+\w+|function\s+\w+)")
_HUNK_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@\s*(.*)$")


def _diff_hunks(diff: str) -> List[Dict[str, Any]]:
    """按 hunk 头里的行数切 unified diff；hunk 内像文件头的行也算正文。

    没有 hunk 头的补丁（只有 +/- 行）收进一个无位置的 hunk，行数照算。
    """
    hunks: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    old_left = new_left = 0
    file = ""
    lines = diff.splitlines()
    for index, line in enumerate(lines):
        if current is not None and (old_left > 0 or new_left > 0):
            mark = line[:1]
            if mark == "\\":
                continue
            if mark == "+":
                new_left -= 1
            elif mark == "-":
                old_left -= 1
            else:
                old_left -= 1
                new_left -= 1
            current["lines"].append((mark if mark in "+-" else " ", line[1:]))
            continue
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if line.startswith("+++ ") or (line.startswith("--- ") and following.startswith("+++ ")):
            if line.startswith("+++ "):
                file = line[4:].strip()
                file = file[2:] if file.startswith("b/") else file
            current = None
            continue
        if line.startswith(("diff --git ", "index ", "\\")):
            continue
        match = _HUNK_RE.match(line)
        if match:
            old_left = int(match.group(1) or 1)
            new_left = int(match.group(3) or 1)
            current = {"file": file, "line": int(match.group(2)),
                       "section": match.group(4).strip()[:80] or None, "lines": []}
            hunks.append(current)
            continue
        if line[:1] in ("+", "-"):
            if current is None or current["line"] is not None:
                current = {"file": file, "line": None, "section": None, "lines": []}
                hunks.append(current)
            current["lines"].append((line[0], line[1:]))
    return hunks


def _diff_locations(hunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """每个 hunk 一处改动：文件、起始行、上下文标题（取 diff 里真实出现的行）与新增符号。"""
    locations = []
    for hunk in hunks:
        section = hunk["section"]
        added = removed = 0
        symbols: List[str] = []
        for mark, body in hunk["lines"]:
            symbol = _SYMBOL_RE.match(body)
            if mark == " " and symbol and not (added or removed):
                section = symbol.group(1).strip()[:80]
            elif mark == "+":
                added += 1
                if symbol and len(symbols) < 3:
                    symbols.append(symbol.group(1).strip()[:80])
            elif mark == "-":
                removed += 1
        if added or removed:
            locations.append({"file": hunk["file"], "line": hunk["line"], "section": section,
                              "added": added, "removed": removed, "newSymbols": symbols})
    return locations


def _display_diff(proposal: Dict[str, Any]) -> Tuple[str, str]:
    """展示用补丁：记录里是 unified diff 就直接用；旧记录把全文当 diff 时由候选正文重算。"""
    artifact = dict_of(proposal.get("artifact"))
    diff = artifact.get("diff") if isinstance(artifact.get("diff"), str) else ""
    if diff.startswith("diff --git ") or (diff and "@@" in diff and ("--- " in diff or "+++ " in diff)):
        return diff, "recorded-diff"
    candidate = dict_of(proposal.get("candidate"))
    old = candidate.get("old_text")
    new = candidate.get("new_text")
    if new is None and candidate.get("action") == "add":
        new = candidate.get("content")
    if isinstance(old, str) and isinstance(new, str):
        file = text_of(candidate.get("file")) or "candidate"
        lines = difflib.unified_diff(
            old.splitlines(keepends=True), new.splitlines(keepends=True),
            fromfile="a/" + file, tofile="b/" + file)
        computed = "".join(line if line.endswith("\n")
                           else line + "\n\\ No newline at end of file\n"
                           for line in lines)
        if computed:
            return computed, "candidate-text"
    return diff, ("recorded-diff" if diff else "missing")


def proposal_change_summary(proposal: Dict[str, Any],
                            evaluation: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """一眼看懂的改动摘要：位置与行数取自 Diff，原因与预期取自提案，实际结果取自判定。

    预期收益是提案作者的说法，``evaluation`` 才是已记录的评估；两者分开返回。
    """
    artifact = dict_of(proposal.get("artifact"))
    diff, basis = _display_diff(proposal)
    hunks = _diff_hunks(diff)
    additions = [body for hunk in hunks for mark, body in hunk["lines"] if mark == "+"]
    deletions = [body for hunk in hunks for mark, body in hunk["lines"] if mark == "-"]
    locations = _diff_locations(hunks)
    import shlex
    git_files = []
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            try:
                git_files.extend(part[2:] for part in shlex.split(line)[2:4])
            except ValueError:
                pass
    files = [str(item) for item in (artifact.get("files") or [])] or \
        sorted((set(git_files) | {item["file"] for item in locations if item["file"]}) - {"/dev/null"})
    headline = ""
    if diff:
        where = "、".join(files[:2]) + (" 等 {} 个文件".format(len(files)) if len(files) > 2 else "")
        headline = "改动 {}，{} 处：新增 {} 行，删除 {} 行".format(
            where or "未记录文件名", len(locations), len(additions), len(deletions))
    evidence = proposal.get("evidence")
    return {
        "basis": basis,
        "headline": headline,
        "description": text_of(proposal.get("summary")),
        "why": [text_of(item)[:240] for item in (evidence if isinstance(evidence, list) else [])
                if text_of(item)][:3],
        "expected": text_of(proposal.get("expected")),
        "risk": text_of(proposal.get("risk")),
        "evaluation": evaluation,
        "files": files,
        "locations": locations[:8],
        "moreLocations": max(0, len(locations) - 8),
        "addedLines": len(additions), "removedLines": len(deletions),
        "addedPreview": [line[:240] for line in additions[:6]],
        "removedPreview": [line[:240] for line in deletions[:6]],
        "previewTruncated": len(additions) > 6 or len(deletions) > 6
        or any(len(line) > 240 for line in additions[:6] + deletions[:6]),
    }


DECISION_TEXT = {"accept": "通过", "reject": "拒绝", "insufficient": "证据不足"}


def evaluation_of(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """已记录的评估结论；没有判定时返回 None，不从预期收益推断。"""
    decision = decision_of(data)
    if phase_of(data) == "search" or decision in ("", "unknown"):
        return None
    conclusion = dict_of(data.get("conclusion"))
    return {"decision": decision, "paired": paired_of(data),
            "reason": text_of(conclusion.get("reason"))[:240],
            "baselineScore": score_of(data, "baseline"),
            "candidateScore": score_of(data, "candidate")}


def trust_summary(data: Dict[str, Any], proposal_override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """回答一次实验用了什么材料、基于什么版本、改了什么、结论是什么、能信几分。

    每项只报已记录的值；缺失标 missing，不补填。state 取 recorded / partial / missing / na。
    """
    phase = phase_of(data)
    experiment = dict_of(data.get("experiment"))
    dataset = dict_of(data.get("dataset"))
    samples = samples_of(data)
    digests = sample_digests_of(data)
    covered = [sample for sample in samples if digests.get(sample)]
    source = source_of(data)
    algorithm = algorithm_of(data)
    model = model_of(data)
    scoring = scoring_of(data)
    proposal = (dict_of(proposal_override) if proposal_override is not None
                else dict_of(data.get("proposal")))
    artifact = dict_of(proposal.get("artifact"))
    evaluation = evaluation_of(data)
    paired = dict_of(evaluation.get("paired")) if evaluation else {}
    raw_seed = data.get("random_seed")
    seed = str(raw_seed) if isinstance(raw_seed, int) and not isinstance(raw_seed, bool) else text_of(raw_seed)

    def item(key, label, value, state, note=""):
        return {"key": key, "label": label, "value": value, "state": state, "note": note}

    items = [
        item("samples", "实验材料",
             "{} 个样本，{} 个有内容摘要".format(len(samples), len(covered)) if samples else None,
             "recorded" if samples and len(covered) == len(samples)
             else "partial" if samples else "missing",
             "" if samples and len(covered) == len(samples)
             else "缺内容摘要的样本无法确认比较时内容一致"),
        item("knowledge", "知识库版本", source.get("source_revision") or None,
             "recorded" if source.get("source_revision") else "missing"),
        item("algorithm", "算法与版本",
             " ".join(part for part in (algorithm.get("id"), algorithm.get("version")) if part) or None,
             "recorded" if algorithm.get("id") and algorithm.get("version")
             else "partial" if algorithm.get("id") else "missing"),
        item("model", "模型",
             " ".join(part for part in (model.get("id"), model.get("revision")) if part) or None,
             "recorded" if model.get("id") else "missing"),
        item("scoring", "评分定义",
             " ".join(part for part in (scoring.get("id"), scoring.get("version")) if part)
             if scoring else None,
             "recorded" if scoring else "missing"),
        item("seed", "随机种子", seed or None,
             "recorded" if seed else ("missing" if phase == "search" else "na")),
        item("change", "改动",
             "{} · {} 个文件".format(text_of(proposal.get("id")) or "未编号",
                                    len(artifact.get("files") or [])) if proposal else None,
             "recorded" if text_of(artifact.get("diff")) else
             ("partial" if proposal else ("na" if phase == "search" else "missing"))),
        item("conclusion", "结论",
             DECISION_TEXT.get(evaluation["decision"], evaluation["decision"]) if evaluation else None,
             "recorded" if evaluation else ("na" if phase == "search" else "missing"),
             "搜索记录只有搜索内评分，没有独立判定" if phase == "search" else ""),
    ]
    warnings = []
    if phase == "search":
        warnings.append("这是搜索记录：分数来自参与搜索的样本或额外评估，不能当作已验证收益。")
    n = number_of(paired.get("n"))
    if evaluation and n is not None and n < 10:
        warnings.append("配对样本少于 10 个，判定只能作为方向性参考。")
    missing = missing_of(data)
    if missing:
        warnings.append("记录自报未记录项：" + "、".join(missing))
    states = [entry["state"] for entry in items]
    level = "low" if "missing" in states else ("medium" if "partial" in states or warnings else "high")
    return {"level": level, "items": items, "warnings": warnings}


def proposal_versions(rows: List[Dict[str, Any]], proposal_id: str) -> List[Dict[str, Any]]:
    """Project recorded proposal snapshots without inventing parent relationships."""
    if not proposal_id:
        return []
    versions = []
    for row in rows:
        data = dict_of(row.get("data"))
        proposal = dict_of(data.get("proposal"))
        if not proposal or str(row.get("proposal_id") or proposal.get("id") or "") != proposal_id:
            continue
        artifact = dict_of(proposal.get("artifact"))
        content = json.dumps(artifact, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        versions.append({
            "eventId": str(row.get("event_id") or ""),
            "at": str(row.get("at") or ""),
            "artifactSha256": sha256_text(content),
            "experimentId": str(row.get("experiment_id") or ""),
            "candidate": dict_of(proposal.get("candidate")),
            "summary": proposal_change_summary(proposal, evaluation_of(data)),
            "diff": text_of(artifact.get("diff")),
            "decision": decision_of(data),
        })
    return versions


# ---- 提案管理：按记录的提案快照聚合，不按时间推断父子关系 ---------------------

def proposal_name(proposal: Dict[str, Any], limit: int = 60) -> str:
    """列表用的短名：取 Summary 第一行，不另起命名体系。"""
    summary = text_of(proposal.get("summary")) or text_of(proposal.get("expected"))
    first = summary.splitlines()[0].strip() if summary else ""
    return first[:limit] + ("…" if len(first) > limit else "")


def _artifact_digest(proposal: Dict[str, Any]) -> str:
    artifact = dict_of(proposal.get("artifact"))
    content = json.dumps(artifact, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(content)


def proposal_version(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """一条事件里的提案快照。只有记录里出现过的字段，不做补写。"""
    data = dict_of(row.get("data"))
    proposal = dict_of(data.get("proposal"))
    if not proposal:
        return None
    artifact = dict_of(proposal.get("artifact"))
    change = proposal_change_summary(proposal, evaluation_of(data))
    candidate = dict_of(proposal.get("candidate"))
    return {
        "eventId": str(row.get("event_id") or ""),
        "at": str(row.get("at") or ""),
        "kind": str(row.get("kind") or ""),
        "experimentId": str(row.get("experiment_id") or ""),
        "proposalId": str(row.get("proposal_id") or proposal.get("id") or ""),
        "artifactSha256": _artifact_digest(proposal),
        "summary": text_of(proposal.get("summary")),
        "name": proposal_name(proposal),
        "target": text_of(proposal.get("target")),
        "component": text_of(proposal.get("component")),
        "artifactKind": text_of(proposal.get("artifact_kind")),
        "status": text_of(proposal.get("status")),
        "parent": text_of(proposal.get("parent")) or None,
        "expected": text_of(proposal.get("expected")),
        "risk": text_of(proposal.get("risk")),
        "rollback": text_of(proposal.get("rollback")),
        "hypothesis": text_of(proposal.get("hypothesis")) or None,
        "candidateId": text_of(candidate.get("candidate_id")) or None,
        "hasCandidate": bool(artifact.get("sha256")),
        "patchSha256": artifact.get("sha256"),
        "baseRev": artifact.get("base_rev"),
        "checks": artifact.get("checks", []),
        "legacy": not bool(artifact.get("sha256")),
        "files": list(change.get("files") or []),
        "headline": text_of(change.get("headline")),
        "addedLines": change.get("addedLines") or 0,
        "removedLines": change.get("removedLines") or 0,
        "hasDiff": bool(text_of(artifact.get("diff"))),
        "decision": decision_of(data),
        "evaluation": evaluation_of(data),
        "source": dict_of(proposal.get("source")) or source_of(data),
        "evidence": [str(item) for item in (proposal.get("evidence") or [])
                     if str(item).strip()],
        "workbench": dict_of(data.get("workbench")),
    }


def _proposal_problem(rows: List[Dict[str, Any]], proposal_id: str) -> str:
    for row in experiment_rows(rows):
        data = dict_of(row.get("data"))
        if str(row.get("proposal_id") or "") != proposal_id:
            continue
        for item in dict_of(data.get("experiment")).get("sample_context") or []:
            if isinstance(item, dict) and text_of(item.get("title")):
                return text_of(item.get("title"))
    return ""


def build_proposals(rows: List[Dict[str, Any]], source: Dict[str, Any]) -> Dict[str, Any]:
    """全部提案与记录的版本快照。版本按记录时间排列，父子关系只在记录里出现。"""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for index, row in enumerate(rows):
        version = proposal_version(row)
        if version is None or not version["proposalId"]:
            continue
        version["order"] = index
        groups.setdefault(version["proposalId"], []).append(version)
    items = []
    for proposal_id, versions in groups.items():
        all_versions = list(versions)
        # 同一实验的 proposal 事件与 experiment 事件是同一份快照：保留带判定的事件。
        unique: Dict[str, Dict[str, Any]] = {}
        for version in versions:
            key = (version["proposalId"] if version.get("patchSha256") else
                   (version["experimentId"] or version["eventId"])) + "\u0000" + version["artifactSha256"]
            kept = unique.get(key)
            if kept is None or version["kind"] == "experiment":
                unique[key] = version
        versions = sorted(unique.values(), key=lambda item: item.get("order", 0))
        latest = versions[-1]
        experiment_ids = sorted({item["experimentId"] for item in all_versions
                                 if item["experimentId"]})
        validations = [item for item in all_versions if item["kind"] == "experiment" and item["evaluation"]]
        decisions = [item["decision"] for item in all_versions if item["decision"]]
        items.append({
            "proposalId": proposal_id,
            "name": latest["name"],
            "summary": latest["summary"],
            "problem": _proposal_problem(rows, proposal_id),
            "target": latest["target"],
            "component": latest["component"],
            "artifactKind": latest["artifactKind"],
            "status": latest["status"],
            "at": latest["at"],
            "latestEventId": latest["eventId"],
            "baselineEventId": versions[0]["eventId"],
            "experimentIds": experiment_ids,
            "versionCount": len(versions),
            "decision": latest["decision"] or (decisions[-1] if decisions else ""),
            "expected": latest.get("expected", ""),
            "risk": latest.get("risk", ""),
            "rollback": latest.get("rollback", ""),
            "hypothesis": latest.get("hypothesis"),
            "headline": latest["headline"],
            "files": latest["files"],
            "hasCandidate": latest["hasCandidate"],
            "validations": validations,
            "source": latest["source"],
            "evidence": latest["evidence"],
            "workbench": latest["workbench"],
            "versions": versions,
        })
    items.sort(key=lambda item: (str(item.get("at") or ""),
                                 str(item.get("proposalId") or "")), reverse=True)
    return {
        "schema": VIEW_SCHEMA,
        "generatedAt": now_iso(),
        "source": source,
        "counts": {"proposals": len(items),
                   "versions": sum(item["versionCount"] for item in items)},
        "proposals": items,
        "warnings": ([] if items else ["实验记录库里还没有提案快照。"]),
    }


def find_proposal(rows: List[Dict[str, Any]], key: str) -> Dict[str, Any]:
    payload = build_proposals(rows, {})
    for item in payload["proposals"]:
        if item["proposalId"] == key:
            return item
    raise ObservatoryNotFound("store 里没有提案 {!r}".format(key))


def build_proposal_detail(rows: List[Dict[str, Any]], store: Any, key: str,
                          source: Dict[str, Any]) -> Dict[str, Any]:
    """提案详情：Summary、Decision、来源与验证结果；缺失字段留给界面标未记录。"""
    item = find_proposal(rows, key)
    by_event = {str(row.get("event_id") or ""): row for row in rows}
    versions = []
    for version in item["versions"]:
        row = by_event.get(version["eventId"]) or {}
        data = dict_of(row.get("data"))
        proposal = dict_of(data.get("proposal"))
        versions.append(dict(version, diff=_display_diff(proposal)[0],
                             change=proposal_change_summary(
                                 proposal, evaluation_of(data))))
    result = dict(item, schema=VIEW_SCHEMA, generatedAt=now_iso(), bridgeSource=source,
                  versions=versions)
    result["checks"] = versions[-1].get("checks", []) if versions else []
    result["delivery"] = delivery_for(rows, key, "")
    result["children"] = sorted({str(r.get("proposal_id")) for r in rows
        if dict_of(dict_of(r.get("data")).get("proposal")).get("parent") == key})
    result["records"] = []
    for experiment_row in experiment_rows(rows):
        if str(experiment_row.get("proposal_id") or "") != key:
            continue
        experiment_id = str(experiment_row.get("experiment_id") or "")
        try:
            row = experiment_row
        except Exception:
            row = None
        if isinstance(row, dict):
            data = dict_of(row.get("data"))
            result["records"].append({
                "eventId": str(row.get("event_id") or ""),
                "experimentId": experiment_id,
                "decision": decision_of(data),
                "evaluation": evaluation_of(data),
                "source": source_of(data),
                "at": str(row.get("at") or ""),
            })
    return result


def build_detail(rows: List[Dict[str, Any]], store: Any, key: str,
                 source: Dict[str, Any]) -> Dict[str, Any]:
    target = find_target(rows, key)
    data = dict_of(target.get("data"))
    experiment_id = str(target.get("experiment_id") or "")
    if experiment_id:
        history = store.history(experiment_id=experiment_id)
    else:
        history = [target]

    event_proposal = dict_of(data.get("proposal"))
    if not event_proposal:
        reference = dict_of(dict_of(data.get("experiment")).get("proposal_ref"))
        proposal_id = text_of(reference.get("id")) or str(target.get("proposal_id") or "")
        patch_sha = text_of(reference.get("patch_sha256"))
        for row in (rows if proposal_id and patch_sha else []):
            if row.get("kind") != "proposal":
                continue
            candidate = dict_of(dict_of(row.get("data")).get("proposal"))
            if not candidate:
                continue
            same_id = str(row.get("proposal_id") or candidate.get("id") or "") == proposal_id
            same_patch = text_of(dict_of(candidate.get("artifact")).get("sha256")) == patch_sha
            if same_id and same_patch:
                event_proposal = candidate
                break
    proposal, proposal_truncated = clip_text(event_proposal)
    if proposal:
        proposal["changeSummary"] = proposal_change_summary(event_proposal,
                                                            evaluation_of(data))
        versions = proposal_versions(rows, str(target.get("proposal_id") or proposal.get("id") or ""))
        proposal["versions"], versions_truncated = clip_text(versions)
        proposal_truncated = proposal_truncated or versions_truncated
    record, record_truncated = clip_text(dict_of(data.get("experiment")))
    conclusion, conclusion_truncated = clip_text(dict_of(data.get("conclusion")))
    rollout, rollout_truncated = clip_text(dict_of(data.get("rollout")))

    phase = phase_of(data)
    search, search_truncated = clip_text(data) if phase == "search" else (None, False)
    return {
        "schema": VIEW_SCHEMA,
        "generatedAt": now_iso(),
        "source": source,
        "experiment": {
            "eventId": str(target.get("event_id") or ""),
            "at": str(target.get("at") or ""),
            "experimentId": experiment_id,
            "proposalId": str(target.get("proposal_id") or ""),
            "phase": phase,
            "runId": run_id_of(data),
            "exploratory": bool(dict_of(data.get("experiment")).get("exploratory")
                                or data.get("exploratory")),
        },
        "proposal": proposal,
        "record": record,
        "conclusion": conclusion,
        "rollout": rollout,
        "search": search,
        "workbench": dict_of(data.get("workbench")),
        "sourceRefs": source_of(data),
        "scoring": scoring_of(data),
        "judge": judge_info_of(data),
        "samples": samples_of(data),
        "sampleDigests": sample_digests_of(data),
        "baseRev": base_rev_of(data),
        "missing": missing_of(data),
        "trust": trust_summary(data, event_proposal),
        "metricGuide": METRIC_GUIDE,
        "delivery": delivery_for(rows, str(target.get("proposal_id") or ""),
                                 experiment_id),
        "stages": (build_search_stages(data) if phase == "search"
                   else build_stages(data)),
        "history": [event_row(row) for row in history],
        "gaps": build_gaps(data, history),
        "truncated": any((proposal_truncated, record_truncated,
                          conclusion_truncated, rollout_truncated, search_truncated)),
        "notes": ["验证记录按记录里的阶段顺序排列；旧记录回退到字段派生。",
                  "搜索记录按数据集、消耗、candidates 与停止排列。",
                  "数据只来自实验记录库（RSIStore），不读派生文件。"],
    }


def samples_of(data: Dict[str, Any]) -> List[str]:
    """验证记录用自己的 samples；搜索记录用 dataset.roles 里的样本 id。"""
    experiment = dict_of(data.get("experiment"))
    samples = experiment.get("samples")
    if isinstance(samples, list) and samples:
        return [str(item) for item in samples if str(item).strip()]
    validation_input = dict_of(dict_of(experiment.get("validation")).get("input"))
    for key in ("sampleIds", "samples"):
        fallback = validation_input.get(key)
        if isinstance(fallback, list) and fallback:
            return [str(item) for item in fallback if str(item).strip()]
    out: List[str] = []
    for ids in dict_of(dict_of(data.get("dataset")).get("roles")).values():
        for sample_id in ids or []:
            text = str(sample_id)
            if text and text not in out:
                out.append(text)
    return out


def sample_digests_of(data: Dict[str, Any]) -> Dict[str, Any]:
    """实验时样本内容摘要：验证记录在 experiment.validation，搜索记录在 dataset。"""
    experiment = dict_of(data.get("experiment"))
    validation = dict_of(experiment.get("validation"))
    return (dict_of(dict_of(data.get("dataset")).get("sample_digests"))
            or dict_of(experiment.get("sample_digests"))
            or dict_of(validation.get("sample_digests")))


def algorithm_of(data: Dict[str, Any]) -> Dict[str, str]:
    experiment = dict_of(data.get("experiment"))
    algorithm = dict_of(data.get("algorithm"))
    return {
        "id": (text_of(experiment.get("algorithm")) or text_of(algorithm.get("id"))),
        "version": (text_of(experiment.get("algorithm_version"))
                    or text_of(algorithm.get("version"))),
    }


def model_of(data: Dict[str, Any]) -> Dict[str, str]:
    model = dict_of(data.get("model"))
    experiment = dict_of(data.get("experiment"))
    validation_input = dict_of(dict_of(experiment.get("validation")).get("input"))
    return {
        "id": (text_of(model.get("id")) or text_of(experiment.get("model"))
               or text_of(validation_input.get("model"))),
        "revision": text_of(model.get("revision")),
    }


def base_rev_of(data: Dict[str, Any]) -> str:
    """验证对象固定的原基线提交；只读事件里已有的引用，不回查当前工作区。"""
    proposal = dict_of(data.get("proposal"))
    artifact = dict_of(proposal.get("artifact"))
    experiment = dict_of(data.get("experiment"))
    validation_input = dict_of(dict_of(experiment.get("validation")).get("input"))
    return (text_of(artifact.get("base_rev"))
            or text_of(dict_of(experiment.get("proposal_ref")).get("base_rev"))
            or text_of(dict_of(validation_input.get("proposal_ref")).get("base_rev")))


def budget_of(data: Dict[str, Any]) -> Dict[str, Any]:
    experiment = dict_of(data.get("experiment"))
    budget = experiment.get("budget")
    if isinstance(budget, dict):
        return budget
    raw = data.get("budget")
    return raw if isinstance(raw, dict) else {}


def usage_of(data: Dict[str, Any]) -> Dict[str, Any]:
    raw = dict_of(data.get("usage"))
    return {
        "values": dict_of(raw.get("values")),
        "missing": [str(item) for item in (raw.get("missing") or [])],
    }


def per_sample_of(data: Dict[str, Any], side: str) -> Dict[str, float]:
    """逐样本分数按数值读，不缩成 0/1：连续 fitness 也要能并列展示。"""
    item = dict_of(dict_of(data.get("experiment")).get(side))
    raw = item.get("per_sample")
    out: Dict[str, float] = {}
    if not isinstance(raw, dict):
        return out
    for sample_id, value in raw.items():
        number = number_of(value)
        if number is not None:
            out[str(sample_id)] = number
    return out


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _read_yaml(path: Path) -> Tuple[Optional[Dict[str, Any]], str]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return None, str(exc)
    if not isinstance(data, dict):
        return None, "根节点不是对象"
    return data, ""


def _fingerprint(text: str) -> Dict[str, Any]:
    """材料只留指纹与预览，不把完整候选文本塞进对比结果。"""
    lines = text.splitlines()
    preview = next((line.strip() for line in lines
                    if line.strip() and line.strip() not in ("---", "...")), "")
    return {
        "digest": sha256_text(text) if text else None,
        "chars": len(text),
        "lines": len(lines) if text else 0,
        "preview": preview[:120],
    }


def _prep_root(base: Path) -> Path:
    return Path(base) / "workspace" / "prep"


def load_prep_bundle(base: Path, prep_id: str) -> Optional[Dict[str, Any]]:
    """读一份实验配置包快照：manifest + experiment/policy/effective + seed/scenario。

    只读包内文件，不读当前 sleuth.config.yaml，也不按当前注册表重算参数。
    """
    prep_id = str(prep_id or "")
    if not prep_id or not PREP_ID_RE.match(prep_id):
        return None
    bundle = _prep_root(base) / prep_id
    if not bundle.is_dir():
        return None
    manifest = _read_json(bundle / "manifest.json") or {}
    kind = text_of(manifest.get("kind"))
    if not kind:
        kind = "policy" if (bundle / "scenario.json").is_file() else "experiment"
    spec, spec_error = (None, "")
    if (bundle / "experiment.yaml").is_file():
        spec, spec_error = _read_yaml(bundle / "experiment.yaml")
    policy, policy_error = (None, "")
    if (bundle / "policy.yaml").is_file():
        policy, policy_error = _read_yaml(bundle / "policy.yaml")
    effective = _read_json(bundle / "effective-config.json")
    seed_text = _read_text(bundle / "seed.txt")
    scenario_text = _read_text(bundle / "scenario.json")
    integrity: List[Dict[str, Any]] = []
    for name, field, rel in (
        ("spec", "specSha256", "experiment.yaml"),
        ("seed", "seedSha256", "seed.txt"),
        ("policy", "policySha256", "policy.yaml"),
    ):
        expected = text_of(manifest.get(field))
        path = bundle / rel
        if not expected:
            if path.is_file():
                integrity.append({"name": name, "file": rel, "status": "not_hashed"})
            continue
        actual = sha256_text(_read_text(path)) if path.is_file() else ""
        integrity.append({
            "name": name, "file": rel, "expected": expected, "actual": actual,
            "status": "ok" if actual and actual == expected else "mismatch",
        })
    errors = []
    if spec_error:
        errors.append("experiment.yaml 读不出：" + spec_error)
    if policy_error:
        errors.append("policy.yaml 读不出：" + policy_error)
    return {
        "id": prep_id,
        "found": True,
        "kind": kind,
        "createdAt": text_of(manifest.get("createdAt")),
        "head": text_of(manifest.get("head")),
        "goal": text_of(manifest.get("goal")),
        "userRules": [str(item) for item in (manifest.get("userRules") or [])],
        "manifest": manifest,
        "spec": spec,
        "policy": policy,
        "effective": effective,
        "seedText": seed_text,
        "scenarioText": scenario_text,
        "integrity": integrity,
        "errors": errors,
        "files": sorted(dict_of(manifest.get("files")).keys()),
    }


def _prep_id_for(summary: Dict[str, Any], data: Dict[str, Any]) -> str:
    """实验配置包 id 与搜索记录同名：spec_snapshot.id（旧记录回退实验 id）。"""
    if summary.get("phase") != "search":
        return ""
    spec = dict_of(data.get("spec_snapshot"))
    return text_of(spec.get("id")) or text_of(summary.get("experimentId"))


def _normalize_arm(arm: Any) -> Dict[str, Any]:
    item = dict_of(arm)
    return {
        "name": text_of(item.get("name")),
        "loop": text_of(item.get("loop")),
        "recipe": text_of(item.get("recipe")),
        "roles": dict_of(item.get("roles")),
        "params": dict_of(item.get("params")),
        "budget": dict_of(item.get("budget")),
    }


def _normalize_spec(spec: Any) -> Optional[Dict[str, Any]]:
    """比较实验配置包 spec 与事件快照时只看条件字段，忽略序列化时补的默认空值。"""
    if not isinstance(spec, dict):
        return None
    arms = []
    eval_role = text_of(spec.get("eval_role"))
    for item in spec.get("arms") or []:
        if not isinstance(item, dict):
            continue
        roles = dict_of(item.get("roles"))
        # ExperimentSpec 序列化时会把缺省的 eval 角色补进 arm；实验配置包原文没有这一项。
        if not roles and eval_role:
            roles = {"eval": eval_role}
        arms.append({
            "name": text_of(item.get("name")),
            "loop": text_of(item.get("loop")),
            "recipe": text_of(item.get("recipe")),
            "params": dict_of(item.get("params")),
            "budget": dict_of(item.get("budget")),
            "roles": roles,
        })
    arms.sort(key=lambda item: item["name"])
    roles = {}
    for role, ids in dict_of(spec.get("samples")).items():
        if isinstance(ids, list):
            roles[str(role)] = sorted(str(item) for item in ids)
    return {
        "id": text_of(spec.get("id")),
        "target": text_of(spec.get("target")),
        "component": text_of(spec.get("component")),
        "composition": text_of(spec.get("composition")),
        "primary_arm": text_of(spec.get("primary_arm")),
        "eval_role": text_of(spec.get("eval_role")),
        "seed": spec.get("seed"),
        "samples": roles,
        "arms": arms,
    }


def _path(value: Any, *keys: str) -> Any:
    current = value
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return _MISSING
        current = current[key]
    if current is None or current == "":
        return _MISSING
    return current


def _json_safe(value: Any) -> Any:
    """把内部缺失哨兵换成 null，快照本身要是可 JSON 序列化的。"""
    if value is _MISSING:
        return None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def _union_roles(roles: Any) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    raw = dict_of(roles)
    for role, ids in raw.items():
        if isinstance(ids, list):
            values = [str(item) for item in ids if str(item).strip()]
            if values:
                out[str(role)] = values
    return out


def _all_samples(roles: Dict[str, List[str]], fallback: Any = None) -> List[str]:
    seen: List[str] = []
    for values in roles.values():
        for item in values:
            if item not in seen:
                seen.append(item)
    if not seen and isinstance(fallback, list):
        for item in fallback:
            text = str(item)
            if text and text not in seen:
                seen.append(text)
    return seen


def _snapshot_for(base: Path, summary: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
    """把一条实验的条件归一化成快照；来源优先级：实验配置包 > 事件里的 spec/config。"""
    prep_id = _prep_id_for(summary, data)
    prep = load_prep_bundle(base, prep_id) if prep_id else None
    experiment = dict_of(data.get("experiment"))
    validation_input = dict_of(dict_of(experiment.get("validation")).get("input"))
    spec_snapshot = dict_of(data.get("spec_snapshot"))
    config_snapshot = dict_of(data.get("config_snapshot"))
    event_spec = spec_snapshot if spec_snapshot else {}
    policy = {}
    policy_hash = ""
    algorithm: Dict[str, Any] = {}
    params: Dict[str, Any] = {}
    budget: Dict[str, Any] = {}
    seed: Dict[str, Any] = {}
    dataset: Dict[str, Any] = {}
    materials: Dict[str, Any] = {}
    evaluation: Dict[str, Any] = {}
    source = "none"
    spec_match: Optional[bool] = None
    group_sources = {group: "none" for group in CONDITION_GROUP_LABEL}
    missing: List[str] = []

    if prep and prep.get("spec"):
        spec = dict_of(prep.get("spec"))
        effective = dict_of(prep.get("effective"))
        policy = dict_of(prep.get("policy"))
        arms = [_normalize_arm(item) for item in (spec.get("arms") or [])
                if isinstance(item, dict)]
        primary_arm = text_of(spec.get("primary_arm"))
        primary = next((item for item in arms if item["name"] == primary_arm),
                       arms[0] if arms else {})
        algorithm = {
            "primary": primary.get("loop", ""),
            "version": "",
            "recipe": primary.get("recipe", ""),
            "primary_arm": primary_arm,
            "arms": arms,
            "target": text_of(spec.get("target")),
            "component": text_of(spec.get("component")),
            "composition": text_of(spec.get("composition")),
        }
        params = dict_of(effective.get("params")) or dict_of(primary.get("params"))
        budget = {item["name"]: dict_of(item.get("budget")) for item in arms if item["name"]}
        seed = {
            "spec": spec.get("seed") if "seed" in spec else _MISSING,
            "random": _MISSING,
            "arms": {item["name"]: (item["params"].get("seed")
                                    if "seed" in item["params"] else _MISSING)
                     for item in arms if item["name"]},
        }
        roles = _union_roles(spec.get("samples"))
        dataset = {
            "roles": roles,
            "samples": _all_samples(roles),
            "digests": dict_of(dict_of(prep.get("manifest")).get("samples")),
            "missing": [],
        }
        prep_seed_text = text_of(prep.get("seedText")) or text_of(spec.get("seed_text"))
        materials = {
            "kind": prep.get("kind", ""),
            "seed": _fingerprint(prep_seed_text),
            "scenario": _fingerprint(text_of(prep.get("scenarioText")))
            if prep.get("kind") == "policy" else {"digest": None, "chars": 0,
                                                  "lines": 0, "preview": ""},
            "goal": prep.get("goal", ""),
            "rules": prep.get("userRules") or [],
            "files": prep.get("files") or [],
        }
        policy_hash = text_of(dict_of(prep.get("manifest")).get("policySha256"))
        source = "prep"
        if event_spec:
            spec_match = _normalize_spec(spec) == _normalize_spec(event_spec)
        group_sources = {group: "prep" for group in CONDITION_GROUP_LABEL}
        if not effective:
            missing.append("effective")
        if not policy:
            event_policy = dict_of(config_snapshot.get("policy"))
            if event_policy:
                # 老实验配置包可能没有 policy.yaml；事件里的 config_snapshot 也是历史快照，
                # 只补这一段并标出来源，不读当前 sleuth.config.yaml。
                policy = event_policy
                policy_hash = text_of(config_snapshot.get("policy_hash"))
                group_sources["constraints"] = "event"
                missing.append("policy_from_event")
            else:
                missing.append("policy")
        if not text_of(prep.get("seedText")) and not text_of(spec.get("seed_text")):
            missing.append("seed")
        if not roles:
            missing.append("dataset")
    elif event_spec:
        spec = event_spec
        arms = [_normalize_arm(item) for item in (spec.get("arms") or [])
                if isinstance(item, dict)]
        primary_arm = text_of(spec.get("primary_arm"))
        primary = next((item for item in arms if item["name"] == primary_arm),
                       arms[0] if arms else {})
        rounds = [item for item in (data.get("rounds") or []) if isinstance(item, dict)]
        primary_round = next((item for item in rounds
                              if text_of(item.get("arm")) == primary_arm), {})
        policy = (dict_of(config_snapshot.get("policy"))
                  or dict_of(validation_input.get("policy"))
                  or dict_of(experiment.get("policy")))
        algorithm = {
            "primary": primary.get("loop", ""),
            "version": (text_of(dict_of(data.get("algorithm")).get("version"))
                        or text_of(primary_round.get("algorithm_version"))),
            "recipe": primary.get("recipe", ""),
            "primary_arm": primary_arm,
            "arms": arms,
            "target": text_of(spec.get("target")) or text_of(data.get("target")),
            "component": text_of(spec.get("component")) or text_of(data.get("component")),
            "composition": text_of(spec.get("composition")) or text_of(data.get("composition")),
        }
        params = dict_of(primary.get("params"))
        budget = {item["name"]: dict_of(item.get("budget")) for item in arms if item["name"]}
        seed = {
            "spec": spec.get("seed") if "seed" in spec else _MISSING,
            "random": data.get("random_seed") if "random_seed" in data else _MISSING,
            "arms": {item["name"]: (item["params"].get("seed")
                                    if "seed" in item["params"] else _MISSING)
                     for item in arms if item["name"]},
        }
        roles = _union_roles(dict_of(data.get("dataset")).get("roles"))
        dataset = {
            "roles": roles,
            "samples": _all_samples(roles, dict_of(data.get("dataset")).get("samples")),
            "digests": dict_of(dict_of(data.get("dataset")).get("sample_digests")),
            "missing": [str(item) for item in (dict_of(data.get("dataset")).get("missing") or [])],
        }
        seed_text = text_of(spec.get("seed_text"))
        materials = {
            "kind": "experiment",
            "seed": _fingerprint(seed_text),
            "scenario": {"digest": None, "chars": 0, "lines": 0, "preview": ""},
            "goal": "",
            "rules": [],
            "files": [],
        }
        policy_hash = text_of(config_snapshot.get("policy_hash"))
        source = "event"
        group_sources = {group: "event" for group in CONDITION_GROUP_LABEL}
        missing.append("prep")
        if not policy:
            missing.append("policy")
    else:
        validation = dict_of(experiment.get("validation"))
        validation_input = dict_of(validation.get("input"))
        policy = (dict_of(config_snapshot.get("policy"))
                  or dict_of(validation_input.get("policy"))
                  or dict_of(experiment.get("policy")))
        policy_hash = (text_of(config_snapshot.get("policy_hash"))
                       or text_of(validation_input.get("policy_sha256")))
        algorithm = {
            "primary": text_of(experiment.get("algorithm")),
            "version": text_of(experiment.get("algorithm_version")),
            "recipe": "",
            "primary_arm": "",
            "arms": [],
            "target": (text_of(experiment.get("target_kind"))
                       or text_of(data.get("target"))),
            "component": (text_of(experiment.get("target_component"))
                          or text_of(data.get("component"))),
            "composition": "",
        }
        params = {}
        budget = (dict_of(experiment.get("budget"))
                  or dict_of(data.get("budget")))
        seed = {
            "spec": experiment.get("seed") if "seed" in experiment else _MISSING,
            "random": data.get("random_seed") if "random_seed" in data else _MISSING,
            "arms": {},
        }
        validation_roles: Dict[str, List[str]] = {}
        samples = samples_of(data)
        if isinstance(samples, list) and samples:
            validation_roles["samples"] = [str(item) for item in samples]
        digests = sample_digests_of(data)
        dataset = {
            "roles": validation_roles,
            "samples": _all_samples(validation_roles, samples),
            "digests": digests,
            "missing": [sample for sample in samples if not digests.get(sample)],
        }
        materials = {}
        evaluation = {
            "profile": text_of(experiment.get("eval_profile_id")),
            "scoring": scoring_of(data),
            "judge_sha256": text_of(experiment.get("judge_sha256")),
            "judge_meta": dict_of(experiment.get("judge_meta")),
            "execution": text_of(experiment.get("execution")),
            "metrics": validation_input.get("metrics"),
            "decision": decision_of(data),
            "stop_reason": text_of(data.get("stop_reason")),
            "paired": paired_of(data),
        }
        source = "event" if experiment or data else "none"
        group_sources = {group: source for group in CONDITION_GROUP_LABEL}
        missing.extend(["prep", "spec", "params"])
        if not budget:
            missing.append("budget")
        if not dataset["samples"]:
            missing.append("dataset")
        if not policy:
            missing.append("policy")

    if prep and not prep.get("spec"):
        missing.append("spec")
    if not policy:
        missing.append("policy")
    if not params:
        missing.append("params")
    missing = list(dict.fromkeys(missing))
    if prep and any(item.get("status") == "mismatch" for item in prep.get("integrity") or []):
        missing.append("prep_integrity")
    return _json_safe({
        "eventId": summary.get("eventId", ""),
        "experimentId": summary.get("experimentId", ""),
        "at": summary.get("at", ""),
        "phase": summary.get("phase", ""),
        "title": summary.get("title", ""),
        "source": source,
        "sourceByGroup": group_sources,
        "specMatch": spec_match,
        "prep": {
            "id": prep_id,
            "found": bool(prep),
            "kind": (prep or {}).get("kind", ""),
            "createdAt": (prep or {}).get("createdAt", ""),
            "head": (prep or {}).get("head", ""),
            "integrity": (prep or {}).get("integrity", []),
            "errors": (prep or {}).get("errors", []),
        },
        "algorithm": algorithm,
        "params": params,
        "budget": budget,
        "seed": {key: value for key, value in seed.items()},
        "dataset": dataset,
        "materials": materials,
        "policy": policy,
        "policy_hash": policy_hash,
        "evaluation": evaluation,
        "missing": missing,
    })


def _condition(key: str, group: str, label: str, values: List[Any],
               sources: List[str]) -> Dict[str, Any]:
    present = [value is not _MISSING for value in values]
    if key == "dataset.digests":
        # 两份空摘要不是同一数据版本的证据，缺失也不能呈现为已记录且相同。
        present = [value is not _MISSING and bool(value) for value in values]
        values = [value if present[index] else _MISSING for index, value in enumerate(values)]
        sources = [source if present[index] else "missing" for index, source in enumerate(sources)]
    clean = [None if value is _MISSING else value for value in values]
    differs = len({_stable((present[index], clean[index]))
                   for index in range(len(clean))}) > 1
    return {
        "key": key,
        "group": group,
        "groupLabel": CONDITION_GROUP_LABEL.get(group, group),
        "label": label,
        "values": clean,
        "present": present,
        "sources": sources,
        "missing": [index for index, flag in enumerate(present) if not flag],
        "differs": differs,
    }


def _snap_source(snap: Dict[str, Any], group: str) -> str:
    return text_of(dict_of(snap.get("sourceByGroup")).get(group)) \
        or text_of(snap.get("source")) or "none"


def _build_conditions(snapshots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    def add_static(key: str, group: str, label: str, getter) -> None:
        values = [getter(snap) for snap in snapshots]
        if all(value is _MISSING for value in values):
            return
        rows.append(_condition(key, group, label, values,
                               ["missing" if value is _MISSING
                                else _snap_source(snapshots[index], group)
                                for index, value in enumerate(values)]))

    for key, label, getter in (
        ("algorithm.target", "目标对象", lambda s: _path(s, "algorithm", "target")),
        ("algorithm.component", "目标组件", lambda s: _path(s, "algorithm", "component")),
        ("algorithm.primary", "主算法", lambda s: _path(s, "algorithm", "primary")),
        ("algorithm.version", "算法版本（不是本次改动的提交）", lambda s: _path(s, "algorithm", "version")),
        ("algorithm.recipe", "recipe", lambda s: _path(s, "algorithm", "recipe")),
        ("algorithm.primary_arm", "主臂", lambda s: _path(s, "algorithm", "primary_arm")),
        ("algorithm.composition", "组合方式", lambda s: _path(s, "algorithm", "composition")),
    ):
        add_static(key, "algorithm", label, getter)

    arms = sorted({item.get("name") for snap in snapshots
                   for item in ((_path(snap, "algorithm", "arms") or [])
                                if _path(snap, "algorithm", "arms") is not _MISSING else [])
                   if isinstance(item, dict) and item.get("name")})
    if arms:
        values = []
        for snap in snapshots:
            items = _path(snap, "algorithm", "arms")
            if items is _MISSING or not isinstance(items, list):
                values.append(_MISSING)
                continue
            values.append("；".join(
                "{}={}".format(item.get("name"), item.get("loop") or "—")
                for item in items if isinstance(item, dict)
            ))
        rows.append(_condition("algorithm.arms", "algorithm", "臂与循环", values,
                               ["missing" if value is _MISSING
                                else _snap_source(snapshots[index], "algorithm")
                                for index, value in enumerate(values)]))

    param_maps = [dict_of(snap.get("params")) for snap in snapshots]
    for key in sorted({key for item in param_maps for key in item}):
        values = [item[key] if key in item else _MISSING for item in param_maps]
        rows.append(_condition("config.param." + key, "config", "参数 " + key, values,
                               ["missing" if value is _MISSING
                                else _snap_source(snapshots[index], "config")
                                for index, value in enumerate(values)]))

    budget_maps = [dict_of(snap.get("budget")) for snap in snapshots]
    budget_arms = sorted({name for item in budget_maps for name, value in item.items()
                          if isinstance(value, dict)})
    if budget_arms:
        for arm in budget_arms:
            for key in ("target_runs", "worker_calls", "tokens", "max_pairs",
                        "max_tokens", "early_stop", "baseline_reuse"):
                values = []
                for item in budget_maps:
                    arm_value = dict_of(item.get(arm))
                    values.append(arm_value[key] if key in arm_value else _MISSING)
                if all(value is _MISSING for value in values):
                    continue
                rows.append(_condition(
                    "config.budget.{}.{}".format(arm, key), "config",
                    "预算 {}.{}".format(arm, key), values,
                    ["missing" if value is _MISSING
                     else _snap_source(snapshots[index], "config")
                     for index, value in enumerate(values)]))
    elif any(budget_maps):
        values = [item if item else _MISSING for item in budget_maps]
        rows.append(_condition("config.budget", "config", "预算", values,
                               ["missing" if value is _MISSING
                                else _snap_source(snapshots[index], "config")
                                for index, value in enumerate(values)]))

    add_static("constraints.policy_hash", "constraints", "策略快照摘要",
               lambda s: _path(s, "policy_hash"))
    add_static("constraints.stages", "constraints", "阶段绑定",
               lambda s: _path(s, "policy", "experiment", "stages"))

    add_static("seed.spec", "seed", "spec Seed",
               lambda s: _path(s, "seed", "spec"))
    add_static("seed.random", "seed", "随机种子",
               lambda s: _path(s, "seed", "random"))
    seed_arms = sorted({name for snap in snapshots
                        for name in dict_of(_path(snap, "seed", "arms")
                                           if _path(snap, "seed", "arms") is not _MISSING
                                           else {})})
    for arm in seed_arms:
        values = [_path(snap, "seed", "arms", arm) for snap in snapshots]
        if all(value is _MISSING for value in values):
            continue
        rows.append(_condition("seed.arm." + arm, "seed", "arm {} Seed".format(arm), values,
                               ["missing" if value is _MISSING
                                else _snap_source(snapshots[index], "seed")
                                for index, value in enumerate(values)]))

    role_names = sorted({role for snap in snapshots
                         for role in dict_of(_path(snap, "dataset", "roles")
                                            if _path(snap, "dataset", "roles") is not _MISSING
                                            else {})})
    for role in role_names:
        values = [_path(snap, "dataset", "roles", role) for snap in snapshots]
        rows.append(_condition("dataset.role." + role, "dataset", "角色 " + role, values,
                               ["missing" if value is _MISSING
                                else _snap_source(snapshots[index], "dataset")
                                for index, value in enumerate(values)]))
    add_static("dataset.samples", "dataset", "样本 id",
               lambda s: _path(s, "dataset", "samples"))
    add_static("dataset.digests", "dataset", "样本内容摘要",
               lambda s: _path(s, "dataset", "digests"))
    add_static("dataset.missing", "dataset", "缺内容摘要的样本",
               lambda s: _path(s, "dataset", "missing"))

    add_static("materials.kind", "materials", "材料类型",
               lambda s: _path(s, "materials", "kind"))
    add_static("materials.seed_digest", "materials", "候选文本摘要",
               lambda s: _path(s, "materials", "seed", "digest"))
    add_static("materials.seed_chars", "materials", "候选文本字符数",
               lambda s: _path(s, "materials", "seed", "chars"))
    add_static("materials.seed_lines", "materials", "候选文本行数",
               lambda s: _path(s, "materials", "seed", "lines"))
    add_static("materials.seed_preview", "materials", "候选文本首行",
               lambda s: _path(s, "materials", "seed", "preview"))
    add_static("materials.goal", "materials", "目标说明",
               lambda s: _path(s, "materials", "goal"))
    add_static("materials.rules", "materials", "补充规则",
               lambda s: _path(s, "materials", "rules"))
    add_static("materials.scenario_digest", "materials", "场景摘要",
               lambda s: _path(s, "materials", "scenario", "digest"))

    for key, label, getter in (
        ("constraints.objective.primary", "主指标",
         lambda s: _path(s, "policy", "objective", "primary")),
        ("constraints.objective.hard_constraints", "硬约束",
         lambda s: _path(s, "policy", "objective", "hard_constraints")),
        ("constraints.decision.method", "判定方法",
         lambda s: _path(s, "policy", "decision", "method")),
        ("constraints.decision.alpha", "判定 alpha",
         lambda s: _path(s, "policy", "decision", "alpha")),
        ("constraints.cost.primary_dimension", "主成本维度",
         lambda s: _path(s, "policy", "cost", "primary_dimension")),
        ("constraints.cost.B", "成本预算 B",
         lambda s: _path(s, "policy", "cost", "B")),
        ("constraints.cost.epsilon", "成本 epsilon",
         lambda s: _path(s, "policy", "cost", "epsilon")),
        ("constraints.cost.delta", "成本 delta",
         lambda s: _path(s, "policy", "cost", "delta")),
        ("constraints.cost.runs.max_pairs", "runs.max_pairs",
         lambda s: _path(s, "policy", "cost", "runs", "max_pairs")),
        ("constraints.cost.runs.max_tokens", "runs.max_tokens",
         lambda s: _path(s, "policy", "cost", "runs", "max_tokens")),
        ("constraints.cost.runs.early_stop", "runs.early_stop",
         lambda s: _path(s, "policy", "cost", "runs", "early_stop")),
        ("constraints.cost.runs.baseline_reuse", "runs.baseline_reuse",
         lambda s: _path(s, "policy", "cost", "runs", "baseline_reuse")),
        ("constraints.samples.core_regression", "samples.core_regression",
         lambda s: _path(s, "policy", "samples", "core_regression")),
        ("constraints.samples.field_eval", "samples.field_eval",
         lambda s: _path(s, "policy", "samples", "field_eval")),
        ("constraints.samples.test", "samples.test",
         lambda s: _path(s, "policy", "samples", "test")),
        ("constraints.rubrics.threshold", "rubrics.threshold",
         lambda s: _path(s, "policy", "rubrics", "threshold")),
        ("constraints.rubrics.double_label", "rubrics.double_label",
         lambda s: _path(s, "policy", "rubrics", "double_label")),
        ("constraints.autonomy.default", "autonomy.default",
         lambda s: _path(s, "policy", "autonomy", "default")),
        ("evaluation.profile", "评测面",
         lambda s: _path(s, "evaluation", "profile")),
        ("evaluation.scoring", "评分定义",
         lambda s: _path(s, "evaluation", "scoring")),
        ("evaluation.judge_sha256", "判定文件摘要",
         lambda s: _path(s, "evaluation", "judge_sha256")),
        ("evaluation.execution", "执行方式",
         lambda s: _path(s, "evaluation", "execution")),
        ("evaluation.decision", "判定",
         lambda s: _path(s, "evaluation", "decision")),
        ("evaluation.stop_reason", "停止原因",
         lambda s: _path(s, "evaluation", "stop_reason")),
        ("evaluation.paired", "成对结果",
         lambda s: _path(s, "evaluation", "paired")),
    ):
        group = "constraints" if key.startswith("constraints.") else "evaluation"
        add_static(key, group, label, getter)
    return rows


def _metric_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    return number_of(value)


def _metric_sources(data: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    experiment = dict_of(data.get("experiment"))
    sources = [
        ("experiment.metrics", dict_of(experiment.get("metrics"))),
        ("conclusion.metrics", dict_of(dict_of(data.get("conclusion")).get("metrics"))),
        ("judge_meta.metrics", dict_of(dict_of(experiment.get("judge_meta")).get("metrics"))),
        ("data.metrics", dict_of(data.get("metrics"))),
    ]
    for index, item in enumerate(data.get("rounds") or []):
        sources.append(("rounds[{}].metrics".format(index), dict_of(dict_of(item).get("metrics"))))
    for index, item in enumerate(data.get("candidates") or []):
        sources.append(("candidates[{}].metrics".format(index), dict_of(dict_of(item).get("metrics"))))
    return sources


def _record_metric(data: Dict[str, Any], metric_id: str) -> Tuple[Any, str]:
    """只在记录里找已写入的指标值；找不到就是缺失，不按当前策略重算。"""
    for source, metrics in _metric_sources(data):
        if metric_id not in metrics:
            continue
        value = _metric_number(metrics.get(metric_id))
        if value is not None:
            return value, source
    return _MISSING, ""


_INVALID_METRIC = object()


def _strict_metric_value(data: Dict[str, Any], metric_id: str) -> Tuple[Any, str]:
    """Pareto 坐标取值：拒绝布尔、null 和非数值，不改既有比较读数的展示口径。"""
    for source, metrics in _metric_sources(data):
        if metric_id not in metrics:
            continue
        value = metrics.get(metric_id)
        if isinstance(value, bool) or number_of(value) is None:
            return _INVALID_METRIC, source
        return float(value), source
    return _MISSING, ""


def _primary_round(data: Dict[str, Any]) -> Dict[str, Any]:
    arm = text_of(data.get("primary_arm"))
    for item in data.get("rounds") or []:
        if isinstance(item, dict) and text_of(item.get("arm")) == arm:
            return item
    return {}


def _primary_candidates(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    arm = text_of(data.get("primary_arm"))
    return [item for item in (data.get("candidates") or [])
            if isinstance(item, dict) and text_of(item.get("arm")) == arm]


def _best_candidate(data: Dict[str, Any]) -> Dict[str, Any]:
    candidates = _primary_candidates(data)
    best_id = text_of(_primary_round(data).get("best_id"))
    if best_id:
        for item in candidates:
            if text_of(item.get("candidate_id")) == best_id:
                return item
    scored = [item for item in candidates
              if number_of(item.get("mean_score")) is not None]
    if scored:
        return max(scored, key=lambda item: number_of(item.get("mean_score")) or 0.0)
    return candidates[-1] if candidates else {}


def _sample_scores(data: Dict[str, Any], summary: Dict[str, Any]) -> Dict[str, float]:
    if summary.get("phase") == "search":
        raw = dict_of(_best_candidate(data).get("scores"))
        out: Dict[str, float] = {}
        for sample_id, value in raw.items():
            number = number_of(value)
            if number is not None:
                out[str(sample_id)] = number
        return out
    return per_sample_of(data, "candidate")


def _result_value(metric_id: str, data: Dict[str, Any],
                  summary: Dict[str, Any]) -> Tuple[Any, str]:
    phase = summary.get("phase")
    experiment = dict_of(data.get("experiment"))
    if metric_id == "score":
        if phase == "search":
            value = primary_score_of(data)
            if value is not None:
                round_ = _primary_round(data)
                source = ("rounds.<primary>.eval_score"
                          if number_of(round_.get("eval_score")) is not None
                          else "rounds.<primary>.best_score")
                return value, source
            return _MISSING, ""
        value = score_of(data, "candidate")
        return (value, "experiment.candidate.score") if value is not None else (_MISSING, "")
    if metric_id == "baseline_score":
        value = score_of(data, "baseline")
        return (value, "experiment.baseline.score") if value is not None else (_MISSING, "")
    if metric_id == "best_score":
        if phase != "search":
            return _MISSING, ""
        value = number_of(_primary_round(data).get("best_score"))
        if value is not None:
            return value, "rounds.<primary>.best_score"
        value = number_of(_best_candidate(data).get("mean_score"))
        return (value, "candidates[best].mean_score") if value is not None else (_MISSING, "")
    if metric_id == "candidates":
        if phase != "search" or not isinstance(data.get("candidates"), list):
            return _MISSING, ""
        return len(_primary_candidates(data)), "candidates[arm=primary]"
    # cost.* 是「一次诊断」的口径（逐样本取均值），只认执行侧写进 conclusion 的读数。
    # 不回退到搜索侧计数器：worker_calls 是改写模型调用次数，rounds.calls 是
    # target_runs 已花次数的旧别名，两者都不是诊断的工具调用。搜索侧成本走
    # usage.tokens / usage.worker_calls / usage.target_runs 各自的行。
    if metric_id == "cost.tokens":
        conclusion = dict_of(data.get("conclusion"))
        cost = dict_of(conclusion.get("cost"))
        value = number_of(dict_of(cost.get("tokens")).get("candidate"))
        if value is not None:
            return value, "conclusion.cost.tokens.candidate"
        dimensions = dict_of(dict_of(conclusion.get("metrics")).get("cost_dimensions"))
        value = number_of(dict_of(dimensions.get("tokens")).get("candidate"))
        return (value, "conclusion.metrics.cost_dimensions.tokens.candidate") \
            if value is not None else (_MISSING, "")
    if metric_id == "cost.calls":
        conclusion = dict_of(data.get("conclusion"))
        dimensions = dict_of(dict_of(conclusion.get("metrics")).get("cost_dimensions"))
        value = number_of(dict_of(dimensions.get("tool_calls")).get("candidate"))
        return (value, "conclusion.metrics.cost_dimensions.tool_calls.candidate") \
            if value is not None else (_MISSING, "")
    if metric_id == "cost.ms":
        conclusion = dict_of(data.get("conclusion"))
        dimensions = dict_of(dict_of(conclusion.get("metrics")).get("cost_dimensions"))
        value = number_of(dict_of(dimensions.get("elapsed_ms")).get("candidate"))
        return (value, "conclusion.metrics.cost_dimensions.elapsed_ms.candidate") \
            if value is not None else (_MISSING, "")
    if metric_id.startswith("paired."):
        paired = paired_of(data)
        key = metric_id.split(".", 1)[1]
        value = number_of((paired or {}).get(key))
        return (value, "paired." + key) if value is not None else (_MISSING, "")
    if metric_id == "usage.target_runs":
        usage = dict_of(data.get("usage"))
        value = number_of(dict_of(usage.get("values")).get("target_runs"))
        if value is not None:
            return value, "usage.values.target_runs"
        primary = text_of(data.get("primary_arm"))
        used = dict_of(dict_of(dict_of(data.get("budget")).get(primary)).get("used"))
        value = number_of(used.get("target_runs"))
        if value is not None:
            return value, "budget.<primary>.used.target_runs"
        used = dict_of(dict_of(_primary_round(data).get("budget")).get("used"))
        value = number_of(used.get("target_runs"))
        return (value, "rounds.<primary>.budget.used.target_runs") \
            if value is not None else (_MISSING, "")
    if metric_id == "usage.tokens":
        if phase != "search":
            return _MISSING, ""
        usage = dict_of(data.get("usage"))
        value = number_of(dict_of(usage.get("values")).get("tokens"))
        if value is not None:
            return value, "usage.values.tokens"
        primary = text_of(data.get("primary_arm"))
        used = dict_of(dict_of(dict_of(data.get("budget")).get(primary)).get("used"))
        value = number_of(used.get("tokens"))
        if value is not None:
            return value, "budget.<primary>.used.tokens"
        used = dict_of(dict_of(_primary_round(data).get("budget")).get("used"))
        value = number_of(used.get("tokens"))
        return (value, "rounds.<primary>.budget.used.tokens") \
            if value is not None else (_MISSING, "")
    if metric_id == "usage.worker_calls":
        usage = dict_of(data.get("usage"))
        value = number_of(dict_of(usage.get("values")).get("worker_calls"))
        if value is not None:
            return value, "usage.values.worker_calls"
        value = number_of(_primary_round(data).get("worker_calls"))
        if value is not None:
            return value, "rounds.<primary>.worker_calls"
        primary = text_of(data.get("primary_arm"))
        used = dict_of(dict_of(dict_of(data.get("budget")).get(primary)).get("used"))
        value = number_of(used.get("worker_calls"))
        return (value, "budget.<primary>.used.worker_calls") if value is not None else (_MISSING, "")
    if metric_id == "steps":
        for name in ("steps", "step_count"):
            value, source = _record_metric(data, name)
            if value is not None:
                return value, source
        usage = dict_of(data.get("usage"))
        value = number_of(dict_of(usage.get("values")).get("steps"))
        if value is not None:
            return value, "usage.values.steps"
        return _MISSING, ""
    value, source = _record_metric(data, metric_id)
    return value, source


def _build_result_metrics(selected: List[Dict[str, Any]],
                          raws: List[Dict[str, Any]],
                          same_scoring: bool) -> List[Dict[str, Any]]:
    same_phase = len({item.get("phase") for item in selected}) == 1
    definitions = [
        ("score", "outcome", "high", "主读数：搜索取主臂 eval 均分，验证取 candidate 均分"),
        ("baseline_score", "outcome", "high", "验证记录的 baseline 均分"),
        ("best_score", "outcome", "high", "搜索主臂记录的最高分"),
        ("candidates", "outcome", "high", "搜索主臂的 candidate 数"),
        ("case_hit", "quality", None, ""),
        ("root_cause", "quality", None, ""),
        ("fix", "quality", None, ""),
        ("safety", "quality", None, ""),
        ("routing", "quality", None, ""),
        ("follow_ups", "quality", None, ""),
        ("cost.tokens", "cost", None, ""),
        ("cost.calls", "cost", None, ""),
        ("cost.ms", "cost", None, ""),
        ("paired.b", "paired", "high", "candidate 独家胜出的样本数"),
        ("paired.c", "paired", "low", "baseline 独家胜出的样本数"),
        ("paired.n", "paired", "high", "成对样本数"),
        ("usage.target_runs", "usage", "low", "搜索记录的已用目标执行次数"),
        ("usage.worker_calls", "usage", "low", "搜索记录的改写模型调用次数"),
        ("usage.tokens", "usage", "low", "搜索主臂的已用 token 总量"),
    ]
    if any(
        _result_value("steps", data, selected[index])[0] is not _MISSING
        for index, data in enumerate(raws)
    ):
        definitions.append((
            "steps", "usage", "low",
            "执行步骤数；只读记录里写出的 steps/step_count，不用工具调用次数代替",
        ))
    rows: List[Dict[str, Any]] = []
    for metric_id, group, direction, description in definitions:
        spec = DEFAULT_METRICS.get(metric_id)
        role = spec.role if spec else ("readout" if group in ("outcome", "usage", "paired")
                                       else "readout")
        direction = spec.direction if spec else (direction or "high")
        if metric_id in ("score", "baseline_score"):
            mapped = {DIRECTION_ALIASES.get(str(dict_of(item.get("scoring")).get("direction")))
                      for item in selected}
            mapped.discard(None)
            if len(mapped) == 1:
                direction = mapped.pop()
        description = spec.description if spec else description
        values: List[Any] = []
        sources: List[str] = []
        for index, data in enumerate(raws):
            value, source = _result_value(metric_id, data, selected[index])
            values.append(value)
            sources.append(source)
        present = [value is not _MISSING for value in values]
        clean = [None if value is _MISSING else value for value in values]
        numeric = [value if isinstance(value, (int, float)) and not isinstance(value, bool)
                   else None for value in clean]
        delta = None
        rate = None
        if numeric[0] is not None and numeric[1] is not None and direction != "pass":
            delta = round(float(numeric[1]) - float(numeric[0]), 9)
            if float(numeric[0]) != 0:
                rate = round((float(numeric[1]) - float(numeric[0])) / abs(float(numeric[0])), 9)
        quality = metric_id in ("case_hit", "root_cause", "fix", "safety", "routing",
                                "follow_ups", "score", "baseline_score", "best_score")
        comparable = same_phase and (same_scoring if quality else True) and all(present)
        note = ""
        if not any(present):
            note = "两次都没有记录该指标。"
        elif not all(present):
            note = "一次未记录，差值不计算。"
        elif direction == "pass":
            note = "通过/不通过指标，不计算差值。"
        elif not comparable:
            note = ("评分定义、判定文件或阶段不一致，差值只作算术参考。"
                    if quality else "阶段不同，成本口径不同，差值只作算术参考。")
        rows.append({
            "id": metric_id,
            "label": RESULT_METRIC_LABELS.get(metric_id, metric_id),
            "group": group,
            "role": role,
            "direction": direction,
            "description": description,
            "values": clean,
            "present": present,
            "sources": sources,
            "delta": delta,
            "rate": rate,
            "comparable": comparable,
            "note": note,
        })
    return rows


def _build_charts(result_metrics: List[Dict[str, Any]],
                  selected: List[Dict[str, Any]],
                  raws: List[Dict[str, Any]],
                  same_scoring: bool) -> Dict[str, Any]:
    bars = []
    for row in result_metrics:
        numeric = [value if isinstance(value, (int, float)) and not isinstance(value, bool)
                   else None for value in row["values"]]
        if not any(value is not None for value in numeric):
            continue
        bars.append({
            "id": row["id"], "label": row["label"], "values": numeric,
            "present": row["present"], "direction": row["direction"],
        })

    sample_maps = [_sample_scores(data, selected[index])
                   for index, data in enumerate(raws)]
    common = sorted(set.intersection(*[set(item) for item in sample_maps])) if sample_maps else []
    sample_lines = {
        "available": len(common) >= 2,
        "labels": common,
        "series": [],
        "comparable": same_scoring,
        "reason": ("" if len(common) >= 2
                   else "共同样本少于 2 条，不画逐样本折线。"),
    }
    if sample_lines["available"]:
        for index, item in enumerate(selected):
            sample_lines["series"].append({
                "experimentId": item.get("experimentId", ""),
                "label": item.get("experimentId", "") or item.get("eventId", ""),
                "values": [sample_maps[index].get(sample_id) for sample_id in common],
            })

    candidate_lines = {"available": False, "labels": [], "series": [],
                       "comparable": False,
                       "reason": "这两条记录都不是搜索记录，没有 candidate 序列。"}
    points = []
    for index, data in enumerate(raws):
        if selected[index].get("phase") != "search":
            continue
        candidates = [item for item in _primary_candidates(data)
                      if number_of(item.get("mean_score")) is not None]
        if candidates:
            points.append({
                "experimentId": selected[index].get("experimentId", ""),
                "label": selected[index].get("experimentId", "")
                or selected[index].get("eventId", ""),
                "points": [{
                    "candidateId": text_of(item.get("candidate_id")),
                    "score": number_of(item.get("mean_score")),
                } for item in candidates],
            })
    if points and any(len(item["points"]) >= 2 for item in points):
        width = max(len(item["points"]) for item in points)
        candidate_lines = {
            "available": True,
            "labels": [str(index + 1) for index in range(width)],
            "series": [{
                "experimentId": item["experimentId"],
                "label": item["label"],
                "values": [point["score"] if index < len(item["points"]) else None
                           for index, point in enumerate(item["points"])],
            } for item in points],
            "comparable": False,
            "reason": "两条线按各自记录的 candidate 顺序画，不代表同一迭代对齐。",
        }
    return {
        "bars": bars,
        "sampleLines": sample_lines,
        "candidateLines": candidate_lines,
        "notes": ["柱状图只画记录里已有的数值；缺失的一侧留空。",
                  "折线图不补点：两次的样本或 candidate 顺序不同就不连线。"],
    }


def _snapshot_checks(snapshots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []

    def add(check_id: str, level: str, title: str, detail: str) -> None:
        checks.append({"id": check_id, "level": level, "title": title, "detail": detail})

    if any(snap.get("source") == "none" for snap in snapshots):
        add("snapshot", "manual", "缺少条件快照",
            "至少一条实验没有实验配置包，也没有事件里的 spec/config 快照；未记录的字段按缺失显示。")
    source_kinds = {snap.get("source") for snap in snapshots}
    if "prep" in source_kinds and "event" in source_kinds:
        add("snapshot_source", "manual", "条件快照来源不同",
            "一次来自实验配置包，一次来自实验事件；字段集合与详细程度可能不同。")
    if any(snap.get("phase") == "search" and not dict_of(snap.get("prep")).get("found")
           for snap in snapshots):
        add("prep", "manual", "没有实验配置包快照",
            "搜索记录找不到同名实验配置包；条件回退到事件里的 spec_snapshot / config_snapshot。")
    mismatched = [snap for snap in snapshots
                  if any(item.get("status") == "mismatch"
                         for item in dict_of(snap.get("prep")).get("integrity") or [])]
    if mismatched:
        add("prep_integrity", "warn", "实验配置包内容与清单摘要不一致",
            "、".join(str(snap.get("prep", {}).get("id") or snap.get("experimentId"))
                     for snap in mismatched)
            + "：包内文件在生成后被改过，条件仍按包内文件展示并标明来源。")
    spec_mismatch = [snap for snap in snapshots if snap.get("specMatch") is False]
    if spec_mismatch:
        add("spec_snapshot", "warn", "实验配置包 spec 与事件快照不一致",
            "、".join(str(snap.get("prep", {}).get("id") or snap.get("experimentId"))
                     for snap in spec_mismatch)
            + "：条件优先展示实验配置包内容；实际执行用的 spec 与它不同。")
    return checks


def summarize_event(row: Dict[str, Any]) -> Dict[str, Any]:
    """compare 与 export 共用的读侧摘要：只读事件，不补值。"""
    data = dict_of(row.get("data"))
    experiment = dict_of(data.get("experiment"))
    proposal = dict_of(data.get("proposal"))
    phase = phase_of(data)
    return {
        "eventId": str(row.get("event_id") or ""),
        "experimentId": str(row.get("experiment_id") or ""),
        "proposalId": str(row.get("proposal_id") or proposal.get("id") or ""),
        "at": str(row.get("at") or ""),
        "phase": phase,
        "runId": run_id_of(data),
        "title": (text_of(proposal.get("summary")) or text_of(experiment.get("summary"))
                  or text_of(data.get("purpose"))
                  or text_of(data.get("component")) or "(未命名实验)"),
        "target": (text_of(proposal.get("target")) or text_of(experiment.get("target_kind"))
                   or text_of(data.get("target"))),
        "component": (text_of(proposal.get("component"))
                      or text_of(experiment.get("target_component"))
                      or text_of(data.get("component"))),
        "evalProfile": text_of(experiment.get("eval_profile_id")),
        "exploratory": bool(experiment.get("exploratory") or data.get("exploratory")),
        "execution": text_of(experiment.get("execution")),
        "decision": decision_of(data),
        "stopReason": text_of(data.get("stop_reason")),
        "scoring": scoring_of(data),
        "judgeSha256": text_of(experiment.get("judge_sha256")),
        "judgeMeta": dict_of(experiment.get("judge_meta")),
        "samples": samples_of(data),
        "sampleDigests": sample_digests_of(data),
        "baseRev": base_rev_of(data),
        "validationMetrics": dict_of(dict_of(experiment.get("validation")).get("input")).get("metrics"),
        "solutionConstraints": dict_of(dict_of(dict_of(data.get("conclusion")).get("metrics")).get("constraints")),
        "algorithm": algorithm_of(data),
        "model": model_of(data),
        "budget": budget_of(data),
        "usage": usage_of(data),
        "missing": missing_of(data),
        "randomSeed": data.get("random_seed"),
        "source": source_of(data),
        "baselineScore": score_of(data, "baseline"),
        "candidateScore": score_of(data, "candidate"),
        "primaryScore": primary_score_of(data) if phase == "search" else None,
        "paired": paired_of(data),
        "perSample": {"baseline": per_sample_of(data, "baseline"),
                      "candidate": per_sample_of(data, "candidate")},
        "candidates": [item for item in (data.get("candidates") or [])
                       if isinstance(item, dict)],
        "rounds": [item for item in (data.get("rounds") or [])
                   if isinstance(item, dict)],
    }


def _stable(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _scoring_key(scoring: Optional[Dict[str, str]]) -> Optional[str]:
    if not scoring:
        return None
    return _stable({key: scoring.get(key, "") for key in
                    ("id", "version", "scale", "direction")})


def _score_row(item: Dict[str, Any], same_scoring: bool) -> Dict[str, Any]:
    baseline = item["baselineScore"]
    candidate = item["candidateScore"]
    delta = None
    if (same_scoring and item["phase"] == "validation" and item["scoring"]
            and baseline is not None and candidate is not None):
        delta = round(candidate - baseline, 9)
    return {
        "eventId": item["eventId"],
        "experimentId": item["experimentId"],
        "phase": item["phase"],
        "title": item["title"],
        "baseline": baseline,
        "candidate": candidate,
        "primary": item["primaryScore"],
        "delta": delta,
        "paired": item["paired"],
        "decision": item["decision"],
        "stopReason": item["stopReason"],
    }


def _scoring_compatible(selected: List[Dict[str, Any]]) -> bool:
    """评分定义一致且判定文件相同，才允许计算差值。"""
    keys = {_scoring_key(item["scoring"]) for item in selected}
    if len(keys) != 1 or None in keys:
        return False
    judges = [text_of(item.get("judgeSha256")) for item in selected]
    if any(judges) and not all(judges):
        return False
    return len({judge for judge in judges if judge}) <= 1


def _per_sample_table(selected: List[Dict[str, Any]]) -> Dict[str, Any]:
    if any(not item["perSample"]["baseline"] or not item["perSample"]["candidate"]
           for item in selected):
        return {"available": False, "samples": [], "rows": [],
                "reason": "至少一个实验没有逐样本分数；不生成逐样本表。"}
    sample_sets = [set(item["perSample"]["baseline"]) for item in selected]
    common = sorted(set.intersection(*sample_sets)) if sample_sets else []
    if not common:
        return {"available": False, "samples": [], "rows": [],
                "reason": "这些实验没有共同样本；不生成逐样本表。"}
    comparable = _scoring_compatible(selected)
    rows = []
    for sample_id in common:
        cells = []
        for item in selected:
            before = item["perSample"]["baseline"].get(sample_id)
            after = item["perSample"]["candidate"].get(sample_id)
            cells.append({
                "eventId": item["eventId"],
                "baseline": before,
                "candidate": after,
                "delta": (round(after - before, 9)
                          if comparable and before is not None and after is not None
                          else None),
            })
        rows.append({"sample": sample_id, "cells": cells})
    return {"available": True, "samples": common, "rows": rows,
            "reason": ("" if comparable
                       else "评分定义或判定文件不一致；只并列展示数值，不计算差值。")}


def _comparability(selected: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []

    def add(check_id: str, level: str, title: str, detail: str) -> None:
        checks.append({"id": check_id, "level": level, "title": title, "detail": detail})

    phases = {item["phase"] for item in selected}
    if len(phases) > 1:
        add("phase", "error", "阶段不同",
            "搜索记录是连续评分的搜索过程，验证记录是逐样本 0/1 的配对判定；"
            "两边的分数定义不同，不能放在一起比优劣。")
    targets = {item["target"] for item in selected}
    if len(targets) > 1:
        add("target", "error", "优化对象不同", "、".join(sorted(targets)))
    components = {item["component"] for item in selected}
    if len(components) > 1:
        add("component", "warn", "目标组件不同", "、".join(sorted(components)))

    keys = {_scoring_key(item["scoring"]) for item in selected}
    if keys == {None}:
        add("scoring", "manual", "评分定义未记录",
            "这些记录都没写评分定义（id/version/scale/direction）；只并列展示数值，"
            "不判断哪次更好。")
    elif None in keys:
        add("scoring", "error", "部分记录没有评分定义",
            "同一组里有的记录写了评分定义、有的没写；无法确认分数按同一个定义计算。")
    elif len(keys) > 1:
        add("scoring", "error", "评分定义不同",
            "评分 id、版本、计分方式或方向不一致；不计算差值。")

    profiles = {item["evalProfile"] for item in selected if item["evalProfile"]}
    if len(profiles) > 1:
        add("evaluator", "error", "评测面不同", "、".join(sorted(profiles)))

    sample_sets = [set(item["samples"]) for item in selected]
    union = set().union(*sample_sets) if sample_sets else set()
    common = set.intersection(*sample_sets) if sample_sets else set()
    if len(union) != len(common):
        add("samples", "warn", "样本集不完全相同",
            "并集 {} 条，交集 {} 条；两次的样本构成不同。".format(
                len(union), len(common)))

    algorithms = {_stable(item["algorithm"]) for item in selected}
    if len(algorithms) > 1:
        add("algorithm", "info", "算法不同", "这是算法对照；不同算法的预算统计方式不同。")

    models = {_stable(item["model"]) for item in selected}
    if all(not item["model"]["id"] for item in selected):
        add("model", "manual", "模型未记录",
            "这些记录都没有记实际调用的模型；不能把它当成同一模型下的对照。")
    elif any(not item["model"]["id"] for item in selected):
        add("model", "manual", "部分记录没有模型",
            "同一组里有的记录写了模型、有的没写；无法确认是否同一模型。")
    elif len(models) > 1:
        add("model", "warn", "模型不同",
            "模型不同时，分数差不能全部归因于改动或算法。")

    judges = [text_of(item.get("judgeSha256")) for item in selected]
    if any(judges) and not all(judges):
        add("judge", "manual", "部分记录没有判定文件摘要",
            "同一组里有的记录写了 judge 文件摘要、有的没写；无法确认是否同一套判定。")
    elif len({judge for judge in judges if judge}) > 1:
        add("judge", "error", "判定文件不同",
            "这几次实验用的 judge 文件摘要不同；不计算差值。")

    budgets = [item["budget"] for item in selected]
    if all(not budget for budget in budgets):
        add("budget", "manual", "预算未记录", "这些记录没有预算字段。")
    elif len({_stable(budget) for budget in budgets}) > 1:
        add("budget", "warn", "预算不同",
            "预算不同时，分数差不能全部归因于改动或算法。")

    seeds = [item["randomSeed"] for item in selected if item["phase"] == "search"]
    if seeds and len({_stable(seed) for seed in seeds}) > 1:
        add("seed", "warn", "随机种子不同", "随机波动会混进比较。")

    if not _per_sample_table(selected)["available"]:
        add("per_sample", "manual", "缺逐样本分数",
            "没有共同样本或缺少逐样本分数；不生成配对表。")
    return checks


def comparison_statistics(selected: List[Dict[str, Any]], snapshots: List[Dict[str, Any]],
                          checks: List[Dict[str, Any]]) -> Dict[str, Any]:
    result = {"available": False, "decision": "unknown", "reasons": [],
              "significance": {"state": "unknown", "alpha": 0.05, "exploratory": True},
              "scope": "candidate_B_minus_candidate_A",
              "note": "探索性配对统计，不替代独立评估 Decision；未校正重复比较。"}
    reasons = result["reasons"]
    if len(selected) != 2 or len(snapshots) != 2:
        reasons.append("配对统计只支持两条记录")
        return result
    if any(item.get("phase") != "validation" for item in selected):
        reasons.append("搜索内评分不用于显著性判断，请选择独立验证记录")
    if not _scoring_compatible(selected):
        reasons.append("评分定义或判定文件不可比")
    reasons.extend(check["title"] for check in checks if check.get("level") in ("error", "warn", "manual"))
    scores = [dict_of(item.get("perSample")).get("candidate") or {} for item in selected]
    ids = set(scores[0])
    if not ids or ids != set(scores[1]):
        reasons.append("逐样本评分缺失或样本集合不同")
    digests = [dict_of(dict_of(snap.get("dataset")).get("digests")) for snap in snapshots]
    if any(not digests[0].get(key) or digests[0].get(key) != digests[1].get(key) for key in ids):
        reasons.append("样本内容版本缺失或不同")
    if reasons:
        result["reasons"] = list(dict.fromkeys(reasons))
        return result
    values = [(scores[0][key], scores[1][key]) for key in sorted(ids)]
    if any(number_of(value) is None or not math.isfinite(value)
           for pair in values for value in pair):
        reasons.append("评分包含无效数值")
        return result
    if len(values) < 2:
        reasons.append("样本不足两条，无法估计置信区间")
        return result
    result.update(available=True, n=len(values),
                  confidenceInterval=paired_diff_ci([b - a for a, b in values]),
                  method="paired_normal_approximation", significant=None)
    if len(values) < 30:
        result["warnings"] = ["小样本的正态近似区间可能不可靠；不得据此直接接受改动"]
    scoring = selected[0].get("scoring") or {}
    if scoring.get("scale") == "binary_0_1" and all(value in (0, 1) for pair in values for value in pair):
        higher = scoring.get("direction") == "higher_is_better"
        if scoring.get("direction") in ("higher_is_better", "lower_is_better"):
            wins = sum((b > a) if higher else (b < a) for a, b in values)
            losses = sum((b < a) if higher else (b > a) for a, b in values)
            result["binary"] = {"wins": wins, "losses": losses,
                                "oneSidedP": exact_mcnemar_ge(wins, losses),
                                "hypothesis": "B better than A"}
            p_two_sided = min(1.0, 2 * min(exact_mcnemar_ge(wins, losses), exact_mcnemar_ge(losses, wins)))
            significant = p_two_sided <= 0.05
            result["significant"] = significant
            result["significance"].update(
                state="significant" if significant else "not_significant",
                method="exact_paired_binary_two_sided", pValue=p_two_sided,
                favored=("B" if wins > losses else "A") if significant else None)
    elif len(values) >= 30:
        interval = result["confidenceInterval"]
        significant = interval["low"] > 0 or interval["high"] < 0
        direction = scoring.get("direction")
        result["significant"] = significant
        favored = None
        if significant and direction in ("higher_is_better", "lower_is_better"):
            favored = "B" if (interval["mean"] > 0) == (direction == "higher_is_better") else "A"
        result["significance"].update(state="significant" if significant else "not_significant",
                                      method="paired_normal_95ci", favored=favored)
    else:
        result["significance"]["reason"] = "连续评分少于 30 对，仅展示探索性区间，不给显著性结论"
    return result


def build_compare(rows: List[Dict[str, Any]], keys: List[str],
                  source: Dict[str, Any], base: Path) -> Dict[str, Any]:
    """并列比较两次实验：条件快照、结果读数、逐样本表、图表与可比性检查。

    条件优先读各自的实验配置包；没有实验配置包时读事件里的 spec_snapshot /
    config_snapshot。只比较、不排名：条件不同时保留数值，不给出哪次更好的结论。
    """
    keys = [str(key) for key in keys if str(key).strip()]
    if len(keys) < 2:
        raise ObservatoryArgs("compare 至少需要两个 --experiment")
    if len(set(keys)) != len(keys):
        raise ObservatoryArgs("compare 需要两个不同的 --experiment")
    selected = [summarize_event(find_target(rows, key)) for key in keys]
    raws = [dict_of(find_target(rows, key).get("data")) for key in keys]
    snapshots = [_snapshot_for(base, selected[index], raws[index])
                 for index in range(len(selected))]
    conditions = _build_conditions(snapshots)
    checks = _comparability(selected) + _snapshot_checks(snapshots)
    if any(check["level"] == "error" for check in checks):
        verdict = "不可直接比较"
    elif any(check["level"] in ("warn", "manual") for check in checks):
        verdict = "有条件可比"
    else:
        verdict = "条件一致，可直接比较"
    same_scoring = _scoring_compatible(selected)
    result_metrics = _build_result_metrics(selected, raws, same_scoring)
    return {
        "schema": "rsi-observatory-compare-v1",
        "generatedAt": now_iso(),
        "source": source,
        "experiments": selected,
        "snapshots": snapshots,
        "conditions": conditions,
        "scores": [_score_row(item, same_scoring) for item in selected],
        "perSample": _per_sample_table(selected),
        "resultMetrics": result_metrics,
        "charts": _build_charts(result_metrics, selected, raws, same_scoring),
        "comparability": {"verdict": verdict, "checks": checks},
        "selection": {
            "mode": "side-by-side",
            "ranking": False,
            "supported": False,
            "reason": "只并列展示两次实验的条件与读数，不按质量或成本排名；"
                      "GEPA 内部的逐样本 Pareto 选择不是跨实验质量与成本比较。",
        },
        "statistics": comparison_statistics(selected, snapshots, checks),
        "metricGuide": METRIC_GUIDE,
        "missing": [{
            "eventId": item.get("eventId", ""),
            "experimentId": item.get("experimentId", ""),
            "items": snapshots[index].get("missing", []),
        } for index, item in enumerate(selected)],
        "notes": ["条件来自各自的实验配置包；没有实验配置包时回退到事件快照，不读当前配置。",
                  "差值 = B − A，变化率 = 差值 / |A|；A 为 0 时不给变化率。",
                  "条件不同时只并列展示数值；差值不代表哪次更好。",
                  "跨实验比较只对照读数，不做帕累托筛选或排名；步骤数仅在记录提供时显示。",
                  "逐样本差值只在评分定义一致且记录完整时计算。"],
    }


PARETO_METRIC_IDS = (
    "score", "baseline_score", "case_hit", "root_cause", "fix", "routing",
    "follow_ups", "cost.tokens", "cost.calls", "cost.ms", "steps",
)
DEFAULT_PARETO_METRICS = ("score", "cost.tokens")


def _pareto_direction(metric_id: str, selected: List[Dict[str, Any]]) -> Tuple[Optional[str], str]:
    if metric_id in ("score", "baseline_score"):
        mapped = {DIRECTION_ALIASES.get(str(dict_of(item.get("scoring")).get("direction")))
                  for item in selected}
        mapped.discard(None)
        if len(mapped) == 1:
            return mapped.pop(), "scoring.direction"
        if not mapped:
            return None, "评分定义没有可识别的方向"
        return None, "所选记录的评分方向不一致"
    if metric_id == "steps":
        return "low", "steps readout (lower is better)"
    spec = DEFAULT_METRICS.get(metric_id)
    if spec is None:
        return None, "未知指标"
    if spec.direction not in ("high", "low"):
        return None, "指标方向是 pass，只能作为约束"
    return spec.direction, "metric definition"


def _pareto_constraint_state(data: Dict[str, Any], snapshot: Dict[str, Any]) -> Tuple[str, List[str], str]:
    """确认已记录的硬约束，并给出同组比较使用的约束身份。"""
    experiment = dict_of(data.get("experiment"))
    conclusion = dict_of(data.get("conclusion"))
    constraints = dict_of(dict_of(conclusion.get("metrics")).get("constraints"))
    validation_input = dict_of(dict_of(experiment.get("validation")).get("input"))
    policy_hash = (text_of(snapshot.get("policy_hash"))
                   or text_of(validation_input.get("policy_sha256")))
    reasons: List[str] = []
    if not constraints:
        return "unknown", ["硬约束未记录"], policy_hash
    efficiency_reasons = {
        "efficiency_regressed", "no_efficiency_improvement", "elapsed_inconclusive",
    }

    def reasons_of(item: Dict[str, Any]) -> set:
        return {str(reason) for reason in (item.get("reasons") or [])}

    def summary(item: Dict[str, Any]) -> str:
        verdict = text_of(item.get("decision")) or "unknown"
        reasons_text = "、".join(sorted(reasons_of(item)))
        return verdict + ("（" + reasons_text + "）" if reasons_text else "")

    component = (text_of(experiment.get("target_component"))
                 or text_of(dict_of(data.get("proposal")).get("component")))
    required = BY_COMPONENT.get(component)
    required_name = required.name if required else None
    state = "passed"
    if required_name and required_name in constraints:
        item = dict_of(constraints.get(required_name))
        verdict = text_of(item.get("decision"))
        item_reasons = reasons_of(item)
        if verdict == "reject":
            if not (item_reasons and item_reasons.issubset(efficiency_reasons)):
                state = "failed"
                reasons.append("硬约束未通过：" + required_name + " " + summary(item))
        elif verdict == "accept":
            state = "passed"
        elif item_reasons.issubset(efficiency_reasons):
            state = "passed"
        else:
            state = "unknown"
            reasons.append("硬约束无法确认：" + required_name + " " + summary(item))
    else:
        failed_names = [name for name, item in constraints.items()
                        if text_of(dict_of(item).get("decision")) == "reject"
                        and not reasons_of(dict_of(item)).issubset(efficiency_reasons)]
        unknown_names = [name for name, item in constraints.items()
                         if text_of(dict_of(item).get("decision")) in ("insufficient", "unknown")
                         and not reasons_of(dict_of(item)).issubset(efficiency_reasons)]
        if failed_names:
            state = "failed"
            reasons.append("硬约束未通过：" + "、".join(
                name + " " + summary(dict_of(constraints[name])) for name in sorted(failed_names)))
        elif unknown_names:
            state = "unknown"
            reasons.append("硬约束无法确认：" + "、".join(
                name + " " + summary(dict_of(constraints[name])) for name in sorted(unknown_names)))
    identity = policy_hash or _stable(sorted(constraints))
    return state, reasons, identity


def _pareto_conditions(selected: List[Dict[str, Any]],
                       raws: List[Dict[str, Any]],
                       snapshots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for index, summary in enumerate(selected):
        data, snapshot = raws[index], snapshots[index]
        experiment = dict_of(data.get("experiment"))
        validation_input = dict_of(dict_of(experiment.get("validation")).get("input"))
        reasons: List[str] = []
        parts: Dict[str, Any] = {}
        if summary.get("phase") == "search":
            reasons.append("搜索记录不进入正式验证前沿")
        elif summary.get("phase") != "validation":
            reasons.append("不是正式验证记录")
        if summary.get("exploratory"):
            reasons.append("探索性验证不进入前沿")
        scoring = _scoring_key(summary.get("scoring"))
        if not scoring:
            reasons.append("评分定义未记录")
        parts["评分定义"] = scoring
        profile = summary.get("evalProfile") or ""
        if not profile:
            reasons.append("评测协议未记录")
        parts["评测协议"] = profile
        judge = summary.get("judgeSha256") or ""
        if not judge:
            reasons.append("判定文件摘要未记录")
        parts["判定文件摘要"] = judge
        target = summary.get("target") or ""
        if not target:
            reasons.append("目标对象未记录")
        parts["目标对象"] = target
        execution = summary.get("execution") or ""
        if not execution:
            reasons.append("执行方式未记录")
        parts["执行方式"] = execution
        parts["运行环境"] = text_of(validation_input.get("environment"))
        model = model_of(data)
        if not model.get("id"):
            reasons.append("模型未记录")
        parts["模型"] = model
        samples = sorted(summary.get("samples") or [])
        if not samples:
            reasons.append("样本集合为空")
        digests = summary.get("sampleDigests") or {}
        missing_digests = [sample for sample in samples if not digests.get(sample)]
        if missing_digests:
            reasons.append("样本内容摘要缺失：" + "、".join(missing_digests))
        parts["样本集合"] = samples
        parts["样本内容摘要"] = _stable({sample: digests.get(sample) for sample in samples})
        context_purposes = {
            text_of(item.get("id")): item.get("purpose")
            for item in (experiment.get("sample_context") or [])
            if isinstance(item, dict) and item.get("purpose")
        }
        purposes = (data.get("sample_purposes")
                    or dict_of(experiment.get("sample_purposes"))
                    or validation_input.get("sample_purposes")
                    or context_purposes)
        if purposes:
            values = (list(purposes.values()) if isinstance(purposes, dict)
                      else purposes if isinstance(purposes, list) else [purposes])
            if any(str(item) != "evaluation" for item in values):
                reasons.append("样本用途包含非 evaluation 记录")
            parts["样本用途"] = _stable(purposes)
        else:
            reasons.append("样本用途未记录")
            parts["样本用途"] = "未记录"
        base_rev = summary.get("baseRev") or ""
        if not base_rev:
            reasons.append("固定基线未记录")
        parts["固定基线"] = base_rev
        state, constraint_reasons, identity = _pareto_constraint_state(data, snapshot)
        reasons.extend(constraint_reasons)
        parts["约束快照"] = identity
        if summary.get("validationMetrics") is not None:
            parts["验证指标"] = _stable(summary.get("validationMetrics"))
        records.append({"index": index, "reasons": reasons, "parts": parts})
    return records


def build_pareto(rows: List[Dict[str, Any]], keys: List[str],
                 metrics: Optional[List[str]], source: Dict[str, Any],
                 base: Path) -> Dict[str, Any]:
    """跨实验质量/成本前沿：只分析可比的正式验证记录，不改变原判定。"""
    keys = [str(key) for key in keys if str(key).strip()]
    if not keys:
        raise ObservatoryArgs("pareto 至少需要一条实验记录")
    if len(set(keys)) != len(keys):
        raise ObservatoryArgs("pareto 需要不同的实验记录")
    if len(keys) > 20:
        raise ObservatoryArgs("pareto 最多支持 20 条记录")
    metric_ids = list(metrics) if metrics else list(DEFAULT_PARETO_METRICS)
    if len(metric_ids) != 2 or len(set(metric_ids)) != 2:
        raise ObservatoryArgs("pareto 需要两个不同的指标")
    for metric_id in metric_ids:
        if metric_id not in PARETO_METRIC_IDS:
            raise ObservatoryArgs("指标不支持作为 pareto 坐标：{}".format(metric_id))
    selected = [summarize_event(find_target(rows, key)) for key in keys]
    raws = [dict_of(find_target(rows, key).get("data")) for key in keys]
    snapshots = [_snapshot_for(base, selected[index], raws[index])
                 for index in range(len(selected))]
    conditions = _pareto_conditions(selected, raws, snapshots)
    directions: Dict[str, Optional[str]] = {metric_id: None for metric_id in metric_ids}
    direction_notes: Dict[str, str] = {metric_id: "" for metric_id in metric_ids}
    candidates: List[Dict[str, Any]] = []
    for index, item in enumerate(selected):
        row = conditions[index]
        reasons = list(row["reasons"])
        values: Dict[str, float] = {}
        for metric_id in metric_ids:
            direction, direction_note = _pareto_direction(metric_id, [item])
            if direction is None:
                reasons.append("{}：{}".format(metric_id, direction_note or "方向未知"))
                continue
            if metric_id in ("score", "baseline_score", "cost.tokens", "cost.calls",
                             "cost.ms", "paired.b", "paired.c", "paired.n"):
                value, _metric_source = _result_value(metric_id, raws[index], item)
            else:
                value, _metric_source = _strict_metric_value(raws[index], metric_id)
                if value is _INVALID_METRIC:
                    reasons.append("指标不是有效数值：{}".format(metric_id))
                    continue
                if value is _MISSING and metric_id == "steps":
                    usage = dict_of(dict_of(raws[index].get("usage")).get("values"))
                    candidate = usage.get("steps")
                    if isinstance(candidate, bool) or number_of(candidate) is None:
                        pass
                    else:
                        value = float(candidate)
            if value is _MISSING:
                reasons.append("指标未记录：{}".format(metric_id))
                continue
            if isinstance(value, bool) or number_of(value) is None:
                reasons.append("指标不是有效数值：{}".format(metric_id))
                continue
            number = float(value)
            if not math.isfinite(number):
                reasons.append("指标包含非有限数值：{}".format(metric_id))
                continue
            values[metric_id] = number
        candidates.append({"index": index, "summary": item, "raw": raws[index],
                           "reasons": reasons, "parts": row["parts"], "values": values})

    eligible = [item for item in candidates if not item["reasons"]]
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for item in eligible:
        groups.setdefault(_stable(item["parts"]), []).append(item)
    chosen_key = None
    if groups:
        chosen_key = min(groups, key=lambda key: (-len(groups[key]),
                                                  min(member["index"] for member in groups[key])))
    chosen = groups.get(chosen_key or "", [])
    chosen_ids = {item["index"] for item in chosen}
    for item in candidates:
        if not item["reasons"] and item["index"] not in chosen_ids:
            chosen_parts = chosen[0]["parts"] if chosen else {}
            diffs = [label for label in item["parts"]
                     if _stable(item["parts"][label]) != _stable(chosen_parts.get(label))]
            item["reasons"].append("与所选可比组不一致：" +
                                   ("、".join(diffs) if diffs else "条件不同"))
    direction_source = [item["summary"] for item in chosen] if chosen else selected
    for metric_id in metric_ids:
        direction, note = _pareto_direction(metric_id, direction_source)
        directions[metric_id] = direction
        direction_notes[metric_id] = note

    def dominates(left: Dict[str, Any], right: Dict[str, Any]) -> bool:
        strict = False
        for metric_id in metric_ids:
            direction = directions.get(metric_id)
            a, b = left["values"].get(metric_id), right["values"].get(metric_id)
            if a is None or b is None:
                return False
            if direction == "high":
                if a < b:
                    return False
                if a > b:
                    strict = True
            else:
                if a > b:
                    return False
                if a < b:
                    strict = True
        return strict

    for item in chosen:
        item["dominatedBy"] = [
            other["summary"]["eventId"] for other in chosen
            if other is not item and dominates(other, item)
        ]
    frontier_ids = [item["summary"]["eventId"] for item in chosen if not item["dominatedBy"]]
    points = [{
        "eventId": item["summary"]["eventId"],
        "experimentId": item["summary"]["experimentId"],
        "proposalId": item["summary"]["proposalId"],
        "title": item["summary"]["title"],
        "at": item["summary"]["at"],
        "phase": item["summary"]["phase"],
        "decision": item["summary"]["decision"],
        "values": [item["values"].get(metric_id) for metric_id in metric_ids],
        "metricValues": {metric_id: item["values"].get(metric_id) for metric_id in metric_ids},
        "frontier": not item["dominatedBy"],
        "dominatedBy": item["dominatedBy"],
    } for item in chosen]
    excluded = [{
        "eventId": item["summary"]["eventId"],
        "experimentId": item["summary"]["experimentId"],
        "title": item["summary"]["title"],
        "reasons": list(dict.fromkeys(item["reasons"])),
    } for item in candidates if item["reasons"]]
    record_rows = []
    for item in candidates:
        excluded_here = bool(item["reasons"])
        record_rows.append({
            "eventId": item["summary"]["eventId"],
            "experimentId": item["summary"]["experimentId"],
            "proposalId": item["summary"]["proposalId"],
            "title": item["summary"]["title"],
            "status": "excluded" if excluded_here else (
                "frontier" if not item.get("dominatedBy") else "dominated"),
            "reasons": list(dict.fromkeys(item["reasons"])),
        })
    metric_rows = [{
        "id": metric_id,
        "label": RESULT_METRIC_LABELS.get(metric_id, metric_id),
        "direction": directions.get(metric_id),
        "directionSource": direction_notes.get(metric_id, ""),
        "description": METRIC_GUIDE.get(metric_id, {}).get("what", ""),
    } for metric_id in metric_ids]
    return {
        "schema": "rsi-observatory-pareto-v1",
        "generatedAt": now_iso(),
        "source": source,
        "mode": "pareto",
        "metrics": metric_rows,
        "points": points,
        "frontier": frontier_ids,
        "excluded": excluded,
        "records": record_rows,
        "relations": [{"eventId": item["summary"]["eventId"],
                       "dominatedBy": item["dominatedBy"]} for item in chosen],
        "comparability": {
            "groupEventIds": [item["summary"]["eventId"] for item in chosen],
            "checks": [{
                "id": "pareto_inputs",
                "level": "info",
                "title": "只能在一个可比的正式验证组内计算",
                "detail": "搜索记录、探索性验证、缺关键条件或与其他记录不一致的记录不进入前沿。",
            }],
        },
        "selection": {
            "mode": "pareto",
            "ranking": False,
            "supported": bool(points),
            "reason": "前沿只描述当前观测值的非支配关系，不表示显著、accept 或可以交付。",
        },
        "metricGuide": METRIC_GUIDE,
        "notes": ["只使用记录里已有的两个数值指标；缺失、布尔、NaN 和无穷值不作坐标。",
                  "只比较正式验证记录；搜索记录与 exploratory=true 记录不进入前沿。",
                  "候选补丁和被研究的管线可以不同；评估协议、样本、模型、执行条件、固定基线与约束必须一致或明确记录。",
                  "前沿不改变原 Decision，也不计算统计显著性。"],
    }


def delivery_for(rows: List[Dict[str, Any]], proposal_id: str,
                 experiment_id: str) -> Optional[Dict[str, Any]]:
    """取最近一次 PR 关联快照；archive 事件只追加，刷新就是再写一条。"""
    found: List[Dict[str, Any]] = []
    for row in rows:
        if row.get("kind") != "archive":
            continue
        delivery = dict_of(dict_of(row.get("data")).get("delivery"))
        if not delivery:
            continue
        if proposal_id:
            # 验证记录按提案关联；archive 的 experiment_id 记的是来源搜索实验，
            # 与验证实验 id 不同，不能拿来过滤。
            if str(row.get("proposal_id") or "") != proposal_id:
                continue
        elif experiment_id:
            related = str(row.get("experiment_id") or "") in ("", experiment_id)
            related = related or delivery.get("source_experiment_id") == experiment_id
            if not related:
                continue
        snapshot = {key: delivery.get(key) for key in
                    ("repo", "number", "head_sha", "base_sha", "prepared_base_sha", "target_branch", "source_repo", "source_branch", "state", "validation_applicable", "match", "message", "proposal_ref", "fetched_at", "url",
                     "source_experiment_id", "source_run_id", "source_candidate_id")}
        snapshot["at"] = str(row.get("at") or "")
        found.append(snapshot)
    if not found:
        return None
    found.sort(key=lambda item: (str(item.get("at") or ""),
                                 str(item.get("fetched_at") or "")))
    return found[-1]


def _export_dataset(data: Dict[str, Any]) -> Dict[str, Any]:
    dataset = dict_of(data.get("dataset"))
    return {
        "roles": dict_of(dataset.get("roles")),
        "sampleDigests": dict_of(dataset.get("sample_digests")),
        "missing": [str(item) for item in (dataset.get("missing") or [])],
    }


def _diff_stats(artifact: Dict[str, Any]) -> Dict[str, Any]:
    stats = dict_of(artifact.get("stats"))
    return {
        "files": stats.get("files") if isinstance(stats.get("files"), int) else None,
        "additions": (stats.get("additions")
                      if isinstance(stats.get("additions"), int) else None),
        "deletions": (stats.get("deletions")
                      if isinstance(stats.get("deletions"), int) else None),
    }


def export_record(row: Dict[str, Any], include_diff: bool,
                  all_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按允许字段重建一条可发布记录；不复制事件原文，避免带出 workspace 与日志。"""
    summary = summarize_event(row)
    data = dict_of(row.get("data"))
    proposal = dict_of(data.get("proposal"))
    experiment = dict_of(data.get("experiment"))
    artifact = dict_of(proposal.get("artifact"))
    config = dict_of(data.get("config_snapshot"))
    diff = text_of(artifact.get("diff"))
    record = {
        "schema": EXPORT_SCHEMA,
        "eventId": summary["eventId"],
        "experimentId": summary["experimentId"],
        "proposalId": summary["proposalId"],
        "at": summary["at"],
        "phase": summary["phase"],
        "runId": summary["runId"],
        "title": summary["title"],
        "summary": (text_of(proposal.get("summary"))
                    or text_of(experiment.get("summary"))),
        "expected": text_of(proposal.get("expected")),
        "risk": text_of(proposal.get("risk")),
        "rollback": text_of(proposal.get("rollback")),
        "target": summary["target"],
        "component": summary["component"],
        "evalProfile": summary["evalProfile"],
        "decision": summary["decision"],
        "stopReason": summary["stopReason"],
        "scoring": summary["scoring"],
        "algorithm": summary["algorithm"],
        "model": summary["model"],
        "samples": summary["samples"],
        "dataset": _export_dataset(data),
        "config": {
            "policyHash": text_of(config.get("policy_hash")),
            "profile": text_of(config.get("profile")),
            "pipeline": text_of(config.get("pipeline")),
            "policy": config.get("policy") if isinstance(config.get("policy"), dict) else {},
        },
        "budget": summary["budget"],
        "usage": summary["usage"],
        "missing": summary["missing"],
        "randomSeed": summary["randomSeed"],
        "source": summary["source"],
        "scores": {"baseline": summary["baselineScore"],
                   "candidate": summary["candidateScore"],
                   "primary": summary["primaryScore"],
                   "paired": summary["paired"]},
        "perSample": {"baseline": summary["perSample"]["baseline"],
                      "candidate": summary["perSample"]["candidate"]},
        "candidates": [
            {key: item.get(key) for key in
             ("arm", "run_id", "candidate_id", "parent", "mean_score", "text_digest")}
            for item in summary["candidates"]
        ],
        "rounds": summary["rounds"],
        "delivery": delivery_for(all_rows, summary["proposalId"],
                                 summary["experimentId"]),
        "diff": {
            "sha256": text_of(experiment.get("diff_sha256")) or None,
            "baseRev": text_of(artifact.get("base_rev")) or None,
            "included": bool(include_diff),
            "stats": _diff_stats(artifact),
            "text": diff if include_diff and diff else None,
        },
    }
    _reject_local_paths(record, "record")
    return record


# 先去掉 URL，再找路径：http(s)://host/path 里的 /path 不算本机路径。
URL_PATTERN = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s\"'<>]+")
LOCAL_PATH_PATTERNS = (
    re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]"),       # C:\ 或 C:/，可以紧贴中文
    re.compile(r"\\\\[A-Za-z0-9_.-]+[\\/]"),          # \\server\share
    re.compile(r"//[A-Za-z0-9_.-]+[/\\]"),            # //server/share
    re.compile(r"^/"),                                # 整条值以 / 开头
    re.compile(r"(^|[^A-Za-z0-9_.-])/(?:[A-Za-z0-9_.-]+/)+"),  # 嵌在文本里的 /a/b/
    re.compile(r"(?i)(^|[^A-Za-z0-9_.-])/(home|tmp|root|users|srv|usr|private|"
               r"volumes|mnt|data|var|opt|etc|workspace)(?=/|[^A-Za-z0-9_.-]|$)"),
    re.compile(r"(?i)\.s2-replay[\\/]"),
    re.compile(r"(?i)%userprofile%|\$home\b|(^|[^A-Za-z0-9_.-])~[\\/]"),
)


def _local_path_match(text: str) -> bool:
    if "file://" in text.lower():
        return True
    stripped = URL_PATTERN.sub(" ", text)
    return any(pattern.search(stripped) for pattern in LOCAL_PATH_PATTERNS)


def _reject_local_paths(value: Any, where: str) -> None:
    """检查导出内容：字符串任意位置出现本机路径或运行目录就拒绝导出。"""
    if isinstance(value, str):
        if _local_path_match(value):
            raise ObservatoryConflict(
                "导出内容在 {} 处包含本机路径或运行目录；已拒绝导出。".format(where))
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _reject_local_paths(item, "{}[{}]".format(where, index))
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and _local_path_match(key):
                raise ObservatoryConflict(
                    "导出内容在 {} 的字段名处包含本机路径；已拒绝导出。".format(where))
            _reject_local_paths(item, "{}.{}".format(where, key))


def _safe_name(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return (cleaned or fallback)[:80]


def _read_manifest(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"schema": MANIFEST_SCHEMA, "records": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ObservatoryConflict(
            "已有 manifest 读不出来（{}）；拒绝覆盖，请人工处理。".format(exc))
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        raise ObservatoryConflict("已有 manifest 结构不对；拒绝覆盖，请人工处理。")
    return data


def _record_digest(record: Dict[str, Any]) -> str:
    """发布内容的摘要；PR 快照单独更新，不参与冲突判断。"""
    content = {key: value for key, value in record.items() if key != "delivery"}
    return sha256_text(json.dumps(content, ensure_ascii=False, sort_keys=True))


def export_records(rows: List[Dict[str, Any]], *, out: Path, actor: str,
                   include_diff: bool) -> Dict[str, Any]:
    """把记录的允许字段写到 ``<out>/<actor>/``，并合并 manifest。

    同一发布者、同一 (experimentId, runId) 的内容摘要必须一致：一致则视为重跑，
    PR 快照刷新后可以重导；其余字段不一致就报错，不覆盖已发布的记录。
    """
    actor = str(actor or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", actor) or actor in (".", ".."):
        raise ObservatoryArgs("--actor 只能是字母/数字/._- 组成的目录名")
    out = Path(out)
    manifest_path = out / "manifest.json"
    manifest = _read_manifest(manifest_path)
    ours: List[Dict[str, Any]] = []
    written: List[str] = []
    for record_event in experiment_rows(rows):
        record = export_record(record_event, include_diff, rows)
        digest = _record_digest(record)
        # 旧记录可能没有 run_id，同一实验 id 还被复用；此时用事件 id 作运行身份，
        # 让每条旧事件各自成文件，不因编号重复而无法导出。
        run_identity = record["runId"] or record["eventId"]
        identity = (record["experimentId"] or record["eventId"], run_identity)
        for existing in manifest["records"]:
            existing_identity = (existing.get("experimentId"),
                                 existing.get("runId") or existing.get("eventId")) \
                if isinstance(existing, dict) else None
            if (isinstance(existing, dict)
                    and existing.get("namespace") == actor
                    and existing_identity == identity
                    and existing.get("digest") != digest):
                raise ObservatoryConflict(
                    "{} 下已发布过 {}/{} 的另一份内容；不覆盖，请人工确认后再导出。".format(
                        actor, identity[0] or "(无实验 id)", identity[1] or "(无 run id)"))
        # 文件名带身份摘要：长 id 截断后仍不会落到同一个文件。
        name = "{}-{}.json".format(
            _safe_name("{}__{}".format(*identity), "record")[:64],
            sha256_text("{}__{}".format(*identity))[:8])
        relative = "{}/{}".format(actor, name)
        target = out / relative
        payload = json.dumps(record, ensure_ascii=False, indent=2,
                             sort_keys=True) + "\n"
        if target.exists():
            try:
                current = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ObservatoryConflict(
                    "{} 读不出来（{}）；不覆盖，请人工处理。".format(relative, exc))
            if not isinstance(current, dict) or _record_digest(current) != digest:
                raise ObservatoryConflict(
                    "{} 已存在且内容不同；不覆盖，请人工确认后再导出。".format(relative))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")
        written.append(relative)
        ours.append({
            "path": relative,
            "namespace": actor,
            "eventId": record["eventId"],
            "experimentId": record["experimentId"],
            "runId": record["runId"],
            "phase": record["phase"],
            "title": record["title"],
            "at": record["at"],
            "digest": digest,
            "exportedAt": now_iso(),
        })
    kept = [item for item in manifest["records"]
            if not (isinstance(item, dict) and item.get("namespace") == actor)]
    merged = {
        "schema": MANIFEST_SCHEMA,
        "generatedAt": now_iso(),
        "records": kept + ours,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2,
                                        sort_keys=True) + "\n", encoding="utf-8")
    return {"schema": MANIFEST_SCHEMA, "actor": actor, "manifest": str(manifest_path),
            "written": written, "records": len(ours)}


def command_list(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    rows = store.read()
    payload = build_list(rows, build_source(store))
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def command_detail(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    rows = store.read()
    payload = build_detail(rows, store, args.experiment, build_source(store))
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def command_proposals(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    payload = build_proposals(store.read(), build_source(store))
    from evolve.proposal_delivery import tracked_deliveries
    try:
        deliveries = tracked_deliveries(Path(args.root or Path.cwd()).resolve(), base)
        for proposal in payload["proposals"]:
            proposal["deliveries"] = [item for item in deliveries if item["proposalId"] == proposal["proposalId"]]
    except (ValueError, OSError, RuntimeError) as exc:
        payload["warnings"].append("PR 记录不可读：" + str(exc))
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def command_proposal(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    payload = build_proposal_detail(store.read(), store, args.proposal, build_source(store))
    from evolve.proposal_delivery import tracked_deliveries
    try:
        payload["deliveries"] = tracked_deliveries(Path(args.root or Path.cwd()).resolve(), base, args.proposal)
    except (ValueError, OSError, RuntimeError) as exc:
        payload["prWarning"] = "PR 记录不可读：" + str(exc)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def command_compare(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    rows = store.read()
    if getattr(args, "mode", "side-by-side") == "pareto":
        payload = build_pareto(rows, args.experiment, args.metric,
                               build_source(store), base)
    else:
        payload = build_compare(rows, args.experiment, build_source(store), base)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def command_export(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    rows = store.read()
    result = export_records(rows, out=Path(args.out), actor=args.actor,
                            include_diff=args.include_diff)
    print(json.dumps(result, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="实验台只读数据桥")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(target: argparse.ArgumentParser) -> None:
        target.add_argument("--root", default=None, help="检出根（默认当前目录；解析到主检出）")
        target.add_argument("--base", default=None, help="evolve 目录（跳过主检出解析，测试用）")
        target.add_argument("--json", action="store_true", help="输出 JSON（当前唯一格式）")

    listing = sub.add_parser("list", help="实验与提案索引")
    common(listing)
    listing.set_defaults(func=command_list)

    detail = sub.add_parser("detail", help="一条实验的明细与 history")
    common(detail)
    detail.add_argument("--experiment", required=True, help="事件 id（E-…）或实验 id（EX-…）")
    detail.set_defaults(func=command_detail)

    proposals = sub.add_parser("proposals", help="全部提案与记录的版本快照")
    common(proposals)
    proposals.set_defaults(func=command_proposals)

    proposal = sub.add_parser("proposal", help="一条提案的详情、版本与验证结果")
    common(proposal)
    proposal.add_argument("--proposal", required=True, help="提案 id（P-…）")
    proposal.set_defaults(func=command_proposal)

    compare = sub.add_parser("compare", help="并列比较两次实验的条件与读数")
    common(compare)
    compare.add_argument("--mode", choices=("side-by-side", "pareto"),
                         default="side-by-side",
                         help="side-by-side 并列两次实验；pareto 计算跨实验质量/成本前沿")
    compare.add_argument("--experiment", action="append", required=True,
                         help="事件 id 或实验 id；并列需要两个不同的记录，pareto 最多 20 条")
    compare.add_argument("--metric", action="append", default=None,
                         help="pareto 的两个指标 id；默认 score 与 cost.tokens")
    compare.set_defaults(func=command_compare)

    export = sub.add_parser("export", help="导出可发布的只读 JSON（按发布者命名空间）")
    common(export)
    export.add_argument("--out", required=True, help="导出根目录")
    export.add_argument("--actor", required=True, help="发布者命名空间（目录名）")
    export.add_argument("--include-diff", action="store_true",
                        help="把 Diff 文本一并导出（默认不含，人工确认后才加）")
    export.set_defaults(func=command_export)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except ObservatoryArgs as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 2
    except ObservatoryNotFound as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 4
    except ObservatoryConflict as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 5
    except Exception as exc:  # 读侧失败一律归到 3，stderr 保留原文
        print("error: {}: {}".format(type(exc).__name__, exc), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
