#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# trace_metrics.py —— 从 traces/*.yaml 的 trace 计算指标（metrics/timeline.yaml 数据 + docs/guide/metrics.md 机制）
#
# 目的（ADR-0002）：过滤率/退休率/命中率/路由准确率从"假设"变"实测"。
# 数据源：traces/ 目录（gitignored，活跃 + 历史都归此）。
# 输出：markdown 指标表（stdout），人复核后追加进 docs/guide/metrics.md。
# 可选切片：`--kb-baseline` 按知识基线（kb_behind / kb_merge）分组；`--source-usage`
# 汇总 source_analysis 的仓、版本、取用退出码与验证结果。两者都只进人读输出与 `--json`，
# 不改默认输出、不进 `--emit-yaml` 快照。
#
# 依赖的 trace action（词表见 skills/diagnose/SKILL.md「每步必写 trace」）：
#   triage / load_index / quickly_check / load_full / run_check / hit / miss
#   / tier3（Tier 3 兜底检索）/ feedback（结果反馈：resolved|not_resolved|partial）
# 字段缺失时降级计算，不硬崩。小样本时比例波动大——解读前先看分母。

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import yaml
from exec_log_path import resolve_traces

# trace action 固定词表（与 skills/diagnose/SKILL.md「每步必写 trace」一致）
# 词表外 action = 诊断纪律违规，写入时靠 SKILL.md 约束，此处确定性检出
# reference_lookup（ADR-0008）：diagnose 查询先验知识层的五个触发点（数据缺口 / 键触发 /
# 背景层 / 修复依据 / 方法缺口，见 skills/diagnose/references/diagnosis-trace.md）——reference 命中统计
# （hits/last_hit）与引用后 resolve 率的数据源；resolve 从该 session 最终 status 派生，
# 不新增单独事件。事件自带的两组取值各管一件事：`outcome`（hit/miss/skipped）是本行三态，
# `purpose` 是消费点分布。
# triage_semantic（triage 演进 PR #53）：triage 未命中时 agent 语义路由兜底——路由准确率
#   统计与 E2（router 从 trace 错例演进）的数据源。
# source_analysis（源码分析路径 PR #53）：深度排查走源码定位——沉淀/多层级评估的观测。
# attribution（误诊归因）：反馈 not_resolved 后读 trace 判定 case 错 / 执行错——归因比指标
#   的数据源（metrics.md「执行-误诊归因比」），无此落点则该指标无法统计。
#   注意：attribution 事件的 component 字段（执行错归因下沉，diagnose SKILL 写入）的
#   聚合统计由 scripts/component_tally.py 按需聚合承担（归因事件入 trace——无常驻记录表，
#   docs/mechanism/pipeline §2）——本脚本只计 verdict 分布（case_error/execution_error 汇总指标），
#   不重复统计 component，避免双源口径漂移。component 字段不会被词表检查拦截（非 action）。
# `attribution_kind` → 归因比的两个桶。生产端写的是 execution|improvement|design
# （见 skills/diagnose 的 diagnosis-procedure 与 trace schema），而归因比只分
# 「case 错（知识库要改）」与「执行错（流程要改）」两类：
#   execution            → execution_error（执行的流程步骤错了）
#   improvement / design → case_error（这条内容不够判别、或设计有缺口，归到要改库那一侧）
# 映射只在这一处定义（component_tally.py 的读法与之同源，改这里要一并核它）。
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
    "procedure_follow",   # 按流程执行（方法缺口消费点，EV-2026-038）：记 ref_id/steps_executed/branch_taken
    "report",             # 人读定位报告产出（diagnose 步骤 6）：记 report_file/sediment_candidates
    "external_lookup",    # 外部查证（可选插件能力）：记 capability/outcome；不带服务名与端点地址
}

# reference_lookup 的 purpose 固定词表（与 skills/diagnose/references/diagnosis-trace.md 一致）：
#   collect    数据缺口的采集面（步骤 1，候选加载前，精度 / 性能单必留一条）
#   signature  键触发：证据里的错误码 / 故障签名 / 环境变量名 / 版本组合（步骤 2 收尾，**先于候选加载**）
#   fix        修复依据（command-side-effect / 工具解读，步骤 3 阶段 2.5）
#   background 平台 / 软件背景 summary（步骤 2 收尾，先于候选加载——与键触发同一时点；
#              未命中路径同样要记，所以它与 fix 分开两个 purpose）
#   procedure  方法缺口的流程加载（步骤 5，EV-2026-038）——**只读全文**，摘要行不算加载
#   cross_domain 跨面读取：软件 case 命中后按 related_entries 读硬件条目（步骤 4）。
#              读的是知识层条目，不是先验词条——不计入 reference 指标（引用次数 / 三态 / 平台 / ref 表），
#              只为记账留同一事件形态；不统计在这里，避免硬件条目 id 混进 ref 表。
# 词表外的 purpose → 消费点分布指标（docs/guide/metrics.md）不可算，此处确定性检出。
KNOWN_PURPOSES = {"collect", "signature", "fix", "background", "procedure", "cross_domain"}

# reference_lookup 的 outcome 三态（词表与 skills/diagnose/references/diagnosis-trace.md 一致）：
#   hit      查到并用于本次推理
#   miss     查了，但没有相关词条（记的是知识库覆盖缺口）
#   skipped  **没有查**，reason 必写为什么（触发点不在本轮路径上 / 证据里没有可检索键）
# 为什么要有 skipped（EV-2026-093）：不查不留痕时，"查了没命中"与"根本没查"在数据上同形——
# 消费率无法归因（分不清该改知识库还是改流程）。skipped 不计入引用次数（那是"查过"的口径）。
# 旧 trace 无 outcome 字段 → 照旧计入引用次数（不追溯改写历史记录）。
KNOWN_OUTCOMES = {"hit", "miss", "skipped"}
# source_analysis 的验证结果（--verify 的三种收尾）：hit/miss 是跑了；skipped 是没跑。
KNOWN_VERIFY = {"hit", "miss", "skipped"}

# external_lookup 的 capability 枚举：**登记在 references/_types.yaml 的
# external_capabilities**（工具词条用 content.capability 声明自己属于哪一种），
# 这里从那份数据读，不在代码里维护第二份。读不到 = 配置缺失：返回空集，于是任何
# capability 都会被判成词表外取值，显式报出来而不是静默放过。
def _load_external_capabilities():
    path = Path(__file__).resolve().parents[1] / "references" / "_types.yaml"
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
    """能力 → 该能力词条声明的适用框架（同源数据：references/tools/**）。

    读取端不判断"该不该用 vllm-kb"这类大类问题；它只对账。与校验端同一套入口规则：
    跳过 `_` 前缀文件/目录（`_archive` 除外），只认 active 与 deprecated；同名能力
    优先 active，没有 active 才回退 deprecated——否则一份 draft 或归档副本会改写映射。
    """
    base = Path(root) if root else Path(__file__).resolve().parents[1]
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
        # 同名能力只取第一条（排序稳定）；重复由 verify_references 报。
        target.setdefault(cap, {normalize_framework(x) for x in frameworks if str(x).strip()})
    for cap, fws in archived.items():
        active.setdefault(cap, fws)
    return active


def _load_known_frameworks(root=None, capability_map=None) -> set:
    """已知框架值域：知识库的目录名（训练/推理两侧）+ 工具词条声明过的值。

    只在这个值域内对账。检测到 `vllm-asend` 这类拼写错误时沉默——读取端是事后
    探测器，不是闸门；把"错拼"报成"外部能力越界"会让读者改错地方。
    """
    base = Path(root) if root else Path(__file__).resolve().parents[1]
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

# 顶层 external_evidence（会话级，一次写定）：工具在不在。
# on = 有工具；off = 没装或工具行关着。开了但服务挂了仍写 on，那是事件级 skipped。
KNOWN_EXTERNAL = {"on", "off"}

# external_lookup 的 skipped 必须写 reason，取值固定（与 diagnosis-trace.md 一致）：
#   probe-failed     探测不通或查询超时
#   not-configured   还没配端点
#   not-applicable   本单框架不是 vllm-ascend / vllm
#   not-needed       本步用不上
KNOWN_EXTERNAL_REASONS = {"probe-failed", "not-configured", "not-applicable", "not-needed"}

# 停止原因（顶层 `stop_reason`，会话收尾时一次写定；EV-2026-168）：
# 用历史记录离线比较探索策略时，要知道当时的策略在哪停、为什么停——没有这个字段，
# 只能按写的人事后回忆重讲一遍。字段可选：旧 trace 没有就计"未记录"，不回填、不猜。
#   resolved_confirmed  工程师确认修复生效
#   halted_ask_user     按流程停下等人回报
#   budget_exhausted    上下文或预算到线
#   escalated_tier3     转深度排查后仍无结论
#   abandoned           主动放弃（材料不足等）
#   unknown             拿不到原因，如实写
KNOWN_STOP_REASONS = {
    "resolved_confirmed", "halted_ask_user", "budget_exhausted",
    "escalated_tier3", "abandoned", "closed_by_user", "unknown",
}

# 知识基线切片（RFC #432）的取值：顶层 `kb_behind` 记开单时本机落后远端多少提交
# （整数或 "unknown"）；`kb_merge` 记这一单有没有自动合并过（ff-only / none）。
# 字段缺失（旧 trace）不补、不猜，计入 unknown 组；词表外的值按字段违规报出来。
KNOWN_KB_MERGE = {"ff-only", "none"}


# triage miss 归类用的 token 判据见 scripts/_lexical.py（单一事实源：rank_candidates.py 共用同一组模式）
from _lexical import has_lexical_signal  # noqa: E402
from _cli import main_entry


def load_states(root: Path, traces_dir: Optional[Path] = None):
    # traces/ 是诊断状态目录（gitignored，含客户信息）——活跃 + 历史都归此。
    # traces_dir 显式给了就用它（单元测试的合成 trace / 读另一份检出）；
    # 不给则沿用共享侧语义（resolve_traces 解析到主检出），既有调用面行为不变。
    base = Path(traces_dir) if traces_dir else resolve_traces(root)
    files = list(base.glob("*.yaml"))
    states = []
    for f in files:
        try:
            states.append(yaml.safe_load(f.read_text(encoding="utf-8")) or {})
        except Exception as e:  # noqa: BLE001
            print(f"WARN: 解析失败 {f}: {e}", file=sys.stderr)
    return states


def ns_map_from_index(root: Path) -> dict:
    """case id → (namespace, category, score)。优先读生成索引；索引缺失则现扫 knowledge/。"""
    m = {}
    idx = root / "knowledge" / "_index.yaml"
    if idx.exists():
        doc = yaml.safe_load(idx.read_text(encoding="utf-8")) or {}
        for ns, cells in (doc.get("namespaces") or {}).items():
            # ADR-0004 格子结构：ns → category → [entries]
            for cat, cases in cells.items():
                for c in cases:
                    m[c.get("id")] = (ns, cat, (c.get("confidence") or {}).get("score"))
        return m
    # 索引缺失时的回退：分数不再住在案例本体（案例里已没有 confidence 块），所以从
    # score_entries 现算——此前这里读 `confidence.score`，字段一删就会**恒为空**，
    # 而「恒为空」在读数上表现为「置信度分布 0 条」，不是报错。
    kdir = root / "knowledge"
    try:
        import score_entries
        scores = score_entries.compute(root)["cases"]
    except Exception:
        scores = {}
    for f in kdir.rglob("*.yaml"):
        if f.name.startswith("_") or f.parent.name == "_archive":
            continue
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        ns = str(f.parent.relative_to(kdir))
        for c in doc.get("cases", []):
            cid = c.get("id")
            m[cid] = (ns, c.get("category"), (scores.get(cid) or {}).get("score"))
    return m


def _load_inputs(root: Path, traces_dir: Optional[Path] = None):
    """读侧：case 索引映射 + traces 状态列表。参数显式传入，不读全局。"""
    return ns_map_from_index(root), load_states(root, traces_dir)


def _compute_metrics(states: list, by_case: dict):
    """算侧：trace 状态 → (指标 mapping, 渲染明细)。

    纯计算，不打印、不读盘。`by_case` 只用于命中 case 的归属与置信度分布。
    明细里的每个值都是 `m` 之外的原始计数（违规列表、各切片的分母等），渲染侧只读它。
    """
    n = len(states)
    routed_ok = routed_total = 0
    tier2_hit = 0
    fb = {"resolved": 0, "not_resolved": 0, "partial": 0}
    tier3_used = tier3_saved = 0
    complete = 0
    vocab_total = 0
    vocab_bad = []
    # 零执行评估所需的记录（EV-2026-168）：停止原因 / 同批并发标记 / 候选全集。
    # 三者都是策略可重算的前提：缺了它们，这段历史记录只能看出过程，不能拿来重算策略。
    stop_reasons = {}
    stop_reason_unrecorded = 0
    parallel_group_events = 0
    considered_candidates_events = 0
    record_bad = []

    # 源码取用（source_analysis）：仓 / 版本 / 取用退出码 / 验证结果。
    # 这些字段只在 agent 按「每步必写 trace」记了才有；旧 trace 没有属未记录，不回填。
    source_events = 0
    source_repos = {}
    source_refs = {}
    source_fetch_exits = {}
    source_verify = {}
    # 未记录按字段分开计数：repo 缺了没法归仓，fetch_exit/verify 缺了没法判断取用是否成功。
    source_unrecorded = {"repo": 0, "fetch_exit": 0, "verify": 0}
    # 按仓失败：T12 要能读「同一仓 ≥2 次」，全局分布读不出这一条。
    source_fail_by_repo = {}
    source_bad = []

    # reference 指标（ADR-0008 观测性）：hits per ref / 引用后 resolve 率 / 平台分布。
    # 引用后 outcome 从该 session 最终 status 派生（不新增事件）；平台来自 lookup 事件。
    ref_hits = {}
    ref_resolved = {}
    ref_platforms = {}
    # 消费点分布（docs/guide/metrics.md「reference 引用」口径）：
    # purpose ∈ collect / signature / background / fix / procedure（词表见 KNOWN_PURPOSES）
    ref_purposes = {}
    purpose_bad = []
    # 触发三态（EV-2026-093）：hit / miss / skipped——三态缺一，"没查"与"查了没命中"同形
    ref_outcomes = {}
    outcome_bad = []

    # 跨面读取（ADR 0015 决定七）：读了设备面条目的 session 数 / 根因在设备面但没有链接可循的
    # session 数。前者看链接有没有被用上，后者看写侧有没有缺口；都按 session 计。
    cross_domain_sessions = 0
    cross_domain_unlinked = 0

    # 外部查证（可选插件能力）：事件按 capability 计数；顶层 external_evidence 记工具在不在。
    # 没有这一层时，"没有 external_lookup 事件"分不清是没开还是没用到。
    external_calls = []
    capability_bad = []
    external_outcome_bad = []
    # 外部能力用在它声明不适用的框架上：读取端对账，不改写入端
    external_framework_bad = []
    external_evidence = {}

    # 按类命中（metrics.md 定义）：每个 category 的 Tier2 命中 session / 该 category session
    # category 从 trace 的 triage/triage_semantic 事件取（agent 语义路由兜底也带 category）。
    cat_total = {}
    cat_hit = {}
    # 误诊率（metrics.md 定义）：反馈 not_resolved/partial 的命中 session / Tier2 命中 session
    misdiagnosed = 0
    # 执行-误诊归因比（metrics.md 定义）：attribution 事件 verdict 分布——case 错 vs 执行错。
    # 归因由 diagnose 在反馈 not_resolved 后读 trace 判定（SKILL 硬要求），此处只统计落点。
    attr = {"case_error": 0, "execution_error": 0}
    # 先验依据失败（fix_basis）单列：它不进 case/execution 比，但要能看出发生过
    fix_basis_attribs = 0
    # triage miss 两类（EV-2026-110）——两类同形就没法判断"该不该补词"，这里把它们分开记
    miss_lex, miss_sem, miss_unrec, miss_notriage = [], [], [], []

    # 知识基线切片（RFC #432，--kb-baseline）：三组各记解决数与 session 数。
    # 解决与否沿用本脚本既有判据 `status == "resolved"`（与 reference 引用后 resolve、
    # Tier 3 挽救同一处），不另立一套分母。
    kb_groups = {g: {"ok": 0, "total": 0} for g in ("behind", "current", "unknown")}
    kb_merge_ff = 0
    kb_merge_total = 0

    for st in states:
        trace = st.get("trace") or []
        sid = str(st.get("session_id") or "?")
        sr = st.get("stop_reason")
        if sr:
            # 只接字符串：写成列表或字典是实际会出现的错法，未加守卫时整个读数脚本会中断、
            # 一条 metrics 都输出不了（本文件开头写明字段缺失时降级计算、不硬崩）。
            if isinstance(sr, str):
                stop_reasons[sr] = stop_reasons.get(sr, 0) + 1
                if sr not in KNOWN_STOP_REASONS:
                    record_bad.append(f"{sid}: stop_reason={sr!r}")
            else:
                record_bad.append(f"{sid}: stop_reason 应为字符串（{sr!r}）")
        else:
            stop_reason_unrecorded += 1
        external_flag = st.get("external_evidence")
        if external_flag is not None:
            # 裸写 on/off 会被 YAML 解析成布尔（True/False），这是最容易踩的一处；
            # 两种都认，按 on/off 归一。文档另写明「建议加引号」，但不靠文档纪律兜底。
            if isinstance(external_flag, bool):
                external_flag = "on" if external_flag else "off"
            if isinstance(external_flag, str) and external_flag in KNOWN_EXTERNAL:
                external_evidence[external_flag] = external_evidence.get(external_flag, 0) + 1
            else:
                record_bad.append(f"{sid}: external_evidence={external_flag!r}")
        # trajectory 统一 {role, ...}：agent 事件带 action，user 事件只带 content（无 action）
        # 词表只约束 agent 决策事件；user 输入事件是回放/fixture 的输入源，不参与词表检查
        actions = [t.get("action") for t in trace if t.get("action")]
        resolved = st.get("status") == "resolved"
        # 知识基线切片（RFC #432）：kb_behind 缺失或写 "unknown" → unknown 单列；
        # 整数按 >0 / =0 分落后与最新两组。字段值越界按违规报出来，不静默吞掉。
        behind = st.get("kb_behind")
        if behind is None or behind == "unknown":
            kb_group = "unknown"
        elif isinstance(behind, int) and not isinstance(behind, bool):
            kb_group = "behind" if behind > 0 else "current"
        else:
            kb_group = "unknown"
            record_bad.append(f"{sid}: kb_behind 应为整数或 'unknown'（{behind!r}）")
        kb_groups[kb_group]["total"] += 1
        if resolved:
            kb_groups[kb_group]["ok"] += 1
        kb_merge = st.get("kb_merge")
        if kb_merge is not None:
            kb_merge_total += 1
            if kb_merge == "ff-only":
                kb_merge_ff += 1
            elif not (isinstance(kb_merge, str) and kb_merge in KNOWN_KB_MERGE):
                record_bad.append(f"{sid}: kb_merge 应为 'ff-only' 或 'none'（{kb_merge!r}）")
        # 根因跨面只在顶层写两种取值；大写、空格、非字符串归一后仍不合法记违规，
        # 不让写侧错误在两列里静默消失（右列本来就是为暴露写侧缺口建的）。
        rc_domain = st.get("root_cause_domain")
        rc_norm = None
        if rc_domain not in (None, ""):
            rc_norm = rc_domain.strip().lower() if isinstance(rc_domain, str) else None
            if rc_norm not in ("hardware", "software"):
                record_bad.append(f"{sid}: root_cause_domain 应为 hardware / software（{rc_domain!r}）")
                rc_norm = None
        # skipped 是"没查"，不是"读过了"：它不能把这一单算成读了条目。
        has_cross = any(t.get("action") == "reference_lookup"
                        and t.get("purpose") == "cross_domain"
                        and t.get("outcome") != "skipped" for t in trace)
        if has_cross:
            cross_domain_sessions += 1
        elif rc_norm == "hardware":
            # 根因跨面、本单又没有读到条目：链接没写，或写了但诊断没走到（本列不分这两种）
            cross_domain_unlinked += 1

        # category 归属：首个 triage / triage_semantic 事件的 category（该 session 路由结果）
        cat = next(
            (t.get("category") for t in trace
             if t.get("action") in ("triage", "triage_semantic") and t.get("category")),
            None,
        )
        if cat:
            cat_total[cat] = cat_total.get(cat, 0) + 1
        for t in trace:
            a = t.get("action")
            if not a:                       # user 事件（role=user）：无 action，跳过
                continue
            vocab_total += 1
            if a not in KNOWN_ACTIONS:
                vocab_bad.append(f"{st.get('session_id', '?')}: {a!r}")
            elif a == "reference_lookup":
                rid = t.get("ref_id") or t.get("ref") or "?"
                out = t.get("outcome")
                pur = t.get("purpose")
                # 词表检查放在跳过之前：跨面读取的 outcome / purpose 写错同样要报出来，
                # 否则 skip 会把一整类事件的违规静默放过。
                if out and out not in KNOWN_OUTCOMES:
                    outcome_bad.append(f"{st.get('session_id', '?')}: {out!r}")
                if pur and pur not in KNOWN_PURPOSES:
                    purpose_bad.append(f"{st.get('session_id', '?')}: {pur!r}")
                # 跨面读取读的是知识层条目，不属于先验引用：跳过 reference 指标，
                # 否则硬件条目 id 会进 ref_hits 与 ref 表（见 KNOWN_PURPOSES 的注释）。
                if pur == "cross_domain":
                    continue
                if out:
                    ref_outcomes[out] = ref_outcomes.get(out, 0) + 1
                # skipped = 本触发点没有查 → 不计入引用次数（"没查"不得读成"查了没命中"）。
                # 旧 trace 无 outcome 字段（out is None）→ 照旧计入，不追溯改写历史记录的读法。
                if out != "skipped":
                    ref_hits[rid] = ref_hits.get(rid, 0) + 1
                    if resolved:
                        ref_resolved[rid] = ref_resolved.get(rid, 0) + 1
                plat = t.get("platform")
                if plat:
                    ref_platforms[plat] = ref_platforms.get(plat, 0) + 1
                if pur:
                    ref_purposes[pur] = ref_purposes.get(pur, 0) + 1
            elif a == "source_analysis":
                source_events += 1
                repo = t.get("repo")
                repo_ok = isinstance(repo, str) and bool(repo.strip())
                if repo_ok:
                    repo = repo.strip()
                    source_repos[repo] = source_repos.get(repo, 0) + 1
                else:
                    source_unrecorded["repo"] += 1
                ref = t.get("ref")
                if isinstance(ref, str) and ref.strip():
                    source_refs[ref.strip()] = source_refs.get(ref.strip(), 0) + 1
                exit_code = t.get("fetch_exit")
                if exit_code is None:
                    source_unrecorded["fetch_exit"] += 1
                elif isinstance(exit_code, int) and not isinstance(exit_code, bool):
                    source_fetch_exits[exit_code] = source_fetch_exits.get(exit_code, 0) + 1
                    if repo_ok and exit_code != 0:
                        slot = source_fail_by_repo.setdefault(repo, {"fetch_nonzero": 0, "verify_miss": 0})
                        slot["fetch_nonzero"] += 1
                else:
                    source_bad.append(f"{sid}: fetch_exit 应为整数（{exit_code!r}）")
                verify = t.get("verify")
                if verify is None:
                    source_unrecorded["verify"] += 1
                elif isinstance(verify, str) and verify in KNOWN_VERIFY:
                    source_verify[verify] = source_verify.get(verify, 0) + 1
                    if repo_ok and verify == "miss":
                        slot = source_fail_by_repo.setdefault(repo, {"fetch_nonzero": 0, "verify_miss": 0})
                        slot["verify_miss"] += 1
                else:
                    source_bad.append(f"{sid}: verify 应为 hit/miss/skipped（{verify!r}）")
            elif a == "external_lookup":
                cap = t.get("capability")
                if cap and cap not in KNOWN_CAPABILITIES:
                    capability_bad.append(f"{st.get('session_id', '?')}: {cap!r}")
                out = t.get("outcome")
                # 能力适用面对账：hit/miss 才算"用了"；skipped 不查（可能是按规则跳过）。
                # 框架缺失或 unknown 不报（旧单不回填），只在对得上/对不上时给结论。
                if cap in CAPABILITY_FRAMEWORKS and out in ("hit", "miss"):
                    declared = CAPABILITY_FRAMEWORKS[cap]
                    fw = normalize_framework(st.get("detected_framework"))
                    if fw in KNOWN_FRAMEWORKS and fw not in declared:
                        external_framework_bad.append(
                            f"{st.get('session_id', '?')}: capability {cap!r} 只声明适用 "
                            f"{sorted(declared)}，本单 detected_framework={st.get('detected_framework')!r}"
                        )
                if out and out not in KNOWN_OUTCOMES:
                    external_outcome_bad.append(f"{st.get('session_id', '?')}: {out!r}")
                if out == "skipped":
                    reason = t.get("reason")
                    if reason not in KNOWN_EXTERNAL_REASONS:
                        external_outcome_bad.append(f"{st.get('session_id', '?')}: skipped reason={reason!r}")
                external_calls.append(str(cap) if cap else "?")
            elif a == "attribution":
                # 先验依据失败（attribution_scope: fix_basis）走 component_tally 的 prior_basis，
                # 不进执行-误诊归因比：这里比的是 case 错 vs 执行错，先验词条错不是这两类。
                if t.get("attribution_scope") == "fix_basis":
                    fix_basis_attribs += 1
                    continue
                # 两种键都认：规范写 `verdict`，而生产端实际写的是 `attribution_kind`——
                # 只读 `verdict` 时这条腿恒为 0（实测 7 条归因事件里 4 条写 attribution_kind、
                # 3 条两个键都没有），而「0」在读数上与「没有归因问题」同形。
                # 两个键都写时以 `verdict` 为准（它是规范口径）。
                v = t.get("verdict") or ATTRIBUTION_KIND_MAP.get(t.get("attribution_kind"))
                if v in attr:
                    attr[v] += 1
            # 同批并发标记：一次并行展开的几个动作共用同一个值；串行动作不写。
            pg = t.get("parallel_group")
            if pg is not None:
                parallel_group_events += 1
                if not (isinstance(pg, str) and pg.strip()):
                    record_bad.append(f"{sid}: parallel_group 应为非空字符串（{pg!r}）")
            # 候选全集：筛选时看过的候选（含没取全文的）。`candidates` 仍只写实际取全文的那些，
            # 所以后者必须是前者的子集；不满足说明两次记录对不上，按违规报出来。
            cc = t.get("considered_candidates")
            cc_ok = isinstance(cc, list) and all(isinstance(x, str) and x for x in cc)
            if cc is not None:
                considered_candidates_events += 1
                if not cc_ok:
                    record_bad.append(f"{sid}: considered_candidates 应为候选 id 列表（{cc!r}）")
            # `candidates` 的类型检查独立于候选全集在不在：全集缺了也不该静默跳过。
            full = t.get("candidates")
            if full is not None and not isinstance(full, list):
                record_bad.append(f"{sid}: candidates 应为候选 id 列表（{full!r}）")
            elif cc_ok and isinstance(full, list):
                lack = [c for c in full if c not in cc]
                if lack:
                    record_bad.append(
                        f"{sid}: 取全文的候选不在 considered_candidates 里 {lack}")
        if "triage" in actions and (
            "quickly_check" in actions or "load_full" in actions or "hit" in actions
        ):
            complete += 1

        hit_case = None
        routed = []
        fb_outcome = None
        for t in trace:
            a = t.get("action")
            if a == "triage":
                routed += [str(r).rstrip("/") for r in (t.get("routed") or [])]
            elif a == "triage_semantic":
                # 语义路由兜底也是路由决策（E2 学习数据源）——计入路由准确率，
                # 否则语义路由错例不可见（路由准确率只覆盖 triage 会漏掉兜底路径）
                ns = t.get("namespace")
                if ns:
                    routed.append(str(ns).rstrip("/"))
            elif a == "hit":
                hit_case = t.get("case") or hit_case
            elif a == "feedback":
                out = t.get("outcome")
                if out in fb:
                    fb[out] += 1
                    fb_outcome = out

        if hit_case:
            tier2_hit += 1
            if cat:
                cat_hit[cat] = cat_hit.get(cat, 0) + 1
            if fb_outcome in ("not_resolved", "partial"):
                misdiagnosed += 1
            info = by_case.get(hit_case)
            ns = info[0] if isinstance(info, tuple) else info
            if routed and ns:
                routed_total += 1
                if any(r == ns or r.endswith("/" + ns) or ns.endswith("/" + r) for r in routed):
                    routed_ok += 1
        # triage miss 归类（EV-2026-110）。先分清两件被混在一起的事：
        #   ① 真 miss：trace 里有 triage_semantic（语义兜底被触发）或 triage 明确记了空 routed；
        #   ② **记录缺口**：有 triage 事件但 routed 字段没记——E2 的错例池正是靠这个字段取数，
        #      没记就等于"这一单没进池"，与"路由没错"在数据上同形。
        has_semantic = any(t.get("action") == "triage_semantic" for t in trace)
        triage_events = [t for t in trace if t.get("action") == "triage"]
        routed_ok_ = any(t.get("routed") for t in triage_events)
        explicit_miss = any(t.get("action") == "triage" and t.get("routed") == [] for t in trace)
        if not routed_ok_:
            user_text = " ".join(
                str(t.get("content") or "") + " "
                + str((t.get("evidence") or {}).get("inline") or "")
                for t in trace if t.get("role") == "user"
            )
            if has_semantic or explicit_miss:
                (miss_lex if has_lexical_signal(user_text) else miss_sem).append(sid)
            elif triage_events:
                miss_unrec.append(sid)
            else:
                miss_notriage.append(sid)

        if "tier3" in actions:
            tier3_used += 1
            if st.get("status") == "resolved" and not hit_case:
                tier3_saved += 1

    # 置信度分布（metrics.md 定义）：低置信（score < 0.5）case 占比，从索引统计（无需 trace）
    scores = [v[2] for v in by_case.values() if isinstance(v, tuple) and v[2] is not None]
    n_low = sum(1 for s in scores if s < 0.5)

    # ---- 统一指标 dict（单一数据源：markdown 概览与 YAML 快照同源）----
    m = {
        "sessions_total": n,
        "tier2_hit": tier2_hit,
        "routed_accuracy": {"ok": routed_ok, "total": routed_total} if routed_total else None,
        "misdiagnosis_rate": {"ok": misdiagnosed, "total": tier2_hit} if tier2_hit else None,
        "by_category_hit": {c: {"hit": cat_hit.get(c, 0), "total": cat_total[c]}
                            for c in sorted(cat_total)} or None,
        "attribution_ratio": {"case_error": attr["case_error"],
                              "execution_error": attr["execution_error"]},
        "confidence_distribution": {"low": n_low, "total": len(scores)} if scores else None,
        "feedback_capture": {"resolved": fb["resolved"], "not_resolved": fb["not_resolved"],
                             "partial": fb["partial"]},
        "trace_completeness": {"ok": complete, "total": n},
        "vocab_compliance": {"ok": vocab_total - len(vocab_bad), "total": vocab_total},
        "tier3": {"used": tier3_used, "saved": tier3_saved},
        # triage miss 两类（EV-2026-110）：lexical_gap 进 E2 错例池，semantic_path 是级联正常换挡
        "triage_miss_classes": ({"lexical_gap": len(miss_lex), "semantic_path": len(miss_sem),
                                 "routed_unrecorded": len(miss_unrec),
                                 "no_triage_event": len(miss_notriage)}
                                if (miss_lex or miss_sem or miss_unrec or miss_notriage) else None),
        "triage_miss_sessions": ({"lexical_gap": miss_lex[:5], "semantic_path": miss_sem[:5],
                                  "routed_unrecorded": miss_unrec[:5]}
                                 if (miss_lex or miss_sem or miss_unrec) else None),
        "reference": {"hits": sum(ref_hits.values()), "refs": len(ref_hits)} if ref_hits else None,
        # 触发三态（EV-2026-093）：三态都进快照——消费率要能与"没查"区分才可归因
        "reference_outcomes": ref_outcomes or None,
        # 消费点分布（collect / signature / background / fix / procedure）：背景层从"候选命中后"
        # 挪到"步骤 2 收尾（先于候选加载）"之后，**未命中路径有没有读背景**只能靠这个分布看——
        # 它此前只进人读 markdown、没进快照，于是流程改动的效果没有周期读端。
        "reference_purposes": ref_purposes or None,
        # 跨面读取（ADR 0015 决定七）：链接被用上的 session 数 / 根因跨面但无链接的 session 数
        "cross_domain_sessions": cross_domain_sessions,
        "cross_domain_unlinked": cross_domain_unlinked,
        "reference_detail": {rid: {"hits": h, "resolved": ref_resolved.get(rid, 0)}
                             for rid, h in sorted(ref_hits.items(), key=lambda x: -x[1])} or None,
        # 零执行评估所需的记录（EV-2026-168）：停止原因分布、两类事件计数与字段违规。
        # 未记录数单列，不与"记录了但值为 unknown"混算——前者是记录缺口，后者是当时确实拿不到。
        "stop_reasons": stop_reasons or None,
        "stop_reason_unrecorded": stop_reason_unrecorded,
        "parallel_group_events": parallel_group_events,
        "considered_candidates_events": considered_candidates_events,
        "trace_record_violations": record_bad[:5] or None,
        # 违规条数单列：上面那条只列前 5 处，没有总数就看不出是 5 处还是 50 处。
        "trace_record_violations_total": len(record_bad),
        # 外部查证：工具在不在（顶层）与按 capability 的调用次数；取值越界单列。
        "external_evidence": external_evidence or None,
        "external_lookups": {c: external_calls.count(c) for c in sorted(set(external_calls))} or None,
        "external_record_violations": (capability_bad + external_outcome_bad + external_framework_bad)[:5] or None,
        "external_record_violations_total": (len(capability_bad) + len(external_outcome_bad)
                                             + len(external_framework_bad)),
    }

    detail = {
        "n": n,
        "tier2_hit": tier2_hit,
        "routed_ok": routed_ok,
        "routed_total": routed_total,
        "misdiagnosed": misdiagnosed,
        "cat_total": cat_total,
        "cat_hit": cat_hit,
        "attr": attr,
        "fix_basis_attribs": fix_basis_attribs,
        "scores": scores,
        "n_low": n_low,
        "fb": fb,
        "complete": complete,
        "vocab_total": vocab_total,
        "vocab_bad": vocab_bad,
        "stop_reason_unrecorded": stop_reason_unrecorded,
        "parallel_group_events": parallel_group_events,
        "considered_candidates_events": considered_candidates_events,
        "record_bad": record_bad,
        "miss_lex": miss_lex,
        "miss_sem": miss_sem,
        "miss_unrec": miss_unrec,
        "miss_notriage": miss_notriage,
        "ref_hits": ref_hits,
        "ref_resolved": ref_resolved,
        "ref_platforms": ref_platforms,
        "ref_purposes": ref_purposes,
        "purpose_bad": purpose_bad,
        "ref_outcomes": ref_outcomes,
        "cross_domain_sessions": cross_domain_sessions,
        "cross_domain_unlinked": cross_domain_unlinked,
        "outcome_bad": outcome_bad,
        "external_framework_bad": external_framework_bad,
        "source_events": source_events,
        "source_repos": source_repos,
        "source_refs": source_refs,
        "source_fetch_exits": source_fetch_exits,
        "source_verify": source_verify,
        "source_unrecorded": source_unrecorded,
        "source_fail_by_repo": source_fail_by_repo,
        "source_bad": source_bad,
        "kb_groups": kb_groups,
        "kb_merge_ff": kb_merge_ff,
        "kb_merge_total": kb_merge_total,
    }
    return m, detail


def _attribution_ref_ids(ev: dict) -> list:
    out = []
    for key in ("ref_ids", "ref_id", "ref"):
        val = ev.get(key)
        if isinstance(val, str) and val.strip():
            out.append(val.strip())
        elif isinstance(val, list):
            out.extend(str(x).strip() for x in val if str(x).strip())
    return out


def _iso_week_of(value) -> str:
    """trace 的 updated_at/ended_at/created_at → ISO 周；解析不出返回空串。"""
    text = str(value or "")
    if not text:
        return ""
    try:
        d = datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return ""
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def session_attribution(root: Path, traces_dir: Optional[Path] = None):
    """逐 session 的误诊归因（现场读数用）。

    现场报告里的条目归因**从 trace 现算**，不写进条目行：归因事件可能晚于 feedback 到达，
    而行是追加式的、无法回写；把归因放进每轮的现算状态，晚到的结论下一轮自然覆盖。
    `fix_basis` 按 session 去重（同一 ref 在一个 session 里只算一次）。

    返回 `{session_file_stem: {case, verdict, conflict, fix_refs, week}}`。
    """
    base = Path(traces_dir) if traces_dir else resolve_traces(Path(root))
    out = {}
    for f in sorted(base.glob("*.yaml")):
        try:
            st = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        # 归因对象是**实际误诊的那个 case**：从 `feedback` 的 outcome 取，不是从 hit 取。
        # hit 只说明这一单命中了哪个 case；同一个 session 里可能有多次 hit，而误诊的对象
        # 以 feedback 事件为准。没有 not_resolved / partial 的 session 不产生归因。
        misdiag_cases = []
        for ev in (st.get("trace") or []):
            if not isinstance(ev, dict):
                continue
            if (ev.get("action") == "feedback"
                    and ev.get("outcome") in ("not_resolved", "partial")
                    and ev.get("case")):
                misdiag_cases.append(str(ev["case"]))
        if not misdiag_cases:
            continue
        case_id = misdiag_cases[-1]
        verdicts = []
        fix_refs = set()
        for ev in (st.get("trace") or []):
            if not isinstance(ev, dict) or ev.get("action") != "attribution":
                continue
            if ev.get("attribution_scope") == "fix_basis":
                comp = str(ev.get("component") or "")
                if comp.startswith("reference:"):
                    rid = comp.split(":", 1)[1].strip()
                    if rid:
                        fix_refs.add(rid)
                fix_refs.update(_attribution_ref_ids(ev))
                continue
            v = ev.get("verdict") or ATTRIBUTION_KIND_MAP.get(ev.get("attribution_kind"))
            if v in ("case_error", "execution_error"):
                verdicts.append(v)
        week = (_iso_week_of(st.get("updated_at")) or _iso_week_of(st.get("ended_at"))
                or _iso_week_of(st.get("created_at")))
        out[f.stem] = {
            "case": case_id,
            "verdict": verdicts[-1] if verdicts else None,
            "conflict": 1 if len(set(verdicts)) > 1 else 0,
            "fix_refs": sorted(fix_refs),
            "week": week,
        }
    return out


def session_metrics(root: Path, traces_dir: Optional[Path] = None):
    """逐 session 算指标（现场读数用）：复用 `_compute_metrics`，不另立一套口径。

    为什么必须逐 session：现场读数要把每台部署的计数记在本地状态里——晚到的回报只改一个
    session 的结论，删掉的 trace 不能把历史一起抹掉。跨 session 求和与状态管理由调用方
    （`metrics_field.py`）负责，本函数只保证"每个 session 的指标与周批算出来的同一套"。

    返回 `(rows, errors)`：`rows` 是 `[(session_file_stem, metrics)]`，`errors` 是解析失败的
    如实记录（不静默丢单）。
    """
    base = Path(traces_dir) if traces_dir else resolve_traces(root)
    by_case = ns_map_from_index(root)
    rows, errors = [], []
    for f in sorted(base.glob("*.yaml")):
        try:
            st = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except Exception as e:  # noqa: BLE001
            errors.append(f"{f.name}: {e}")
            continue
        m, _detail = _compute_metrics([st], by_case)
        rows.append((f.stem, m))
    return rows, errors


def _compute_kb_baseline(kb_groups: dict, kb_merge_ff: int, kb_merge_total: int) -> dict:
    """算侧：知识基线切片（RFC #432）→ `--kb-baseline` 的 JSON 字段。"""
    return {
        "resolution": {g: dict(kb_groups[g]) for g in ("behind", "current", "unknown")},
        "merge": {"ff_only": kb_merge_ff, "total": kb_merge_total},
    }


def _compute_source_usage(detail: dict) -> dict:
    """算侧：源码取用切片 → `--source-usage` 的 JSON 字段。"""
    source_events = detail["source_events"]
    source_repos = detail["source_repos"]
    source_refs = detail["source_refs"]
    source_fetch_exits = detail["source_fetch_exits"]
    source_verify = detail["source_verify"]
    source_unrecorded = detail["source_unrecorded"]
    source_fail_by_repo = detail["source_fail_by_repo"]
    source_bad = detail["source_bad"]
    return {
        "events": source_events,
        "repos": dict(sorted(source_repos.items())) or None,
        "refs": dict(sorted(source_refs.items())) or None,
        "fetch_exits": {str(code): count for code, count in sorted(source_fetch_exits.items())} or None,
        "verify": dict(sorted(source_verify.items())) or None,
        "unrecorded": {k: v for k, v in source_unrecorded.items() if v} or None,
        "fail_by_repo": ({repo: dict(sorted(slot.items(), key=lambda x: x[0]))
                          for repo, slot in sorted(source_fail_by_repo.items())} or None),
        "violations": source_bad[:5] or None,
        "violations_total": len(source_bad),
    }


def _render_markdown(m: dict, detail: dict, kb_baseline: dict, *,
                     show_kb_baseline: bool = False, show_source_usage: bool = False) -> str:
    """渲染侧：人读 markdown 概览（指标表 + 周批说明）。"""
    n = detail["n"]
    tier2_hit = detail["tier2_hit"]
    routed_ok = detail["routed_ok"]
    routed_total = detail["routed_total"]
    misdiagnosed = detail["misdiagnosed"]
    cat_total = detail["cat_total"]
    cat_hit = detail["cat_hit"]
    attr = detail["attr"]
    scores = detail["scores"]
    n_low = detail["n_low"]
    fb = detail["fb"]
    complete = detail["complete"]
    tier3_used = m["tier3"]["used"]
    tier3_saved = m["tier3"]["saved"]
    vocab_total = detail["vocab_total"]
    vocab_bad = detail["vocab_bad"]
    stop_reason_unrecorded = detail["stop_reason_unrecorded"]
    parallel_group_events = detail["parallel_group_events"]
    considered_candidates_events = detail["considered_candidates_events"]
    record_bad = detail["record_bad"]
    miss_lex = detail["miss_lex"]
    miss_sem = detail["miss_sem"]
    miss_unrec = detail["miss_unrec"]
    miss_notriage = detail["miss_notriage"]
    ref_hits = detail["ref_hits"]
    ref_resolved = detail["ref_resolved"]
    ref_platforms = detail["ref_platforms"]
    ref_purposes = detail["ref_purposes"]
    purpose_bad = detail["purpose_bad"]
    ref_outcomes = detail["ref_outcomes"]
    cross_domain_sessions = detail["cross_domain_sessions"]
    cross_domain_unlinked = detail["cross_domain_unlinked"]
    outcome_bad = detail["outcome_bad"]
    source_events = detail["source_events"]
    source_repos = detail["source_repos"]
    source_refs = detail["source_refs"]
    source_fetch_exits = detail["source_fetch_exits"]
    source_verify = detail["source_verify"]
    source_unrecorded = detail["source_unrecorded"]
    source_fail_by_repo = detail["source_fail_by_repo"]
    source_bad = detail["source_bad"]

    rows = [
        "| 指标 | 值 |",
        "|---|---|",
        f"| 诊断 session 数 | {m['sessions_total']}（活跃 + 历史） |",
        f"| Tier 2 命中 session | {m['tier2_hit']} |",
        f"| 误诊率（命中但反馈 not_resolved/partial） | "
        + (f"{misdiagnosed}/{tier2_hit} ({misdiagnosed / tier2_hit:.0%})" if tier2_hit
           else "无可算样本（需 hit + feedback outcome）"),
        f"| 按类命中（hit session / 该 category session） | "
        + ("；".join(f"{c} {cat_hit.get(c, 0)}/{cat_total[c]}" for c in sorted(cat_total))
           if cat_total else "无可算样本（需 trace 含 triage.category）"),
        f"| 执行-误诊归因比（case 错 / 执行错） | "
        + (f"case {attr['case_error']} / execution {attr['execution_error']}"
           if sum(attr.values()) else "无归因落点（反馈 not_resolved 后 diagnose 应记 attribution 事件）"),
        (f"| 置信度分布 | {n_low}/{len(scores)} 低置信（score<0.5）；"
         f"中高置信 {len(scores) - n_low}" if scores else "| 置信度分布 | 索引无 score 数据（未生成或全空） |"),
        f"| 路由准确率 | "
        + (f"{routed_ok}/{routed_total} ({routed_ok / routed_total:.0%})" if routed_total
           else "无可算样本（需 trace 含 triage.routed + hit.case）"),
        f"| 结果反馈捕获 | {sum(fb.values())}/{tier2_hit}"
        f"（resolved {fb['resolved']} / not_resolved {fb['not_resolved']} / partial {fb['partial']}）",
        f"| trace 完整性（proxy：含 triage + 过滤步） | {complete}/{n} ({complete / n:.0%})",
        f"| trace 词表合规（词表外 action） | {vocab_total - len(vocab_bad)}/{vocab_total}"
        + (f"（违规：{'、'.join(vocab_bad[:5])}{'…' if len(vocab_bad) > 5 else ''}）" if vocab_bad else ""),
        f"| Tier 3 兜底使用 / 其中挽救（resolved 且无 Tier 2 命中） | {tier3_used} / {tier3_saved} |",
        (f"| triage miss 归类 | lexical_gap {len(miss_lex)}（token 在场却没接住→进 E2 错例池）"
         f"；semantic_path {len(miss_sem)}（本来无 token，级联正常换挡）"
         f"；routed 未记录 {len(miss_unrec)}（E2 取数字段缺口）"
         + (f"；无 triage 事件 {len(miss_notriage)}" if miss_notriage else "")
         if (miss_lex or miss_sem or miss_unrec or miss_notriage)
         else "| triage miss 归类 | 本批无 miss（routed 全记录） |"),
        (f"| 零执行评估所需的记录 | 停止原因已记 {n - stop_reason_unrecorded}/{n}"
         f"（未记录 {stop_reason_unrecorded}）"
         f"；同批并发标记（parallel_group）事件 {parallel_group_events}"
         f"；候选全集（considered_candidates）事件 {considered_candidates_events}"
         + (f"；字段违规 {len(record_bad)} 处：{'、'.join(record_bad[:5])}"
            f"{'…（此处只列前 5 条）' if len(record_bad) > 5 else ''}"
            if record_bad else "")
         + " |"),
    ]
    if show_kb_baseline:
        # 两行读数：三组解决率（落后 / 最新 / unknown）与自动合并触发率。
        # 比例都带分母；组内没有样本时写「无样本」，不拿 0 冒充。
        def _fmt_rate(rec):
            return (f"{rec['ok']}/{rec['total']} ({rec['ok'] / rec['total']:.0%})"
                    if rec["total"] else "无样本")

        rb, rc = kb_baseline["resolution"]["behind"], kb_baseline["resolution"]["current"]
        diff = (f"{(rb['ok'] / rb['total'] - rc['ok'] / rc['total']) * 100:+.0f} 个百分点"
                if rb["total"] and rc["total"] else "样本不足")
        rows.append(
            "| KB 基线切片·解决率（kb_behind 落后 / 最新 / unknown） | "
            + "；".join(f"{label} {_fmt_rate(kb_baseline['resolution'][key])}"
                        for key, label in (("behind", "落后"), ("current", "最新"),
                                           ("unknown", "unknown")))
            + f"；落后与最新之差 {diff} |")
        merge = kb_baseline["merge"]
        merge_part = (f"{merge['ff_only']}/{merge['total']} "
                      f"({merge['ff_only'] / merge['total']:.0%})"
                      if merge["total"] else "无样本")
        rows.append(f"| KB 基线切片·自动合并触发率 | ff-only {merge_part}"
                    "（有 kb_merge 字段的单） |")
    # reference 指标（ADR-0008 观测性）——无引用时如实显示为空（reference 刚建立是现状）
    if ref_hits or ref_outcomes:
        if ref_hits:
            rows.append(f"| reference 引用次数（去重 ref） | {sum(ref_hits.values())}（{len(ref_hits)} 个 ref） |")
        # 触发三态（EV-2026-093）：skipped = 没查，单列——它与 miss（查了没命中）指向相反的改进方向
        if ref_outcomes:
            three = "、".join(f"{k} {v}" for k, v in sorted(ref_outcomes.items(), key=lambda x: -x[1]))
            rows.append(
                f"| reference 触发三态（hit/miss/skipped） | {three}（合计 {sum(ref_outcomes.values())}）"
                + (f"；**词表外：{'、'.join(outcome_bad[:5])}**" if outcome_bad else "")
                + " |"
            )
        pur_summary = "、".join(f"{k} {v}" for k, v in sorted(ref_purposes.items(), key=lambda x: -x[1]))
        rows.append(
            f"| reference 消费点分布（collect/signature/background/fix/procedure） | "
            + (pur_summary if pur_summary else "无 purpose 字段（旧 trace 未记）")
            + (f"；**词表外：{'、'.join(purpose_bad[:5])}**" if purpose_bad else "")
            + " |"
        )
        for rid, hits in sorted(ref_hits.items(), key=lambda x: -x[1]):
            res = ref_resolved.get(rid, 0)
            rate = f"{res}/{hits} ({res / hits:.0%})" if hits else "0"
            rows.append(f"|   {rid} | hits {hits}，引用后 resolved {rate} |")
        if ref_platforms:
            rows.append(
                "| reference 平台分布 | "
                + "、".join(f"{p} {c}" for p, c in sorted(ref_platforms.items(), key=lambda x: -x[1]))
                + " |"
            )
    else:
        rows.append("| reference 引用 | 0——先验知识层刚建立（ADR-0008），trace 尚未积累 reference_lookup 事件 |")
    # 跨面读取（ADR 0015）：两个数都按 session 计；没有样本时如实写 0，不隐去这一行
    rows.append(
        "| 跨面读取（读条目 / 根因跨面未读条目） | "
        f"{cross_domain_sessions} / {cross_domain_unlinked} |")
    if show_source_usage:
        if source_events:
            repo_summary = "、".join(f"{repo} {count}" for repo, count in
                                     sorted(source_repos.items(), key=lambda x: -x[1])[:5])
            rows.append(
                f"| 源码取用（source_analysis） | {source_events} 条；"
                f"仓写法 {len(source_repos)} 种、版本写法 {len(source_refs)} 种"
                f"（两种都按原值计，别名不合并）"
                + (f"；按仓 {repo_summary}" if repo_summary else "")
                + " |")
            if source_fetch_exits:
                rows.append(
                    "|   取用退出码（fetch_exit） | "
                    + "、".join(f"{code} {count}" for code, count in sorted(source_fetch_exits.items()))
                    + " |")
            else:
                rows.append("|   取用退出码（fetch_exit） | 未记录（旧 trace 或未按新字段写） |")
            if source_verify:
                rows.append(
                    "|   验证结果（verify） | "
                    + "、".join(f"{k} {v}" for k, v in sorted(source_verify.items(),
                                                              key=lambda x: -x[1]))
                    + " |")
            for field, label in (("repo", "仓"), ("fetch_exit", "取用退出码"),
                                 ("verify", "验证结果")):
                if source_unrecorded.get(field):
                    rows.append(f"|   未记录{label} | {source_unrecorded[field]} 条（旧 trace 或事件未写字段） |")
            if source_fail_by_repo:
                detail_part = "、".join(
                    f"{repo}（fetch_exit 非零 {slot['fetch_nonzero']} 次、verify 未命中 {slot['verify_miss']} 次）"
                    for repo, slot in sorted(source_fail_by_repo.items()))
                rows.append(f"|   按仓失败（T12 判据） | {detail_part} |")
            if source_bad:
                rows.append(f"|   **字段违规** | {len(source_bad)} 处："
                            f"{'、'.join(source_bad[:5])}"
                            f"{'…（只列前 5 条）' if len(source_bad) > 5 else ''} |")
        else:
            rows.append("| 源码取用（source_analysis） | 0 条——本批 trace 没有源码分析事件 |")
    # `--emit-yaml-only` 是机器读路径（供 metrics_snapshot.py 组合快照）：不出人读 markdown，
    # 否则调用方要在一堆 markdown 里找 YAML 块（实测会直接解析失败）。
    return ("\n".join(rows)
            + "\n\n<!-- metrics 在周批时机汇总（**任何人跑周批时都可做**，不是某个角色的专属动作）：人复核后把这一期写进 metrics/timeline.d/<期号>.yaml，再跑 python3 scripts/build_timeline.py 重建生成物 metrics/timeline.yaml（每期一个源文件，团队共享）。工程师不需要提交 metrics——他们只做诊断（本地 trace）+ 回报 fix 结果（case confidence 走 PR）。小样本比例波动大，解读先看分母。机器可读快照：python3 scripts/trace_metrics.py --emit-yaml -->")


def _render_json(m: dict) -> str:
    """渲染侧：机器读 JSON（None 字段剔除，键按 m 的插入顺序）。"""
    return json.dumps({k: v for k, v in m.items() if v is not None},
                      ensure_ascii=False, indent=2)


def _build_snapshot(m: dict) -> dict:
    """渲染侧：`--emit-yaml` 的期快照骨架（可选切片不进 live 白名单）。"""
    import datetime
    return {
        "period": "YYYY-WNN",  # TODO: 填本期（如 2026-W36）；W 周期 ISO 8601
        "kind": "live",        # live | replay | example（只有 live 参与趋势对比）
        "title": "本期诊断指标（trace_metrics.py 自动生成，人复核）",
        "recorded_at": datetime.date.today().isoformat(),
        "source": "trace_metrics.py 从 traces/*.yaml 自动生成",
        # kb_baseline 与 source_usage 是可选切片：不进快照（live 字段白名单见
        # verify_metrics.py），否则显式跑 --kb-baseline/--source-usage --emit-yaml
        # 会产出被下一期校验拦下的字段。
        "metrics": {k: v for k, v in m.items()
                    if v is not None and k not in ("kb_baseline", "source_usage")},
    }


def _render_yaml(snapshot: dict, *, metrics_only: bool = False) -> str:
    """渲染侧：YAML 快照文本。`metrics_only` 只吐 metrics mapping（机器读路径）。"""
    if metrics_only:
        # 机器读路径：只吐 metrics mapping（组合快照的调用方要的就是这一块）
        return yaml.safe_dump({"metrics": snapshot["metrics"]}, allow_unicode=True,
                              sort_keys=False, default_flow_style=False)
    return ("\n--- metrics yaml 快照（复核后 append 进 metrics/timeline.yaml）---\n"
            + yaml.safe_dump({"periods": [snapshot]}, allow_unicode=True,
                             sort_keys=False, default_flow_style=False))


def main():
    import argparse
    ap = argparse.ArgumentParser(description="从 traces/*.yaml 计算 metrics")
    ap.add_argument("--emit-yaml", action="store_true",
                    help="额外输出 YAML 快照骨架（人复核后 append 进 metrics/timeline.yaml）")
    ap.add_argument("--emit-yaml-only", action="store_true",
                    help="只输出 YAML（块末的 periods 片段，不带人读 markdown）——供 "
                         "scripts/metrics_snapshot.py 组合快照时取诊断侧那一块")
    ap.add_argument("--root", default=None,
                    help="仓库根（默认：脚本上两级）。**traces/ 是各检出各一份的运行时件**——"
                         "在 worktree 里跑本脚本读不到主检出的 trace，需显式传主检出根；"
                         "metrics_snapshot.py 会自动解析并标注读的是哪一份")
    ap.add_argument("--traces-dir", default=None,
                    help="显式指定 traces/ 目录（默认由 resolve_traces(root) 解析到主检出）。"
                         "用于单元测试的合成 trace 与「读另一份检出」的场景；不传即保持共享侧语义")
    ap.add_argument("--kb-baseline", action="store_true",
                    help="附加知识基线切片（RFC #432）：按 trace 顶层 kb_behind（落后 / 最新 / "
                         "unknown）分组给解决率，并给 kb_merge: ff-only 的触发率。默认输出不变；"
                         "切片只进人读输出与 --json，不进 --emit-yaml 快照（live 字段白名单见 "
                         "verify_metrics.py 的 LIVE_FIELDS）")
    ap.add_argument("--source-usage", action="store_true",
                    help="附加源码取用切片：source_analysis 的仓、版本、fetch_exit、verify 汇总。"
                         "只进人读输出与 --json，不进 --emit-yaml 快照")
    ap.add_argument("--json", action="store_true",
                    help="只输出 JSON（机器读）。与 --kb-baseline / --source-usage 同用时含对应字段")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    by_case, states = _load_inputs(root, Path(args.traces_dir) if args.traces_dir else None)
    if not states:
        print("未找到任何 traces/*.yaml。先跑 /skill:diagnose 产生 trace。")
        return

    m, detail = _compute_metrics(states, by_case)
    # 知识基线切片（RFC #432）：只在显式 --kb-baseline 时进读数，默认输出格式不变。
    # 它不进 `--emit-yaml` 快照——`verify_metrics.py` 的 LIVE_FIELDS 是白名单，新字段
    # 塞进去会被下一期校验拦下；要进 timeline 需另开一张卡同时改白名单与 schema 文档。
    kb_baseline = _compute_kb_baseline(detail["kb_groups"], detail["kb_merge_ff"],
                                       detail["kb_merge_total"])
    if args.kb_baseline:
        m["kb_baseline"] = kb_baseline
    if args.source_usage:
        m["source_usage"] = _compute_source_usage(detail)

    # `--emit-yaml-only` 是机器读路径（供 metrics_snapshot.py 组合快照）：不出人读 markdown，
    # 否则调用方要在一堆 markdown 里找 YAML 块（实测会直接解析失败）。
    if args.json:
        print(_render_json(m))
        return
    if not args.emit_yaml_only:
        print(_render_markdown(m, detail, kb_baseline,
                               show_kb_baseline=args.kb_baseline,
                               show_source_usage=args.source_usage))

    if args.emit_yaml or args.emit_yaml_only:
        sys.stdout.write(_render_yaml(_build_snapshot(m), metrics_only=args.emit_yaml_only))


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
