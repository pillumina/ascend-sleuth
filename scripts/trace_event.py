#!/usr/bin/env python3
"""trace_event.py —— 诊断进行中的 trace 事件与运行期顶层字段写入口

三个入口各管一段，互不覆盖：
- ``trace_begin.py`` 建单：顶层 header 与派生字段；
- ``trace_event.py``（本脚本）诊断进行中往 ``trace[]`` 追加事件、更新运行期顶层字段；
- ``trace_transition.py`` 终态流转、现场回报、复核、三段时间线修订、候选状态。

为什么单独一个脚本：诊断运行期的 15 个动作此前只能手写 YAML，枚举与必填当场没人查，
写错要到 ``verify_trace_status.py --all`` 才发现。这里把词表（``scripts/metrics/schema.py``、
``references/_types.yaml``）与每个动作的必填 / 选填做成一张表：``append`` 的校验与 ``schema``
的输出共用同一张表，改规则只改一处。写错参数立即报错并给出合法取值，**不写盘**。

用法：

  python3 scripts/trace_event.py append <sid> --action <动作> [--output <给用户看的结论>]
      [--reason <决策依据>] [--fields-json '<json>' | --fields-file <路径>] [--step N]
      [--root .] [--traces <目录>] [--json]
  python3 scripts/trace_event.py set <sid> [--cases-used <id:state:字段+字段,…>] [--active-case <id>]
      [--exclude-case <id[:理由]>] [--workload-type …] [--workload-type-source …]
      [--external-evidence on|off] [--report-file <文件名>] [--last-action <文本>]
      [--add-candidate-json '<json>'] [--set-json '<json>' | --set-file <路径>]
      [--root .] [--traces <目录>] [--json]
  python3 scripts/trace_event.py schema [<动作>] [--json]

``append`` 自动填事件级 ``ts``（epoch 毫秒）与顶层 ``updated_at``；``report`` 事件同步顶层
``report_file``，``hit`` 事件把命中的 case 以 ``compat_state: match`` 并进 ``cases_used`` 并写
``active_case``。``set`` 只收运行期顶层字段；状态 / 回报 / 复核 / 修订 / 沉淀状态这些轴与
三段时间线内容字段归 ``trace_transition.py``，这里给了就拒绝并指路。

退出码：0 成功；2 参数 / 枚举 / 必填不合法（E_SCHEMA，不写盘）；4 写入后校验失败，已回滚（E_IO）；
5 文件操作被系统拒绝（E_PERM）；6 trace 不存在（E_NOT_FOUND）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli import main_entry  # noqa: E402
from _trace_content import to_jsonable  # noqa: E402
from _trace_state import REAL_CASE  # noqa: E402
from _yaml import load_text  # noqa: E402
from exec_log_path import log_lock, resolve_traces  # noqa: E402
from metrics.schema import (  # noqa: E402
    KNOWN_ACTIONS, KNOWN_CAPABILITIES, KNOWN_EXTERNAL, KNOWN_EXTERNAL_REASONS,
    KNOWN_OUTCOMES, KNOWN_PURPOSES, KNOWN_VERIFY, MAX_DIAGNOSIS_STEP,
)
from trace_transition import (  # noqa: E402
    CODE_EXIT, Fail, _append_trace_event, list_block, now_iso, offload_session_lock,
    put_block, scalar_block,
)

# ── 词表：仓库级枚举从 metrics.schema 取；动作专属枚举只在本表定义一次 ──────────────
WORKLOAD_TYPES = ("training", "inference", "unknown")
WORKLOAD_TYPE_SOURCES = ("evidence", "user", "framework", "unknown")
CATEGORIES = ("interrupt", "precision", "performance")
DOMAINS = ("hardware", "software")
DOMAIN_SOURCES = ("signature", "user", "corrected", "fallback")
LAYERS = ("chip", "board", "server", "link", "power", "cluster")
COMPAT_STATES = ("match", "mismatch", "unknown")
CHECK_RESULTS = ("pass", "fail", "conflict")
ATTRIBUTION_VERDICTS = ("case_error", "execution_error")
ATTRIBUTION_SCOPES = ("procedure", "entry_action", "fix_basis")
CANDIDATE_KINDS = ("case", "reference", "triage")
CANDIDATE_SKILLS = ("to-postmortem", "to-reference", "knowledge-groom")
#: 候选状态里 `produced` 与 `ref_id` 由 trace_transition.py --field candidate 回写，这里只收两档。
CANDIDATE_STATUSES = ("drafted", "proposed")
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2}|Z)$")

#: feedback 事件由现场回报写入口（trace_transition.py --field report）产生，不在这里追加。
UNMANAGED_ACTIONS = {"feedback": "feedback 事件由现场回报写入口产生：python3 scripts/trace_transition.py <sid> --field report"}
MANAGED_ACTIONS = tuple(a for a in sorted(KNOWN_ACTIONS) if a not in UNMANAGED_ACTIONS)

TT = "python3 scripts/trace_transition.py <sid>"
#: trace_transition.py 独占的顶层轴与 --field content 管的内容字段：set 给了就拒，并指路。
AXIS_FIELDS = {
    "status": f"收尾走 {TT} --to <状态> …",
    "ending": f"收尾走 {TT} --to … --kind <收尾方式>",
    "transitions": f"由 {TT} 自动追加，不手写",
    "reports": f"现场回报走 {TT} --field report",
    "reviews": f"报告复核走 {TT} --field review",
    "revisions": f"由 {TT} --field content 与状态转移自动追加，不手写",
    "sedimented": f"沉淀状态走 {TT} --field sedimented --state …",
    "sediment_history": f"由 {TT} --field sedimented 自动追加，不手写",
    "feedback": f"现场回报走 {TT} --field report（feedback.outcome 由它写）",
    "feedback_pending_since": f"现场回报走 {TT} --field report（给出 fix 时挂 pending）",
    "summary": f"摘要走 {TT} --field content --content-file <json>（或 --to … --summary）",
    "severity": f"收尾时 {TT} --to … --severity …",
    "fix_emitted": f"收尾时 {TT} --to … --fix-emitted true|false",
    "stop_reason": f"收尾时 {TT} --to … --stop-reason …",
    "resolved_at": f"由 {TT} 收尾时写",
    "incident_env": f"内容字段走 {TT} --field content --content-file <json>",
    "incident_timeline": f"内容字段走 {TT} --field content --content-file <json>",
    "failure_process": f"内容字段走 {TT} --field content --content-file <json>",
    "upstream_timeline": f"内容字段走 {TT} --field content --content-file <json>",
    "trace": "事件用 trace_event.py append 追加，不作为顶层字段写",
}
#: 建单时由 trace_begin.py 写定、之后不改的派生字段（与 trace_usage.py 管的 tokens）。
BEGIN_ONLY_FIELDS = {
    "session_id": "由 trace_begin.py 建单时写定",
    "origin": "由 trace_begin.py --origin 建单时写定，之后不改",
    "harness_session": "由 trace_begin.py 建单时写；漏了用 link_harness_sessions.py 补",
    "model": "由 trace_begin.py 从 DSH 会话记录写",
    "tokens_start": "由 trace_begin.py 写",
    "created_at": "由 trace_begin.py 写",
    "tokens": "收尾用 python3 scripts/trace_usage.py --trace <trace> --tokens <本次总数> 写",
} | {k: "由 trace_begin.py 建单时写定（知识基线）" for k in
     ("kb_rev", "kb_rev_dirty", "kb_remote", "kb_remote_rev", "kb_behind", "kb_sync",
      "kb_sync_reason", "kb_merge")}
#: 事件里由脚本自动填的字段（--fields-json 里给了就拒）。
AUTO_EVENT_FIELDS = {
    "ts": "事件级 ts（epoch 毫秒）由脚本自动填，不从 --fields-json 收",
    "role": "role 由脚本自动填 agent，不从 --fields-json 收",
    "step": "step 用 --step 给；不给时取顶层 current_step",
    "action": "action 用 --action 给，不从 --fields-json 收",
    "output": "output 用 --output 给，不从 --fields-json 收",
}


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value) -> str:
    return str(value or "").strip()


def _is_list_of_str(value) -> bool:
    return isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value)


def _is_real_case(value) -> bool:
    """真实 case id 形态（`VLLM-ASC-1`）；占位串、带注释的说明文字都不算。"""
    return isinstance(value, str) and bool(REAL_CASE.match(value.strip()))


def _values(values) -> tuple:
    """词表是 set 时按字典序输出：报错与 schema 的合法取值顺序稳定，便于对照。"""
    return tuple(sorted(values)) if isinstance(values, (set, frozenset)) else tuple(values)


def _report_file_ok(value) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "/" not in value and "\\" not in value


def _same(a, b) -> bool:
    return to_jsonable(a) == to_jsonable(b)


# ── 动作规则表：append 校验与 schema 输出的唯一来源 ────────────────────────────────
@dataclass(frozen=True)
class Rule:
    summary: str
    required: tuple = ()
    optional: tuple = ()
    enums: dict = field(default_factory=dict)
    check: object = None   # (event) -> list[str]，跨字段的联动规则


def _check_parallel_group(event):
    pg = event.get("parallel_group")
    if pg is not None and not (isinstance(pg, str) and pg.strip()):
        return ["parallel_group 应是非空字符串（同一次并行展开共用一个短名）"]
    return []


def _check_triage(event):
    errs = []
    routed = event.get("routed")
    if not isinstance(routed, list) or not all(isinstance(x, str) for x in routed):
        errs.append("routed 应是 namespace 列表（没命中任何分支写 []，不省略）")
    if event.get("domain") == "hardware" and not _text(event.get("layer")):
        errs.append("domain=hardware 时事件要带 layer（chip / board / server / link / power / cluster）")
    return errs + _check_parallel_group(event)


def _check_case_field(name):
    def check(event):
        cid = event.get("case")
        if not _is_real_case(cid):
            return [f"{name} 的 case 只写真实 case id（收到 {cid!r}）；上游 / 跨队的说明写进 output，不写进 case"]
        return [] + _check_parallel_group(event)
    return check


def _check_candidates_subset(event):
    full, considered = event.get("candidates"), event.get("considered_candidates")
    if not _is_list_of_str(full):
        return ["candidates 应是 case id 列表"]
    errs = []
    if considered is not None:
        if not _is_list_of_str(considered):
            errs.append("considered_candidates 应是 case id 列表")
        else:
            lack = [c for c in full if c not in considered]
            if lack:
                errs.append(f"取全文的候选要都在 considered_candidates 里，缺：{'、'.join(lack)}")
    return errs + _check_parallel_group(event)


def _check_load_index(event):
    if not _is_list_of_str(event.get("namespaces")):
        return ["namespaces 应是 namespace 列表"]
    if not _is_int(event.get("n_cases")) or event["n_cases"] < 0:
        return ["n_cases 应是非负整数"]
    if event.get("considered_candidates") is not None and not _is_list_of_str(event["considered_candidates"]):
        return ["considered_candidates 应是 case id 列表"]
    return _check_parallel_group(event)


def _check_reference_lookup(event):
    if event.get("outcome") == "skipped" and not _text(event.get("reason")):
        return ["outcome=skipped 表示没有查，reason 必写为什么"]
    if event.get("ref_id") is not None and not isinstance(event["ref_id"], str):
        return ["ref_id 写词条 id 字符串，没有就写 null"]
    return _check_parallel_group(event)


def _check_source_analysis(event):
    errs = []
    if not isinstance(event.get("tool_calls"), list) or not all(isinstance(x, str) for x in event["tool_calls"]):
        errs.append("tool_calls 应是字符串列表（[<工具/命令>: <拿到什么 / 失败原因>]）")
    verify = event.get("verify")
    if verify == "skipped":
        if not _text(event.get("reason")):
            errs.append("verify=skipped 时 reason 必写为什么没取源码")
    elif verify in ("hit", "miss"):
        missing = [k for k in ("repo", "ref", "fetch_exit")
                   if event.get(k) is None or str(event.get(k)).strip() == ""]
        if missing:
            errs.append(f"取过源码（verify={verify}）要带 {'、'.join(missing)}")
    if "fetch_exit" in event and not _is_int(event["fetch_exit"]):
        errs.append("fetch_exit 应是 src_fetch.py 的退出码整数")
    return errs + _check_parallel_group(event)


def _check_external_lookup(event):
    errs = []
    outcome = event.get("outcome")
    if outcome in ("miss", "skipped") and not _text(event.get("reason")):
        errs.append(f"external_lookup 的 outcome={outcome} 要写 reason")
    if outcome == "skipped" and event.get("reason") not in KNOWN_EXTERNAL_REASONS:
        errs.append(f"skipped 的 reason 取 {' | '.join(_values(KNOWN_EXTERNAL_REASONS))}（收到 {event.get('reason')!r}）")
    return errs + _check_parallel_group(event)


def _check_report(event):
    if not _report_file_ok(event.get("report_file")):
        return ["report_file 只写文件名（与 trace 同目录、同名不同后缀），不带 traces/ 前缀或绝对路径"]
    n = event.get("sediment_candidates")
    if n is not None and (not _is_int(n) or n < 0):
        return ["sediment_candidates 应是候选条数（非负整数）"]
    return []


def _check_procedure_follow(event):
    steps = event.get("steps_executed")
    if steps is not None and (not isinstance(steps, list) or not all(_is_int(x) for x in steps)):
        return ["steps_executed 应是实际走完的 step 序号列表"]
    return _check_parallel_group(event)


def _check_attribution(event):
    if not _text(event.get("component")):
        return ["component 写 reference:<ref_id> / entry:<id> / case:<id> 这类组件标识"]
    if "case" in event and event["case"] is not None and not _is_real_case(event["case"]):
        return [f"case 只写真实 case id（收到 {event['case']!r}）"]
    return []


def _check_tier3(event):
    if event.get("files_read") is not None and not _is_list_of_str(event["files_read"]):
        return ["files_read 应是文件路径列表"]
    return _check_parallel_group(event)


def _check_hit(event):
    cid = event.get("case")
    if not _is_real_case(cid):
        return [f"hit 的 case 只写真实 case id（收到 {cid!r}）；上游 / 跨队的说明写进 output，不写进 case"]
    used = event.get("used_fields")
    if used is not None and not _is_list_of_str(used):
        return ["used_fields 应是非空的 case 字段名列表（如 [diagnosis, root_cause, fix]）"]
    return _check_parallel_group(event)


COMMON_OPTIONAL = ("reason", "parallel_group")

ACTIONS: dict[str, Rule] = {
    "triage": Rule(
        "Tier-1 路由决策：按负载类型与性质定候选目录面",
        required=("routed", "workload_type", "workload_type_source"),
        optional=("category", "branch", "domain", "domain_source", "layer", "topology", "nodes",
                  "conclusion", "basis", "missing"),
        enums={"workload_type": WORKLOAD_TYPES, "workload_type_source": WORKLOAD_TYPE_SOURCES,
               "category": CATEGORIES, "branch": CATEGORIES, "domain": DOMAINS,
               "domain_source": DOMAIN_SOURCES, "layer": LAYERS},
        check=_check_triage),
    "triage_semantic": Rule(
        "triage 命中分支后的语义兜底，同样计入路由准确率",
        required=("namespace", "category"),
        enums={"category": CATEGORIES},
        check=lambda e: ([] if _text(e.get("namespace")) else ["namespace 应是非空字符串"]) + _check_parallel_group(e)),
    "load_index": Rule(
        "阶段一：读命中格子的读侧视图筛候选",
        required=("namespaces", "n_cases"),
        optional=("considered_candidates",),
        check=_check_load_index),
    "quickly_check": Rule(
        "阶段二：对单条候选跑 primary / fallback 判定式",
        required=("case",),
        optional=("primary", "fallback", "marked"),
        enums={"primary": CHECK_RESULTS, "fallback": CHECK_RESULTS},
        check=_check_case_field("quickly_check")),
    "load_full": Rule(
        "阶段二：载入候选全文；candidates 必须是 considered_candidates 的子集",
        required=("candidates",),
        optional=("order", "considered_candidates"),
        check=_check_candidates_subset),
    "run_check": Rule(
        "验证一条检查项（diagnosis 检查、先验约束、上游修复落地、跨机时钟）",
        required=("check",),
        optional=("verdict", "candidate", "ref_id", "evidence"),
        check=_check_parallel_group),
    "hit": Rule(
        "命中 case：联动写 active_case，并把 case 以 compat_state: match 并进 cases_used",
        required=("case",),
        optional=("confidence", "ref_ids", "used_fields", "conclusion", "basis", "missing"),
        enums={"conclusion": ("confirmed", "provisional", "stop-only")},
        check=_check_hit),
    "miss": Rule(
        "Tier 2 全部未命中；reason 写排除了哪些方向、为什么",
        optional=("excluded_cases",),
        check=lambda e: ([] if _text(e.get("reason")) else ["miss 的 reason 必写排除链"]) + _check_parallel_group(e)),
    "tier3": Rule(
        "Tier 3 关键词检索 postmortems/",
        required=("keyword",),
        optional=("files_read",),
        check=_check_tier3),
    "reference_lookup": Rule(
        "先验查询（五个触发点 + 跨面读取）；skipped 必写 reason",
        required=("purpose", "outcome"),
        optional=("ref_id", "platform"),
        enums={"purpose": KNOWN_PURPOSES, "outcome": KNOWN_OUTCOMES},
        check=_check_reference_lookup),
    "source_analysis": Rule(
        "源码取用读数：verify 必填，取过码要带 repo / ref / fetch_exit",
        required=("tool_calls", "verify"),
        optional=("repo", "ref", "fetch_exit"),
        enums={"verify": KNOWN_VERIFY},
        check=_check_source_analysis),
    "attribution": Rule(
        "误诊归因：跟随流程 / 跨面条目动作 / 修复依据失败各记一条",
        required=("verdict", "component", "attribution_scope"),
        optional=("case", "evidence"),
        enums={"verdict": ATTRIBUTION_VERDICTS, "attribution_scope": ATTRIBUTION_SCOPES},
        check=_check_attribution),
    "resume": Rule(
        "新会话续接旧单时第一条事件；harness_session 写当前会话号",
        optional=("harness_session", "resume_from", "scope")),
    "procedure_follow": Rule(
        "按流程词条执行：跳步写理由，缺数据记 gap，与证据矛盾记 conflict",
        required=("ref_id",),
        optional=("steps_executed", "branch_taken", "gap", "conflict", "skipped"),
        check=_check_procedure_follow),
    "report": Rule(
        "人读定位报告产出或修订；联动写顶层 report_file",
        required=("report_file",),
        optional=("sediment_candidates",),
        check=_check_report),
    "external_lookup": Rule(
        "外部查证（vllm_kb_*）：只记 capability 与 outcome，不记服务名与端点",
        required=("capability", "outcome"),
        enums={"capability": KNOWN_CAPABILITIES, "outcome": KNOWN_OUTCOMES},
        check=_check_external_lookup),
}

if set(ACTIONS) != set(MANAGED_ACTIONS):  # 词表加了动作却没给规则：import 时就炸，不留到运行期
    raise ImportError("trace_event.ACTIONS 与 KNOWN_ACTIONS 漂移："
                      + "、".join(sorted(set(ACTIONS) ^ set(MANAGED_ACTIONS))))


# ── set：运行期顶层字段表 ─────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Field:
    hint: str
    kind: str                 # enum / str / case_id / case_id_list / cases_used / report_file / candidate / step / iso / int_or_null
    values: tuple = ()


SET_FIELDS: dict[str, Field] = {
    "cases_used": Field("本单最终用过的 case：[{id, compat_state, used_fields}]，同 id 覆盖；只被 quickly_check 筛掉的不记",
                        "cases_used"),
    "active_case": Field("命中的 case id；没命中写 null，占位串 pending-investigation 不进这里", "case_id"),
    "excluded_cases": Field("被排除的 case id 列表，只存 id；排除理由写在 quickly_check / run_check 事件的 reason",
                            "case_id_list"),
    "workload_type": Field("负载类型，来自工程师的事实", "enum", WORKLOAD_TYPES),
    "workload_type_source": Field("负载类型怎么定的", "enum", WORKLOAD_TYPE_SOURCES),
    "external_evidence": Field("外部查证工具在不在（开屏写一次）", "enum", tuple(sorted(KNOWN_EXTERNAL))),
    "report_file": Field("人读报告文件名，只写文件名", "report_file"),
    "last_action": Field("当前在等谁做什么，一句话；拿到回答后改写或清空", "str"),
    "sediment_candidates": Field("追加沉淀候选 {kind, summary, evidence, suggested_skill, status}", "candidate"),
    "domain": Field("会话最终归属，仅判归属发生时写", "enum", DOMAINS),
    "layer": Field("硬件域层级", "enum", LAYERS),
    "topology": Field("组网形态，工程师给了才写", "str"),
    "nodes": Field("集群节点数，给了就写", "int_or_null"),
    "root_cause_domain": Field("根因跨面时写", "enum", DOMAINS),
    "root_cause_layer": Field("根因在设备面时写层级", "enum", LAYERS),
    "detected_framework": Field("探测到的框架名", "str"),
    "detected_platform": Field("探测到的平台", "str"),
    "detected_category": Field("triage 路由到的性质", "enum", CATEGORIES),
    "current_step": Field("当前步骤 0–6；append 不给 --step 时事件取它", "step"),
    "ended_at": Field("收尾时间（ISO 8601），单次成本的右边界", "iso"),
}


def _check_case_entry(item, where):
    if not isinstance(item, dict):
        return [f"{where} 每项应是 {{id, compat_state, used_fields}}"]
    errs = []
    if not _is_real_case(item.get("id")):
        errs.append(f"{where}.id 应是真实 case id（收到 {item.get('id')!r}）")
    if item.get("compat_state") not in COMPAT_STATES:
        errs.append(f"{where}.compat_state 取 {' | '.join(COMPAT_STATES)}（收到 {item.get('compat_state')!r}）")
    used = item.get("used_fields")
    if not (isinstance(used, list) and used and all(isinstance(f, str) and f.strip() for f in used)):
        errs.append(f"{where}.used_fields 应是非空的字段名列表（如 [quickly_check, root_cause, fix]）")
    return errs


def _check_candidate(item, where="sediment_candidates"):
    if not isinstance(item, dict):
        return [f"{where} 每项应是 {{kind, summary, evidence, suggested_skill, status}}"]
    errs = []
    if item.get("kind") not in CANDIDATE_KINDS:
        errs.append(f"{where}.kind 取 {' | '.join(CANDIDATE_KINDS)}（收到 {item.get('kind')!r}）")
    if not _text(item.get("summary")):
        errs.append(f"{where}.summary 必填：一句话说清可复用的结构事实")
    if "suggested_skill" in item and item["suggested_skill"] not in CANDIDATE_SKILLS:
        errs.append(f"{where}.suggested_skill 取 {' | '.join(CANDIDATE_SKILLS)}")
    if item.get("status") == "produced" or "ref_id" in item:
        errs.append(f"{where} 的 produced 与 ref_id 由 {TT} --field candidate 回写，这里只收 drafted / proposed")
    elif "status" in item and item["status"] not in CANDIDATE_STATUSES:
        errs.append(f"{where}.status 取 {' | '.join(CANDIDATE_STATUSES)}（收到 {item.get('status')!r}）")
    return errs


def check_set_value(key, value) -> list[str]:
    rule = SET_FIELDS[key]
    if rule.kind == "enum":
        if value not in rule.values:
            return [f"{key}={value!r} 不在词表里（{' | '.join(rule.values)}）"]
    elif rule.kind == "case_id":
        if not _is_real_case(value):
            return [f"{key} 只写真实 case id（收到 {value!r}）；占位串与说明文字不进这里"]
    elif rule.kind == "case_id_list":
        if not isinstance(value, list) or not all(_is_real_case(x) for x in value):
            return [f"{key} 应是真实 case id 列表"]
    elif rule.kind == "cases_used":
        if not isinstance(value, list):
            return [f"{key} 应是 [{{id, compat_state, used_fields}}] 列表"]
        errs = []
        for i, item in enumerate(value):
            errs.extend(_check_case_entry(item, f"{key}[{i}]"))
        return errs
    elif rule.kind == "report_file":
        if not _report_file_ok(value):
            return [f"{key} 只写文件名，不带 traces/ 前缀或绝对路径"]
    elif rule.kind == "candidate":
        if not isinstance(value, list):
            return [f"{key} 应是候选列表"]
        errs = []
        for i, item in enumerate(value):
            errs.extend(_check_candidate(item, f"{key}[{i}]"))
        return errs
    elif rule.kind == "step":
        if not _is_int(value) or not 0 <= value <= MAX_DIAGNOSIS_STEP:
            return [f"{key} 应是 0–{MAX_DIAGNOSIS_STEP} 的整数"]
    elif rule.kind == "iso":
        if not isinstance(value, str) or not ISO_RE.match(value):
            return [f"{key} 应是 ISO 8601 时间（如 2026-07-09T10:22:00+08:00）"]
    elif rule.kind == "int_or_null":
        if value is not None and not _is_int(value):
            return [f"{key} 应是整数或 null"]
    elif rule.kind == "str":
        if not isinstance(value, str):
            return [f"{key} 应是字符串"]
    return []


def parse_cases_used(spec: str) -> list[dict]:
    """`--cases-used <id>:<compat_state>:<字段+字段>,…` → cases_used 条目；格式不对当场报。"""
    out = []
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        parts = [p.strip() for p in item.split(":")]
        if len(parts) != 3:
            raise Fail("E_SCHEMA", f"--cases-used 每项写成 <id>:<compat_state>:<字段+字段>，收到 {item!r}",
                       requirements=["id:compat_state:used_fields"],
                       example="VLLM-ASC-12957:mismatch:symptoms+quickly_check")
        cid, state, fields = parts
        entry = {"id": cid, "compat_state": state,
                 "used_fields": [f.strip() for f in fields.split("+") if f.strip()]}
        errs = _check_case_entry(entry, "--cases-used")
        if errs:
            raise Fail("E_SCHEMA", "；".join(errs), requirements=["id:compat_state:used_fields"],
                       example="VLLM-ASC-12957:mismatch:symptoms+quickly_check")
        out.append(entry)
    return out


# ── 读盘 / 写盘：与 trace_transition.py 同一套保形与原子写 ───────────────────────────
def read_trace(path: Path):
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    body = raw[3:] if bom else raw
    newline = "\r\n" if b"\r\n" in body else "\n"
    text = body.decode("utf-8").replace("\r\n", "\n")
    doc = load_text(text) or {}
    if not isinstance(doc, dict):
        raise Fail("E_SCHEMA", "这份 trace 不是 YAML 映射，拒绝写入")
    return raw, text, doc, newline, bom


def scalar(key: str, value) -> str:
    """顶层标量：null / 布尔 / 整数裸写，其余加引号（与 trace_transition.scalar_block 同风格）。"""
    if value is None:
        return f"{key}: null\n"
    if _is_int(value):
        return f"{key}: {value}\n"
    return scalar_block(key, value)


def write_trace(path: Path, raw: bytes, text: str, new_text: str, newline: str, bom: bool,
                before: dict, allowed: set) -> dict:
    """原子写 + 写后回读校验：只允许 `allowed` 里的顶层键、trace 与 updated_at 变化。"""
    tmp = path.with_suffix(".yaml.tmp")
    out_text = new_text
    if not text.endswith("\n") and out_text.endswith("\n"):
        out_text = out_text[:-1]
    payload = out_text.replace("\n", newline).encode("utf-8")
    if bom:
        payload = b"\xef\xbb\xbf" + payload
    tmp.write_bytes(payload)
    if tmp.read_bytes() != payload:
        tmp.unlink(missing_ok=True)
        raise Fail("E_IO", "写盘后的内容与内存不一致，已放弃")
    os.replace(tmp, path)
    after_raw = path.read_bytes()
    after_body = after_raw[3:] if after_raw.startswith(b"\xef\xbb\xbf") else after_raw
    after = load_text(after_body.decode("utf-8")) or {}
    for key, value in before.items():
        if key in allowed or key in ("trace", "updated_at"):
            continue
        if after.get(key) != value:
            path.write_bytes(raw)
            raise Fail("E_IO", f"写入后校验失败：顶层字段 {key!r} 被改动，已回滚")
    old_events = before.get("trace") if isinstance(before.get("trace"), list) else None
    new_events = after.get("trace") if isinstance(after.get("trace"), list) else None
    if old_events is not None and (new_events is None or len(new_events) < len(old_events)
                                   or new_events[:len(old_events)] != old_events):
        path.write_bytes(raw)
        raise Fail("E_IO", "写入后校验失败：既有事件被改动，已回滚")
    return after


# ── 事件校验 ──────────────────────────────────────────────────────────────────────
def validate_event(action: str, event: dict) -> list[str]:
    rule = ACTIONS[action]
    errs = []
    allowed = set(rule.required) | set(rule.optional) | set(COMMON_OPTIONAL)
    for key in event:
        if key in ("action", "output", "ts", "role", "step") or key in allowed:
            continue
        if key in AXIS_FIELDS:
            errs.append(f"{key} 是 trace_transition.py 管的顶层字段，不进事件；{AXIS_FIELDS[key]}")
        elif key in BEGIN_ONLY_FIELDS:
            errs.append(f"{key} 是建单时写定的顶层字段（{BEGIN_ONLY_FIELDS[key]}），不进事件")
        else:
            errs.append(f"{action} 事件不认识字段 {key!r}（这个动作可用：{'、'.join(sorted(allowed))}"
                        f"；跑 python3 scripts/trace_event.py schema {action} 看）")
    missing = [f for f in rule.required if f not in event]
    if missing:
        errs.append(f"{action} 缺必填字段：{'、'.join(missing)}")
    for name, values in rule.enums.items():
        if name in event and event[name] not in values:
            errs.append(f"{name}={event[name]!r} 不在词表里（{' | '.join(_values(values))}）")
    if rule.check:
        errs.extend(rule.check(event))
    return errs


def build_event(doc: dict, action: str, fields: dict, output: str, reason, step) -> dict:
    """组事件：自动字段先放，--fields-json 里再给自动字段或保留字段当场拒。"""
    if not _text(output):
        raise Fail("E_SCHEMA", "每条 agent 事件必带 --output（一句：核验了谁 / 用什么判据 / 结果）",
                   requirements=["output"])
    for key in fields:
        if key in AUTO_EVENT_FIELDS:
            raise Fail("E_SCHEMA", AUTO_EVENT_FIELDS[key])
    event = {"action": action, "output": _text(output), "ts": int(time.time() * 1000)}
    event.update(fields)
    if reason is not None:
        event["reason"] = reason
    if step is not None:
        event["step"] = step
    else:
        try:
            cur = int(doc.get("current_step") or 0)
        except (TypeError, ValueError):
            cur = 0
        if not 1 <= cur <= MAX_DIAGNOSIS_STEP:
            raise Fail("E_SCHEMA",
                       f"定不了事件属于哪一步：这单 current_step={doc.get('current_step')!r}，"
                       f"用 --step <1–{MAX_DIAGNOSIS_STEP}> 给", requirements=["step"])
    errs = validate_event(action, event)
    if errs:
        raise Fail("E_SCHEMA", "；".join(errs), requirements=sorted(ACTIONS[action].required))
    return event


# ── set 的合并语义 ────────────────────────────────────────────────────────────────
def merge_set(doc: dict, updates: dict) -> tuple[dict, list[str]]:
    """列表型按 id 去重合并（既有在前），其余覆盖。返回 (最终值, 本次真改了的键)。"""
    final, changed = {}, []
    for key, value in updates.items():
        if key == "cases_used":
            rows = [dict(r) for r in (doc.get("cases_used") or []) if isinstance(r, dict) and _text(r.get("id"))]
            incoming = {r["id"]: r for r in value}
            existing = {r["id"] for r in rows}
            value = [incoming.get(r["id"], r) for r in rows] + [incoming[k] for k in incoming if k not in existing]
        elif key == "excluded_cases":
            seen = [str(x) for x in (doc.get("excluded_cases") or []) if _is_real_case(str(x))]
            for cid in value:
                if cid not in seen:
                    seen.append(cid)
            value = seen
        elif key == "sediment_candidates":
            rows = [dict(r) for r in (doc.get("sediment_candidates") or []) if isinstance(r, dict)]
            have = {(r.get("kind"), _text(r.get("summary"))) for r in rows}
            for item in value:
                if (item.get("kind"), _text(item.get("summary"))) not in have:
                    rows.append(item)
            value = rows
        final[key] = value
        if not _same(doc.get(key), value):
            changed.append(key)
    return final, changed


def collect_set(args) -> dict:
    """命名 flag 与 --set-json 归一成 {字段: 值}；轴字段、建单字段、白名单外当场拒。"""
    updates = {}
    for key, value in _load_payload(args).items():
        if key in AXIS_FIELDS:
            raise Fail("E_SCHEMA", f"{key} 归 trace_transition.py 管，不用 trace_event.py set：{AXIS_FIELDS[key]}")
        if key in BEGIN_ONLY_FIELDS:
            raise Fail("E_SCHEMA", f"{key} 不在这里写：{BEGIN_ONLY_FIELDS[key]}")
        if key not in SET_FIELDS:
            raise Fail("E_SCHEMA", f"顶层字段 {key!r} 不在运行期白名单里；可写：{'、'.join(SET_FIELDS)}",
                       requirements=list(SET_FIELDS))
        updates[key] = [value] if key == "sediment_candidates" and isinstance(value, dict) else value
    if args.cases_used:
        updates["cases_used"] = updates.get("cases_used", []) + parse_cases_used(args.cases_used)
    if args.active_case is not None:
        updates["active_case"] = args.active_case
    if args.exclude_case:
        notices = []
        for item in args.exclude_case:
            cid, _sep, reason = item.partition(":")
            if reason.strip():
                notices.append(f"排除 {cid.strip()} 的理由没有落盘：excluded_cases 只存 id，"
                               "理由随 quickly_check / run_check 事件的 reason 记")
        updates["excluded_cases"] = updates.get("excluded_cases", []) + [c.partition(":")[0].strip()
                                                                        for c in args.exclude_case]
        args._exclude_notices = notices
    for flag, key in (("workload_type", "workload_type"), ("workload_type_source", "workload_type_source"),
                      ("external_evidence", "external_evidence"), ("report_file", "report_file"),
                      ("last_action", "last_action")):
        if getattr(args, flag) is not None:
            updates[key] = getattr(args, flag)
    if args.add_candidate_json:
        try:
            cand = json.loads(args.add_candidate_json)
        except ValueError as exc:
            raise Fail("E_SCHEMA", "--add-candidate-json 解不开：" + str(exc))
        if not isinstance(cand, dict):
            raise Fail("E_SCHEMA", "--add-candidate-json 的顶层必须是对象")
        updates["sediment_candidates"] = updates.get("sediment_candidates", []) + [cand]
    if not updates:
        raise Fail("E_SCHEMA", "set 至少给一个要更新的字段；字段与取值见 python3 scripts/trace_event.py schema",
                   requirements=list(SET_FIELDS))
    errs = []
    for key, value in updates.items():
        errs.extend(check_set_value(key, value))
    if errs:
        raise Fail("E_SCHEMA", "；".join(errs), requirements=sorted(set(updates) & set(SET_FIELDS)))
    return updates


# ── 主流程 ────────────────────────────────────────────────────────────────────────
def _load_payload(args) -> dict:
    """--fields-json / --fields-file（append）或 --set-json / --set-file（set）→ 对象。"""
    inline = getattr(args, "fields_json", None)
    if inline is None:
        inline = getattr(args, "set_json", None)
    path = getattr(args, "fields_file", None)
    if path is None:
        path = getattr(args, "set_file", None)
    if inline is not None and path is not None:
        raise Fail("E_SCHEMA", "JSON 内联与文件只给一个")
    if inline is not None:
        try:
            payload = json.loads(inline)
        except ValueError as exc:
            raise Fail("E_SCHEMA", "JSON 解不开：" + str(exc))
        src = "JSON 参数"
    elif path is not None:
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except OSError as exc:
            raise Fail("E_SCHEMA", "文件读不了：" + str(exc))
        except ValueError as exc:
            raise Fail("E_SCHEMA", "文件不是合法 JSON：" + str(exc))
        src = str(path)
    else:
        return {}
    if not isinstance(payload, dict):
        raise Fail("E_SCHEMA", f"{src} 的顶层必须是对象")
    return payload


def _hit_text(new_text: str, doc: dict, event: dict) -> str:
    """hit 联动：case 以 compat_state: match 并进 cases_used（同 id 覆盖），并写 active_case。"""
    cid = event["case"].strip()
    used = event["used_fields"] if isinstance(event.get("used_fields"), list) and event["used_fields"] \
        else ["root_cause", "fix"]
    rows = [r for r in (doc.get("cases_used") or []) if isinstance(r, dict) and r.get("id") != cid]
    rows.append({"id": cid, "compat_state": "match", "used_fields": [str(f) for f in used]})
    new_text = put_block(new_text, "cases_used", list_block("cases_used", rows))
    return put_block(new_text, "active_case", scalar("active_case", cid))


def apply(root: Path, traces: Path, sid: str, args, kind: str) -> dict:
    """锁包住「读 → 校验 → 生成 → 写 → 回读」，与 trace_transition.py 共用同一把会话锁。"""
    path = traces / (sid + ".yaml")
    if not path.exists():
        raise Fail("E_NOT_FOUND", f"这一单不在这台机器上：{path}")
    with log_lock(traces / ".transition-write") as held:
        if not held:
            raise Fail("E_IO", "写锁不可用：本机既没有 fcntl 也没有 msvcrt，拒绝在不加锁的情况下写状态")
        with offload_session_lock(traces, sid):
            raw, text, doc, newline, bom = read_trace(path)
            if kind == "append":
                if args.action in UNMANAGED_ACTIONS:
                    raise Fail("E_SCHEMA", UNMANAGED_ACTIONS[args.action])
                if args.action not in ACTIONS:
                    raise Fail("E_SCHEMA", f"action 不合法：{args.action!r}；合法取值：{' | '.join(MANAGED_ACTIONS)}",
                               requirements=list(MANAGED_ACTIONS))
                if args.step is not None and not 1 <= args.step <= MAX_DIAGNOSIS_STEP:
                    raise Fail("E_SCHEMA", f"--step 应是 1–{MAX_DIAGNOSIS_STEP}", requirements=["step"])
                event = build_event(doc, args.action, _load_payload(args), args.output or "", args.reason, args.step)
                new_text = _append_trace_event(text, doc, event)
                changed = []
                if args.action == "report":
                    new_text = put_block(new_text, "report_file", scalar("report_file", event["report_file"]))
                    changed.append("report_file")
                if args.action == "hit":
                    new_text = _hit_text(new_text, doc, event)
                    changed += ["cases_used", "active_case"]
                new_text = put_block(new_text, "updated_at", scalar("updated_at", now_iso()))
                allowed = {"trace", "report_file", "cases_used", "active_case"}
            else:
                final, changed = merge_set(doc, collect_set(args))
                new_text = text
                for key, value in final.items():
                    new_text = put_block(new_text, key,
                                         list_block(key, value) if isinstance(value, list) else scalar(key, value))
                new_text = put_block(new_text, "updated_at", scalar("updated_at", now_iso()))
                allowed = set(SET_FIELDS)
            after = write_trace(path, raw, text, new_text, newline, bom, doc, allowed)
    if kind == "append":
        return {"ok": True, "action": event["action"], "event": event,
                "index": len(after.get("trace") or []) - 1,
                "changed": changed + ["trace", "updated_at"]}
    return {"ok": True, "changed": changed + ["updated_at"], "set": {k: after.get(k) for k in changed}}


# ── schema：动作规则表与顶层字段表的人读 / JSON 投影 ─────────────────────────────────
def _schema_action(name: str) -> dict:
    rule = ACTIONS[name]
    return {"summary": rule.summary,
            "required": ["output", *rule.required],
            "optional": [*rule.optional, *COMMON_OPTIONAL],
            "enums": {k: list(_values(v)) for k, v in rule.enums.items()}}


def schema_payload(action: str | None) -> dict:
    if action:
        return {"action": action, **_schema_action(action)}
    return {"actions": {name: _schema_action(name) for name in ACTIONS},
            "auto": dict(AUTO_EVENT_FIELDS),
            "top_level": {k: {"hint": f.hint, "values": list(f.values) if f.kind == "enum" else None}
                          for k, f in SET_FIELDS.items()},
            "rejected": dict(AXIS_FIELDS)}


def _schema_action_text(name: str) -> str:
    rule = ACTIONS[name]
    lines = [f"{name} —— {rule.summary}",
             "  必填：output" + "".join(f"、{f}" for f in rule.required),
             "  选填：reason、parallel_group" + "".join(f"、{f}" for f in rule.optional)]
    if rule.enums:
        lines.append("  枚举：" + "；".join(f"{k}={' | '.join(_values(v))}" for k, v in rule.enums.items()))
    link = {"hit": "cases_used（compat_state: match；used_fields 缺省 [root_cause, fix]）与 active_case",
            "report": "顶层 report_file"}.get(name)
    if link:
        lines.append(f"  联动：{link}")
    return "\n".join(lines)


def schema_text(action: str | None) -> str:
    if action:
        return _schema_action_text(action) + "\n"
    head = [f"trace_event.py 可追加的动作（{len(ACTIONS)} 个；ts / role 自动填，step 取 --step 或 current_step，output 必填）", ""]
    tail = ["", "set 可写的运行期顶层字段：",
            *[f"  {k}：{f.hint}" + (f"（{' | '.join(f.values)}）" if f.kind == "enum" else "")
              for k, f in SET_FIELDS.items()],
            "", "不在这里写、给了就拒的顶层字段（改用 trace_transition.py）：",
            *[f"  {k}：{v}" for k, v in AXIS_FIELDS.items()]]
    return "\n".join(head + [_schema_action_text(n) for n in ACTIONS] + tail) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="诊断进行中的 trace 事件与运行期顶层字段写入口")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_append = sub.add_parser("append", help="往 trace[] 追加一条事件（枚举与必填当场校验）")
    p_append.add_argument("session_id")
    p_append.add_argument("--action", required=True, help=f"动作名（{' | '.join(MANAGED_ACTIONS)}）")
    p_append.add_argument("--output", default=None, help="给用户看的结论（必填，一句）")
    p_append.add_argument("--reason", default=None, help="决策依据 / 推理过程")
    p_append.add_argument("--fields-json", default=None, help="动作专属字段（JSON 对象）")
    p_append.add_argument("--fields-file", default=None, help="动作专属字段（JSON 文件路径）")
    p_append.add_argument("--step", type=int, default=None,
                         help=f"事件属于第几步（1–{MAX_DIAGNOSIS_STEP}）；不给时取 current_step")
    p_set = sub.add_parser("set", help="更新运行期顶层字段（白名单外与轴字段拒绝）")
    p_set.add_argument("session_id")
    p_set.add_argument("--cases-used", default=None, help="<id>:<match|mismatch|unknown>:<字段+字段>,…")
    p_set.add_argument("--active-case", default=None, help="命中的 case id")
    p_set.add_argument("--exclude-case", action="append", default=None, help="<case id[:理由]>，可重复")
    p_set.add_argument("--workload-type", default=None)
    p_set.add_argument("--workload-type-source", default=None)
    p_set.add_argument("--external-evidence", default=None, help="on | off")
    p_set.add_argument("--report-file", default=None, help="报告文件名（不带 traces/ 前缀）")
    p_set.add_argument("--last-action", default=None, help="当前在等谁做什么（空串清掉）")
    p_set.add_argument("--add-candidate-json", default=None, help="追加一条沉淀候选（JSON 对象）")
    p_set.add_argument("--set-json", default=None, help="运行期顶层字段（JSON 对象）")
    p_set.add_argument("--set-file", default=None, help="运行期顶层字段（JSON 文件路径）")
    p_schema = sub.add_parser("schema", help="看某个动作或全部动作的必填 / 选填与合法枚举")
    p_schema.add_argument("action", nargs="?", default=None)
    for p in (p_append, p_set, p_schema):
        p.add_argument("--json", action="store_true", help="机器可读输出")
    for p in (p_append, p_set):
        p.add_argument("--root", default=".", help="仓库根（默认当前目录）")
        p.add_argument("--traces", default=None,
                       help="traces 目录（默认由主检出解析；测试与多检出不带 git 时用）")
    args = ap.parse_args(argv)

    def emit_fail(code, message, **extra):
        if args.json:
            print(json.dumps({"ok": False, "code": code, "message": message, **extra}, ensure_ascii=False))
        else:
            print(message, file=sys.stderr)
        return CODE_EXIT.get(code, 2)

    if args.cmd == "schema":
        if args.action is not None and args.action not in ACTIONS:
            msg = f"action 不合法：{args.action!r}；合法取值：{' | '.join(MANAGED_ACTIONS)}"
            if args.action in UNMANAGED_ACTIONS:
                msg += "；" + UNMANAGED_ACTIONS[args.action]
            return emit_fail("E_SCHEMA", msg, requirements=list(MANAGED_ACTIONS))
        if args.json:
            print(json.dumps(schema_payload(args.action), ensure_ascii=False))
        else:
            sys.stdout.write(schema_text(args.action))
        return 0

    root = Path(__file__).resolve().parents[1] if args.root in (None, ".") else Path(args.root).resolve()
    try:
        traces = Path(args.traces) if args.traces else resolve_traces(root)
        result = apply(root, traces, args.session_id, args, args.cmd)
        notices = getattr(args, "_exclude_notices", None) or []
        if notices:
            result["notices"] = notices
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        elif args.cmd == "append":
            link = [c for c in result["changed"] if c not in ("trace", "updated_at")]
            extra = "；联动：" + "、".join(link) if link else ""
            print(f"已追加：{result['action']}（{args.session_id}，trace 第 {result['index'] + 1} 条）{extra}")
        else:
            print(f"已更新：{'、'.join(c for c in result['changed'] if c != 'updated_at')}（{args.session_id}）")
        for note in notices:
            print("注意：" + note, file=sys.stderr)
        return 0
    except Fail as exc:
        return emit_fail(exc.code, exc.message, **exc.extra)
    except PermissionError as exc:
        where = str(exc.filename) if exc.filename else ""
        reason = exc.strerror or str(exc)
        message = ("文件操作被系统拒绝：" + where + "（" + reason + "）") if where \
            else ("文件操作被系统拒绝（" + reason + "）")
        return emit_fail("E_PERM", message)
    except Exception as exc:  # 未预期错误也要给稳定 code
        return emit_fail("E_IO", str(exc))


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
