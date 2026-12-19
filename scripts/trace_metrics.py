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
from _lexical import has_lexical_signal  # noqa: E402
from _cli import main_entry
from metrics.schema import (  # noqa: E402
    ATTRIBUTION_KIND_MAP, KNOWN_ACTIONS, KNOWN_PURPOSES, KNOWN_OUTCOMES,
    KNOWN_VERIFY, KNOWN_CAPABILITIES, CAPABILITY_FRAMEWORKS, KNOWN_FRAMEWORKS,
    KNOWN_EXTERNAL, KNOWN_EXTERNAL_REASONS, KNOWN_STOP_REASONS, KNOWN_KB_MERGE,
    normalize_framework, _load_external_capabilities, _load_capability_frameworks,
    _load_known_frameworks,
)
from metrics.trace import load_states, ns_map_from_index  # noqa: E402
from metrics.compute import (  # noqa: E402
    _compute_metrics, _attribution_ref_ids, _iso_week_of,
    session_attribution, session_metrics,
)


def _load_inputs(root: Path, traces_dir: Optional[Path] = None):
    """读侧：case 索引映射 + traces 状态列表。参数显式传入，不读全局。"""
    return ns_map_from_index(root), load_states(root, traces_dir)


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
        print("未找到任何 traces/*.yaml。先跑 /diagnose 产生 trace。")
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
