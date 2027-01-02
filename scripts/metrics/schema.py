"""事件词表、字段白名单与指标契约的唯一定义处。

脚本、校验与文档只对齐本模块；调整词表或字段时在这里改一处。
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import yaml

from . import REPO_ROOT

#: attribution_kind → 归因比的两个桶（执行错 vs 要改知识库）。
ATTRIBUTION_KIND_MAP = {
    "execution": "execution_error",
    "improvement": "case_error",
    "design": "case_error",
    "case_error": "case_error",
    "execution_error": "execution_error",
}

KNOWN_ACTIONS = {
    "triage", "load_index", "quickly_check", "load_full",
    "run_check", "hit", "miss", "tier3", "feedback", "reference_lookup",
    "triage_semantic", "source_analysis", "attribution", "resume",
    "procedure_follow",
    "report",
    "external_lookup",
}

KNOWN_PURPOSES = {"collect", "signature", "fix", "background", "procedure", "cross_domain"}

#: 反馈结果的三态与撤销占位（与 trace-status.yaml 的 report_results 对应）。
FEEDBACK_OUTCOMES = ("resolved", "not_resolved", "partial")
FEEDBACK_PENDING = "pending"
#: 会话终态（与 trace-status.yaml 的 transitions 对应）；比率只统计终态且非重复的会话。
TERMINAL_STATUSES = frozenset({"resolved", "escalated", "archived"})
#: 事件写入来源标识：面板回报与撤销。
SOURCE_PANEL = "panel"
SOURCE_PANEL_RETRACT = "panel-retract"

#: trace 来源（顶层 origin）：实时 /diagnose 的过程记录，或事后从多轮对话整理的记录。
#: 缺省与词表外的值一律按 diagnose 处理（保守方向：不放宽实时诊断的收尾门禁）。
KNOWN_ORIGINS = ("diagnose", "retrospective")
ORIGIN_DIAGNOSE = "diagnose"
ORIGIN_RETROSPECTIVE = "retrospective"


def normalize_origin(value) -> str:
    """origin 归一：只有明确写 retrospective 才认作事后整理，其余（含缺省、拼错、空串）按 diagnose。"""
    text = str(value or "").strip()
    return ORIGIN_RETROSPECTIVE if text == ORIGIN_RETROSPECTIVE else ORIGIN_DIAGNOSE


def parse_iso_date(value):
    """ISO 日期时间前 10 位 → date；解析不出返回 None（不猜）。"""
    text = str(value or "")[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None
KNOWN_OUTCOMES = {"hit", "miss", "skipped"}
KNOWN_VERIFY = {"hit", "miss", "skipped"}
KNOWN_EXTERNAL = {"on", "off"}
KNOWN_EXTERNAL_REASONS = {"probe-failed", "not-configured", "not-applicable", "not-needed"}
KNOWN_STOP_REASONS = {
    "resolved_confirmed", "halted_ask_user", "budget_exhausted",
    "escalated_tier3", "abandoned", "closed_by_user", "unknown",
}
KNOWN_KB_MERGE = {"ff-only", "none"}


def _load_external_capabilities():
    path = REPO_ROOT / "references" / "_types.yaml"
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return set()
    vals = doc.get("external_capabilities")
    return {str(v) for v in vals} if isinstance(vals, list) else set()


KNOWN_CAPABILITIES = _load_external_capabilities()


def normalize_framework(value) -> str:
    """框架名归一：大小写、下划线、前后空格不影响对账（词法错误不制造假阳性）。"""
    return str(value or "").strip().lower().replace("_", "-")


def _load_capability_frameworks(root=None) -> dict:
    """能力 → 该能力词条声明的适用框架（同源数据：references/tools/**）。"""
    base = Path(root) if root else REPO_ROOT
    tools = base / "references" / "tools"
    active, archived = {}, {}
    if not tools.exists():
        return {}
    for path in sorted(tools.rglob("*.yaml")):
        parts = path.relative_to(tools).parts
        if path.name.startswith("_") or any(
                part.startswith("_") and part != "_archive" for part in parts[:-1]):
            continue
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(doc, dict) or doc.get("status") not in ("active", "deprecated"):
            continue
        content = doc.get("content") if isinstance(doc.get("content"), dict) else {}
        cap = content.get("capability")
        applies = doc.get("applies_to") if isinstance(doc.get("applies_to"), dict) else {}
        frameworks = applies.get("frameworks")
        if not (isinstance(cap, str) and isinstance(frameworks, list) and frameworks):
            continue
        target = active if doc.get("status") == "active" else archived
        target.setdefault(cap, {normalize_framework(x) for x in frameworks if str(x).strip()})
    for cap, fws in archived.items():
        active.setdefault(cap, fws)
    return active


def _load_known_frameworks(root=None, capability_map=None) -> set:
    """已知框架值域：知识库的目录名（训练/推理两侧）+ 工具词条声明过的值。"""
    base = Path(root) if root else REPO_ROOT
    known = set()
    for side in ("training", "inference"):
        d = base / "knowledge" / side
        if d.is_dir():
            known |= {normalize_framework(x.name) for x in d.iterdir() if x.is_dir()}
    caps = CAPABILITY_FRAMEWORKS if capability_map is None else capability_map
    for fws in caps.values():
        known |= set(fws)
    return known


CAPABILITY_FRAMEWORKS = _load_capability_frameworks()
KNOWN_FRAMEWORKS = _load_known_frameworks(capability_map=CAPABILITY_FRAMEWORKS)

# ---------------------------------------------------------------- 现场报告字段白名单

SCHEMA = "ascend-sleuth-field/1"
DEPLOYMENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

LEGACY_RATIO_FIELDS = ("routed_accuracy", "misdiagnosis_rate", "trace_completeness")
LATER_RATIO_FIELDS = ("hit_rate", "resolution_rate")
RATIO_FIELDS = LEGACY_RATIO_FIELDS + LATER_RATIO_FIELDS
#: 旧版报告的必填计数与比率；其余字段是后加的，读取旧报告时按 0 / null 补齐。
LEGACY_COUNT_FIELDS = ("sessions_total", "tier2_hit")
#: 后加的计数。`retrospective_sessions` 是事后整理会话数（`origin: retrospective`）：
#: 这类会话不进任何比率分母，但要显式计数——靠打标记静默退出统计，没人察觉就少了会话。
#: 诊断侧读数里的同一个数叫 `retrospective_excluded`（live 快照契约里的既有字段名，
#: 改它要动 gates.yaml 与 timeline.yaml）；这里是现场报告这一族的 `sessions_*` 命名。
LATER_COUNT_FIELDS = ("sessions_in_progress", "sessions_duplicate", "unreported_hits",
                      "pending_hit_sessions", "retrospective_sessions")
COUNT_FIELDS = LEGACY_COUNT_FIELDS + LATER_COUNT_FIELDS
MAX_FIELDS = ("oldest_pending_days",)
MAP_COUNT_FIELDS = ("feedback_capture", "triage_miss_classes")
REQUIRED_FIELD_FIELDS = (LEGACY_COUNT_FIELDS + LEGACY_RATIO_FIELDS
                         + ("by_category_hit", "stop_reasons") + MAP_COUNT_FIELDS)
FIELD_FIELDS = (COUNT_FIELDS + MAX_FIELDS + RATIO_FIELDS
                + ("by_category_hit", "stop_reasons") + MAP_COUNT_FIELDS)
#: 诊断流程固定六步（trace_note 的 step 上限）；集中在这里，避免散落的 6。
MAX_DIAGNOSIS_STEP = 6
FEEDBACK_KEYS = ("resolved", "not_resolved", "partial")
MISS_KEYS = ("lexical_gap", "semantic_path", "routed_unrecorded", "no_triage_event")
SOURCE_KEYS = ("deployment", "mode", "generated_at", "metrics", "sources", "notes", "skipped_traces",
               "skipped_entry_rows", "entries", "references")
CASE_REVIEW_KEYS = ("selected", "loaded", "resolved", "misdiagnosed", "case_error",
                    "execution_error", "unattributed", "attribution_conflict")
REF_REVIEW_KEYS = ("lookups", "hit", "miss", "skipped", "fix_basis")

# ---------------------------------------------------------------- live 快照指标契约

#: 指标强度档的合法取值：metrics/gates.yaml 的 metric_strength 名册只允许这四档，
#: 期文件里出现的每个指标都必须在名册里声明「这个数怎么来的」（取自设计文档 3.6）。
STRENGTH_VALUES = ("确定性", "代理", "自报", "人工")

# live 快照字段白名单（防字段漂移：字段名漂移 = 跨期不可比，W28/W35 的教训）。
# ——来源一：trace_metrics.py --emit-yaml（诊断侧，单一实现）
# ——来源二：metrics_snapshot.py 组装的结构侧与内容流程侧（2026-09-10 起）
#   结构侧也进 live：容量格子/case 数/reference 数是最该看趋势的治理指标，原先只能
#   出现在 kind=replay 的快照里，按"只有 live 参与趋势"的规则等于没有趋势通道。
#   允许字段缺失（诚实退化：无数据如实不写），不允许白名单外字段。
LIVE_FIELDS = frozenset({
    # 诊断侧（trace_metrics.py）
    "sessions_total", "retrospective_excluded", "sessions_in_progress", "sessions_duplicate",
    "tier2_hit", "unreported_hits", "pending_hit_sessions", "oldest_pending_days",
    "routed_accuracy", "misdiagnosis_rate", "hit_rate", "resolution_rate",
    "by_category_hit", "attribution_ratio", "confidence_distribution",
    "feedback_capture", "trace_completeness", "vocab_compliance", "tier3",
    "reference", "reference_detail",
    # 触发三态与消费点分布（trace_metrics.py）：三态不进快照时「没查」与「查了没命中」同形；
    # 消费点分布不进快照时，「未命中单有没有读背景」这类流程改动的效果没有周期读端。
    "reference_outcomes", "reference_purposes",
    # 跨面读取（trace_metrics.py，ADR 0015）：链接被用上的 session 数、根因跨面但无链接的 session 数。
    "cross_domain_sessions", "cross_domain_unlinked",
    "triage_miss_classes", "triage_miss_sessions",
    # 零执行评估所需的记录（trace_metrics.py，EV-2026-168）：停止原因分布、未记录数、
    # 同批并发标记与候选全集的事件计数、字段违规。
    "stop_reasons", "stop_reason_unrecorded",
    "parallel_group_events", "considered_candidates_events", "trace_record_violations",
    "trace_record_violations_total",
    # 外部查证（trace_metrics.py，可选插件能力）：工具在不在、按 capability 的调用次数与违规。
    "external_evidence", "external_lookups",
    "external_record_violations", "external_record_violations_total",
    # 结构侧（metrics_snapshot.py ← build_index 头注 / verify_references）
    "case_total", "reference_total", "capacity_by_ns",
    # 内容流程侧（metrics_snapshot.py ← tail_exec_log 聚合）
    "content_flow_runs", "evolve_check_runs", "evolve_check_no_signal",
})

# 诊断侧字段：2026-12-19 起（#846 单一读源落地）live 期不再收——诊断指标统一走
# metrics/field.yaml（ADR-0013 的 2026-12 修订），timeline.d 的 live 期只保留结构侧
# 与内容流程侧。历史 live 期保留原诊断字段（append-only，不追溯清理）。
# 刻意逐个列出而不是「LIVE_FIELDS 减去结构侧」：以后往 LIVE_FIELDS 加新的诊断字段时，
# 不在这里声明就会在新期被拦下，逼着分类，而不是默认放行。
LIVE_DIAG_SIDE_FIELDS = frozenset({
    "sessions_total", "retrospective_excluded", "sessions_in_progress", "sessions_duplicate",
    "tier2_hit", "unreported_hits", "pending_hit_sessions", "oldest_pending_days",
    "routed_accuracy", "misdiagnosis_rate", "hit_rate", "resolution_rate",
    "by_category_hit", "attribution_ratio", "confidence_distribution",
    "feedback_capture", "trace_completeness", "vocab_compliance", "tier3",
    "reference", "reference_detail", "reference_outcomes", "reference_purposes",
    "cross_domain_sessions", "cross_domain_unlinked",
    "triage_miss_classes", "triage_miss_sessions",
    "stop_reasons", "stop_reason_unrecorded",
    "parallel_group_events", "considered_candidates_events",
    "trace_record_violations", "trace_record_violations_total",
    "external_evidence", "external_lookups",
    "external_record_violations", "external_record_violations_total",
})

#: 新 live 期禁写诊断侧字段的日子（与 trace_transition.GATE_EFFECTIVE_SINCE 同源：#846 合入日）。
LIVE_DIAG_SIDE_CUTOVER = date(2026, 12, 19)
