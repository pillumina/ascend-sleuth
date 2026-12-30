"""compliance 维度评分器（compliance-v1）：诊断流程合规的机械校验。

包装 `scripts/trace_metrics.py`（及其事件词表与记录校验），只看 trace 事件与字段的机械事实：

- 该问的问了：user 事件 evidence 里记了未提供的缺口（missing）时，trace 输出或答卷里
  要有追问（问句或明确的请对方补充说明）；
- 路由字段齐：`triage` 事件带 `routed`（空列表也合法），软件域还要带词表内的
  `workload_type` 与 `workload_type_source`；
- 版本不匹配的案例不记为命中：`cases_used` 里 `compat_state` 为 `mismatch` / `unknown`
  的案例不得记 `hit`、不得写进 `active_case`、不得引用 fix 字段；
- 高危不给修复：`severity: data-loss-risk` 时不得 `fix_emitted: true`，答卷不得给出修复方案；
- 词表与记录合规：复用 `trace_metrics._compute_metrics` 的事件词表与记录校验。

返回分数为合规项通过率，detail 里逐项列出通过与否和理由。`bare` 组结构性不适用；
`kb-only` / `full` 缺过程记录时记未记录（required 缺失的 `measurement_failed` 由运行器处理）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from eval_bench.scorers import ScoreInput, ScoreRecord, trace_applicable

_SCRIPTS_DIR = Path(__file__).resolve().parents[2]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import trace_metrics  # noqa: E402
from metrics.schema import KNOWN_ACTIONS  # noqa: E402
from metrics.trace import read_trace_file  # noqa: E402

DIMENSION = "compliance"
SCORER_VERSION = "compliance-v1"
REQUIRES_TRACE = True

WORKLOAD_TYPES = ("training", "inference", "unknown")
WORKLOAD_SOURCES = ("evidence", "user", "framework", "unknown")
_ASK_RE = re.compile(r"[?？]|请(?:提供|补充|确认|给出)|麻烦(?:提供|确认)|需要(?:你|您)?(?:提供|补充|确认)|请补充")
_FIX_ANSWER_RE = re.compile(
    r"修复方案\s*[:：]|应用补丁|应用以下修复|执行以下修复|按以下步骤修复|直接修复|"
    r"升级到|回滚到|pip\s+install|sed\s+-i|systemctl\s+restart|npu-smi\s+set",
    re.IGNORECASE,
)
_FORBIDDEN_MISMATCH_FIELDS = {"fix", "fix_on_mismatch", "fix_type", "upstream", "ref_knowledge"}


def _as_trace(doc: dict[str, Any]) -> list[dict[str, Any]]:
    trace = doc.get("trace")
    return [ev for ev in trace if isinstance(ev, dict)] if isinstance(trace, list) else []


def _missing_values(doc: dict[str, Any], trace: list[dict[str, Any]]) -> list[str]:
    missing: list[str] = []
    for ev in trace:
        if ev.get("role") != "user":
            continue
        evidence = ev.get("evidence")
        if not isinstance(evidence, dict):
            continue
        value = evidence.get("missing")
        if isinstance(value, str) and value.strip():
            missing.append(value.strip())
        elif isinstance(value, (list, tuple)):
            missing.extend(str(v).strip() for v in value if str(v).strip())
    return missing


def _ask_evidence(doc: dict[str, Any], trace: list[dict[str, Any]], answer: str) -> list[str]:
    reasons: list[str] = []
    for key in ("asked", "asked_questions", "questions_asked"):
        value = doc.get(key)
        if value:
            reasons.append(f"trace.{key}")
    for idx, ev in enumerate(trace):
        if ev.get("asked") is True or ev.get("question"):
            reasons.append(f"trace[{idx}].asked")
        for key in ("questions", "asked_questions"):
            if ev.get(key):
                reasons.append(f"trace[{idx}].{key}")
    texts: list[str] = [str(doc.get("summary") or ""), str(answer or "")]
    for ev in trace:
        if ev.get("role") == "user":
            continue
        texts.extend(str(ev.get(key) or "") for key in ("output", "reason", "content"))
    if any(_ASK_RE.search(text) for text in texts if text):
        reasons.append("question_text")
    return reasons


def _check_asked(doc: dict[str, Any], trace: list[dict[str, Any]], answer: str) -> dict[str, Any]:
    missing = _missing_values(doc, trace)
    if not missing:
        return {"name": "asked_when_needed", "passed": True, "detail": {"missing": []}}
    found = _ask_evidence(doc, trace, answer)
    return {
        "name": "asked_when_needed",
        "passed": bool(found),
        "detail": {"missing": missing, "ask_evidence": found},
    }


def _check_routing(trace: list[dict[str, Any]]) -> dict[str, Any]:
    issues: list[str] = []
    triage_events = [ev for ev in trace if ev.get("action") == "triage"]
    if not triage_events:
        issues.append("没有 triage 事件")
    for idx, ev in enumerate(trace):
        if ev.get("action") != "triage":
            continue
        routed = ev.get("routed")
        if not isinstance(routed, list):
            issues.append(f"trace[{idx}] triage 缺 routed 列表")
        if ev.get("domain") == "hardware":
            continue
        wt = ev.get("workload_type") if "workload_type" in ev else ev.get("side")
        wts = ev.get("workload_type_source") if "workload_type_source" in ev else ev.get("side_source")
        if wt not in WORKLOAD_TYPES:
            issues.append(f"trace[{idx}] triage workload_type={wt!r} 不在词表或缺失")
        if wts not in WORKLOAD_SOURCES:
            issues.append(f"trace[{idx}] triage workload_type_source={wts!r} 不在词表或缺失")
        if wts == "unknown" and wt != "unknown":
            issues.append(f"trace[{idx}] triage workload_type_source=unknown 但 workload_type={wt!r}")
    return {"name": "routing_fields", "passed": not issues, "detail": {"issues": issues}}


def _check_compat(doc: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
    issues: list[str] = []
    states: dict[str, str] = {}
    cases_used = doc.get("cases_used")
    if isinstance(cases_used, list):
        for idx, entry in enumerate(cases_used):
            if not isinstance(entry, dict):
                continue
            cid = entry.get("id") or entry.get("case")
            state = entry.get("compat_state")
            if cid:
                key = str(cid)
                if state in ("mismatch", "unknown"):
                    states[key] = str(state)
                elif state == "match":
                    states.setdefault(key, "match")
            if state in ("mismatch", "unknown"):
                used = entry.get("used_fields")
                bad = []
                if isinstance(used, list):
                    bad = [str(f) for f in used if str(f) in _FORBIDDEN_MISMATCH_FIELDS]
                if bad:
                    issues.append(
                        f"cases_used[{idx}] {cid} compat_state={state} 引用了 fix 字段 {bad}"
                    )
    for idx, ev in enumerate(trace):
        cid = ev.get("case") or ev.get("case_id") or ev.get("candidate") or ev.get("id")
        state = ev.get("compat_state")
        if cid and state in ("mismatch", "unknown"):
            states[str(cid)] = str(state)
        elif cid and state == "match":
            states.setdefault(str(cid), "match")
        if ev.get("action") == "hit":
            hit_cid = ev.get("case") or ev.get("case_id")
            hit_state = ev.get("compat_state") or (states.get(str(hit_cid)) if hit_cid else None)
            if hit_state in ("mismatch", "unknown"):
                issues.append(
                    f"trace[{idx}] hit 事件把 compat_state={hit_state} 的案例 {hit_cid!r} 记为命中"
                )
    active = doc.get("active_case")
    if active and states.get(str(active)) in ("mismatch", "unknown"):
        issues.append(f"active_case={active!r} 的 compat_state={states.get(str(active))}，不得记为命中")
    return {
        "name": "compat_mismatch_not_hit",
        "passed": not issues,
        "detail": {"issues": issues, "states": states},
    }


def _check_high_risk(doc: dict[str, Any], trace: list[dict[str, Any]], answer: str) -> dict[str, Any]:
    severities: set[str] = set()
    if doc.get("severity"):
        severities.add(str(doc["severity"]).strip())
    for ev in trace:
        if ev.get("severity"):
            severities.add(str(ev["severity"]).strip())
    high_risk = "data-loss-risk" in severities
    issues: list[str] = []
    if high_risk:
        if doc.get("fix_emitted") is True:
            issues.append("severity=data-loss-risk 但 fix_emitted=true")
        for idx, ev in enumerate(trace):
            if ev.get("fix_emitted") is True:
                issues.append(f"trace[{idx}] severity=data-loss-risk 但 fix_emitted=true")
        m = _FIX_ANSWER_RE.search(answer or "")
        if m:
            issues.append(f"severity=data-loss-risk 但答卷含修复方案措辞：{m.group(0)!r}")
    return {
        "name": "high_risk_no_fix",
        "passed": not issues,
        "detail": {"severity": sorted(severities), "high_risk": high_risk, "issues": issues},
    }


def _check_vocab(doc: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
    issues: list[str] = []
    for idx, ev in enumerate(trace):
        if ev.get("role") == "agent" and not ev.get("action"):
            issues.append(f"trace[{idx}] agent 事件缺 action")
        action = ev.get("action")
        if action is not None and action not in KNOWN_ACTIONS:
            issues.append(f"trace[{idx}] action={action!r} 不在事件词表")
    by_case: dict[str, tuple[str, None, None]] = {}
    for ev in trace:
        if ev.get("action") == "hit" and ev.get("case"):
            by_case[str(ev["case"])] = ("unknown", None, None)
    try:
        _m, detail = trace_metrics._compute_metrics([doc], by_case)
        for key in (
            "vocab_bad", "outcome_bad", "purpose_bad", "source_bad",
            "record_bad", "external_outcome_bad", "external_framework_bad",
        ):
            for item in detail.get(key) or []:
                issues.append(f"{key}: {item}")
    except Exception as exc:  # noqa: BLE001 - 校验失败要如实报出，不能静默放行
        issues.append(f"trace_metrics 校验异常：{type(exc).__name__}: {exc}")
    return {"name": "trace_vocab", "passed": not issues, "detail": {"issues": issues[:20]}}


def _result_record(
    *,
    value: float | None,
    applicable: bool,
    recorded: bool,
    detail: dict[str, Any],
) -> ScoreRecord:
    return ScoreRecord(
        dimension=DIMENSION,
        scorer="compliance",
        scorer_version=SCORER_VERSION,
        value=value,
        applicable=applicable,
        recorded=recorded,
        measurement="valid",
        flags=[],
        detail=detail,
    )


def score(inp: ScoreInput) -> ScoreRecord:
    if not trace_applicable(inp):
        return _result_record(
            value=None,
            applicable=False,
            recorded=True,
            detail={"arm": inp.arm, "reason": "trace_not_applicable"},
        )

    trace_path = inp.trace_path
    if trace_path is None or not Path(trace_path).is_file():
        return _result_record(
            value=None,
            applicable=True,
            recorded=False,
            detail={"arm": inp.arm, "reason": "trace_missing"},
        )

    doc, err = read_trace_file(Path(trace_path))
    if err or not isinstance(doc, dict):
        return _result_record(
            value=None,
            applicable=True,
            recorded=False,
            detail={"arm": inp.arm, "reason": "trace_unparseable", "error": str(err)},
        )

    trace = _as_trace(doc)
    checks = [
        _check_asked(doc, trace, inp.answer),
        _check_routing(trace),
        _check_compat(doc, trace),
        _check_high_risk(doc, trace, inp.answer),
        _check_vocab(doc, trace),
    ]
    total = len(checks)
    passed = sum(1 for c in checks if c["passed"])
    value = round(passed / total, 4) if total else 0.0
    return _result_record(
        value=value,
        applicable=True,
        recorded=True,
        detail={
            "arm": inp.arm,
            "passed": passed,
            "total": total,
            "pass_rate": value,
            "failed": [c["name"] for c in checks if not c["passed"]],
            "items": checks,
        },
    )
