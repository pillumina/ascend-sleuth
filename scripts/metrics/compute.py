"""单会话指标、归因与逐会话切片计算（不依赖渲染与 CLI）。

统计规则只在这里实现一次；trace_metrics.py 与 metrics_field.py 共用。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from exec_log_path import resolve_traces
from _lexical import has_lexical_signal

from .schema import (
    ATTRIBUTION_KIND_MAP, KNOWN_ACTIONS, KNOWN_PURPOSES, KNOWN_OUTCOMES,
    KNOWN_VERIFY, KNOWN_CAPABILITIES, CAPABILITY_FRAMEWORKS, KNOWN_FRAMEWORKS,
    KNOWN_EXTERNAL, KNOWN_EXTERNAL_REASONS, KNOWN_STOP_REASONS, KNOWN_KB_MERGE,
    normalize_framework, FEEDBACK_OUTCOMES, FEEDBACK_PENDING, TERMINAL_STATUSES,
    parse_iso_date, ORIGIN_RETROSPECTIVE, normalize_origin,
)
from .trace import ns_map_from_index, read_trace_file


def _is_duplicate_session(st: dict) -> bool:
    ending = st.get("ending") if isinstance(st.get("ending"), dict) else {}
    return bool(str(ending.get("duplicate_of") or "").strip())


def _latest_feedback_outcome(events, case_id=None) -> Optional[str]:
    """同一 (session, case) 最后一条有效 feedback 事件的 outcome（含 pending，表示已撤销/未回报）。"""
    latest = None
    for t in events:
        if not isinstance(t, dict) or t.get("action") != "feedback":
            continue
        out = t.get("outcome")
        if out not in FEEDBACK_OUTCOMES + (FEEDBACK_PENDING,):
            continue
        ev_case = str(t.get("case") or "").strip()
        if case_id and ev_case and ev_case != case_id:
            continue
        latest = out
    return latest


def _days_since_date(value) -> Optional[int]:
    d = parse_iso_date(value)
    if d is None:
        return None
    return max(0, (datetime.now().date() - d).days)



def compute_metrics(states: list, by_case: dict):
    """算侧：trace 状态 → (指标 mapping, 渲染明细)。

    纯计算，不打印、不读盘。`by_case` 只用于命中 case 的归属与置信度分布。
    明细里的每个值都是 `m` 之外的原始计数（违规列表、各切片的分母等），渲染侧只读它。
    """
    # 事后整理 trace（origin: retrospective）不计入诊断过程统计；被排除的条数单独报出，
    # 避免总数变少却说不出原因（条目侧的反馈结算不走这里，照常计入）。
    kept = []
    for st in states:
        if isinstance(st, dict) and normalize_origin(st.get("origin")) == ORIGIN_RETROSPECTIVE:
            continue
        kept.append(st)
    retrospective_excluded = len(states) - len(kept)
    states = kept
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
    reported_hit_sessions = 0
    unreported_hits = 0
    sessions_in_progress = 0
    sessions_duplicate = 0
    eligible_sessions = 0
    pending_hit_sessions = 0
    oldest_pending_days = 0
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
        status = str(st.get("status") or "")
        is_concluded = status in TERMINAL_STATUSES
        is_duplicate = _is_duplicate_session(st)
        if not is_concluded:
            sessions_in_progress += 1
        if is_duplicate:
            sessions_duplicate += 1
        if is_concluded and not is_duplicate:
            eligible_sessions += 1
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
        if cat and is_concluded and not is_duplicate:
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
        if (is_concluded and not is_duplicate and "triage" in actions and (
                "quickly_check" in actions or "load_full" in actions or "hit" in actions
        )):
            complete += 1

        hit_case = None
        routed = []
        for t in trace:
            a = t.get("action")
            if a == "triage":
                routed += [str(r).rstrip("/") for r in (t.get("routed") or [])]
            elif a == "triage_semantic":
                ns = t.get("namespace")
                if ns:
                    routed.append(str(ns).rstrip("/"))
            elif a == "hit" and t.get("case"):
                hit_case = t.get("case")
        # 只认真实 knowledge case id；族名等非 case id 不计入命中
        declared_hit_case = hit_case
        if declared_hit_case and declared_hit_case not in by_case:
            record_bad.append(f"{sid}: hit.case 不是知识库 case id（{declared_hit_case!r}）")
            hit_case = None
        # 同一 (session, case) 以最后一条有效 feedback 事件为准
        fb_outcome = _latest_feedback_outcome(trace, hit_case)
        if declared_hit_case and is_concluded and not is_duplicate:
            # 反馈债只看 feedback 事件流（读端只读事件）：顶层 `feedback.outcome` 是给人与
            # 面板的汇总快照，不参与统计——手改顶层与事件流不一致时，事件流是唯一事实源。
            top_fb = st.get("feedback") if isinstance(st.get("feedback"), dict) else {}
            if hit_case and fb_outcome == FEEDBACK_PENDING:
                pending_hit_sessions += 1
                # 起算日仍读 `feedback_pending_since`（诊断给 fix 时写的时间戳，不是结论状态），
                # 缺了退 updated_at / created_at。
                since = (str(top_fb.get("feedback_pending_since") or "").strip()
                         or str(st.get("updated_at") or st.get("created_at") or ""))
                days = _days_since_date(since)
                if days is not None:
                    oldest_pending_days = max(oldest_pending_days, days)
        if hit_case:
            # 比率只统计已结单且非重复会话；in_progress 只计入 sessions_total / sessions_in_progress
            if is_concluded and not is_duplicate:
                tier2_hit += 1
                if cat:
                    cat_hit[cat] = cat_hit.get(cat, 0) + 1
                # 反馈捕获与命中率同一口径：只统计已结单、非重复的命中会话
                if fb_outcome in fb:
                    fb[fb_outcome] += 1
                if fb_outcome in FEEDBACK_OUTCOMES:
                    reported_hit_sessions += 1
                    if fb_outcome in ("not_resolved", "partial"):
                        misdiagnosed += 1
                else:
                    unreported_hits += 1
            info = by_case.get(hit_case)
            ns = info[0] if isinstance(info, tuple) else info
            if is_concluded and not is_duplicate and routed and ns:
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
        "retrospective_excluded": retrospective_excluded,
        "sessions_in_progress": sessions_in_progress,
        "sessions_duplicate": sessions_duplicate,
        "tier2_hit": tier2_hit,
        "unreported_hits": unreported_hits,
        "pending_hit_sessions": pending_hit_sessions,
        "oldest_pending_days": oldest_pending_days,
        "routed_accuracy": {"ok": routed_ok, "total": routed_total} if routed_total else None,
        "misdiagnosis_rate": ({"ok": misdiagnosed, "total": reported_hit_sessions}
                              if reported_hit_sessions else None),
        "hit_rate": ({"ok": tier2_hit, "total": eligible_sessions}
                     if eligible_sessions else None),
        "resolution_rate": ({"ok": fb["resolved"], "total": reported_hit_sessions}
                            if reported_hit_sessions else None),
        "by_category_hit": {c: {"hit": cat_hit.get(c, 0), "total": cat_total[c]}
                            for c in sorted(cat_total)} or None,
        "attribution_ratio": {"case_error": attr["case_error"],
                              "execution_error": attr["execution_error"]},
        "confidence_distribution": {"low": n_low, "total": len(scores)} if scores else None,
        "feedback_capture": {"resolved": fb["resolved"], "not_resolved": fb["not_resolved"],
                             "partial": fb["partial"]},
        "trace_completeness": {"ok": complete, "total": eligible_sessions},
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
        "retrospective_excluded": retrospective_excluded,
        "tier2_hit": tier2_hit,
        "routed_ok": routed_ok,
        "routed_total": routed_total,
        "misdiagnosed": misdiagnosed,
        "reported_hit_sessions": reported_hit_sessions,
        "unreported_hits": unreported_hits,
        "sessions_in_progress": sessions_in_progress,
        "sessions_duplicate": sessions_duplicate,
        "eligible_sessions": eligible_sessions,
        "pending_hit_sessions": pending_hit_sessions,
        "oldest_pending_days": oldest_pending_days,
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
        st, _err = read_trace_file(f)
        if st is None:
            continue
        # 归因对象是**实际误诊的那个 case**：从 `feedback` 的 outcome 取，不是从 hit 取。
        # hit 只说明这一单命中了哪个 case；同一个 session 里可能有多次 hit，而误诊的对象
        # 以 feedback 事件为准。没有 not_resolved / partial 的 session 不产生归因。
        latest_outcomes = {}
        order = []
        for ev in (st.get("trace") or []):
            if not isinstance(ev, dict) or ev.get("action") != "feedback":
                continue
            cid = str(ev.get("case") or "").strip()
            ev_out = ev.get("outcome")
            if not cid or ev_out not in ("resolved", "not_resolved", "partial", "pending"):
                continue
            if cid not in latest_outcomes:
                order.append(cid)
            latest_outcomes[cid] = ev_out
        misdiag_cases = [c for c in order if latest_outcomes.get(c) in ("not_resolved", "partial")]
        if not misdiag_cases:
            continue
        case_id = misdiag_cases[-1]
        verdicts = []
        fix_refs = set()
        for ev in (st.get("trace") or []):
            if not isinstance(ev, dict) or ev.get("action") != "attribution":
                continue
            ev_case = str(ev.get("case") or "").strip()
            if ev_case and ev_case != case_id:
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
    """逐 session 算指标（现场读数用）：复用 `compute_metrics`，不另立一套口径。

    为什么必须逐 session：现场读数要把每台部署的计数记在本地状态里——晚到的回报只改一个
    session 的结论，删掉的 trace 不能把历史一起抹掉。跨 session 求和与状态管理由调用方
    （`metrics_field.py`）负责，本函数只保证"每个 session 的指标与现场读数算出来的同一套"。

    事后整理会话（`origin: retrospective`）不进诊断统计，但**要显式计数**：它们只产出一行
    `retrospective_sessions: 1`，其余诊断指标都是 0。少了这一行，标记 `retrospective` 就等于
    悄悄退出统计——总数看不出少了什么，事后整理的会话也就不再有人知道存在。

    返回 `(rows, errors)`：`rows` 是 `[(session_file_stem, metrics)]`，`errors` 是解析失败的
    如实记录（不静默丢单）。
    """
    base = Path(traces_dir) if traces_dir else resolve_traces(root)
    by_case = ns_map_from_index(root)
    rows, errors = [], []
    for f in sorted(base.glob("*.yaml")):
        st, err = read_trace_file(f)
        if st is None:
            errors.append(f"{f.name}: {err}")
            continue
        # 事后整理 trace 不进诊断统计，只留一个计数。
        if isinstance(st, dict) and normalize_origin(st.get("origin")) == ORIGIN_RETROSPECTIVE:
            rows.append((f.stem, {"retrospective_sessions": 1}))
            continue
        m, _detail = compute_metrics([st], by_case)
        rows.append((f.stem, m))
    return rows, errors

