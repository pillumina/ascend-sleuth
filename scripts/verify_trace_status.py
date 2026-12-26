#!/usr/bin/env python3
"""verify_trace_status.py —— 诊断状态的一致性检查

分三档，跑在不同的地方：

  --check   只查词表自洽 + 面板源码里不许再有状态字面量表。**不需要 traces**，因此能进 CI
            （`traces/` 是 gitignored 的运行时件，CI 里没有它）。
  --all     本机现状：字段一致性与转移事件校验。老数据按 grandfather 规则不判违规
            （只有带 `transitions` 的单才要求「终态必有收尾方式」），导入单（交接包落位）
            不计入。
  --strict  本机：要求所有非导入终态单都有 `transitions` 与 `ending`。给人看，不进 CI。

口径：终态必有 `ending`；`handed_off` 有 `handed_to`；`duplicate` 有 `duplicate_of`；
`in_progress` 无 `ending`；每条事件 `from`/`to` 合法、与上一条接得上、`at` 是 ISO 8601、
`ending`/`prev_ending` 形状正确。顶层字段按 `diagnosis_state.yaml.example` 判未登记（只查
走过收尾写入口的单）；`external_lookup` 的 `hit` 要有 `output`、`miss`/`skipped` 要有 `reason`；
agent 事件缺 `output` 在走过收尾写入口的单上计违规；更早的单只在 `--strict` 下计，`--all` 报处数。

退出码：0 通过；1 有违规；2 词表自洽失败或环境不可用。
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _trace_content import validate_content  # noqa: E402
from _cli import main_entry
from _trace_state import check_vocab, is_terminal, load_vocab, load_traces  # noqa: E402
import _domains  # noqa: E402
from exec_log_path import resolve_traces  # noqa: E402
from trace_metrics import KNOWN_OUTCOMES, KNOWN_VERIFY  # noqa: E402
from metrics.schema import KNOWN_ORIGINS  # noqa: E402

ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2}|Z)$")
# 面板源码里不许再出现的旧常量与旧文案：这些是「面板自己实现判据」的痕迹。
PANEL_FILES = ["dsh-plugins/ascend-panel/panel-client.js", "dsh-plugins/ascend-panel/panel-host.js"]
FORBIDDEN_PANEL = ["RESUMEABLE", "const STATUS_LABEL", "const statusAccent",
                   "'close-fix'", "'close-nofix'", "'close-archive'", "'close-escalate'"]

# 顶层字段清单以 `diagnosis_state.yaml.example` 为准：新增字段先写那里，这里不维护第二份。
# 旧名字（workload_type 的前身）历史 trace 不回填，读侧两种都认，所以列入白名单。
LEGACY_TOP_LEVEL = {"side", "side_source"}


def known_top_level(root: Path) -> set[str]:
    """读 example 的顶层字段名。

    文件不存在时返回空集（只装 skill 的部署会缺它，跳过这项检查）；文件在但读不出或
    顶层不是映射时抛 ValueError——坏掉的字段清单不能静默放行。
    """
    path = root / "diagnosis_state.yaml.example"
    if not path.is_file():
        return set()
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(str(exc)) from exc
    if not isinstance(doc, dict):
        raise ValueError("顶层不是映射")
    return set(doc)


def missing_output_events(doc: dict) -> list[int]:
    """agent 事件里没有 output 的下标。老单不回填，只在 --strict 下计违规。"""
    trace = doc.get("trace")
    if not isinstance(trace, list):
        return []
    return [i for i, ev in enumerate(trace)
            if isinstance(ev, dict) and ev.get("role") == "agent"
            and not str(ev.get("output") or "").strip()]


def origin_warnings(doc: dict, sid: str) -> list[str]:
    """顶层 origin 写了词表外的值：收尾门禁按 diagnose 处理（不放宽），这里报出来由人改正。"""
    if "origin" not in doc:
        return []
    value = str(doc.get("origin") or "").strip()
    if value in KNOWN_ORIGINS:
        return []
    return [f"{sid}: origin={doc.get('origin')!r} 不在词表（{' / '.join(KNOWN_ORIGINS)}）；"
            "收尾门禁按 diagnose 处理"]


def trace_field_warnings(root: Path, doc: dict, sid: str) -> list[str]:
    """收尾后对当前这一单跑一遍字段检查，返回人读警告（不判状态、不写盘）。

    与 `--all` 用同一组检查，区别是只针对这一单；清单缺失或损坏也降级为警告，
    因为此时状态已经写盘，自检不能把一次成功的收尾变成失败。
    """
    warnings: list[str] = []
    try:
        known = known_top_level(root)
    except ValueError as exc:
        return [f"顶层字段清单解析失败（diagnosis_state.yaml.example）：{exc}"] + \
            check_events(doc, sid, True)
    if not known:
        warnings.append("顶层字段清单缺失（diagnosis_state.yaml.example）：未跑未登记字段检查")
    else:
        for key in sorted(set(doc) - known - LEGACY_TOP_LEVEL):
            warnings.append(f"顶层字段 {key!r} 未登记（清单在 diagnosis_state.yaml.example；"
                            "删掉它，或另开 PR 登记后再用）")
    warnings.extend(origin_warnings(doc, sid))
    warnings.extend(check_events(doc, sid, True))
    return warnings


def check_events(doc: dict, sid: str, output_is_violation: bool) -> list[str]:
    """事件字段校验：external_lookup 的 outcome 与 output/reason；source_analysis 的取码字段；
    agent 事件的 output 按调用方给的强度判。"""
    errs: list[str] = []
    trace = doc.get("trace")
    if not isinstance(trace, list):
        return errs
    if output_is_violation:
        for i in missing_output_events(doc):
            # external_lookup 由下面按三态给更具体的原因，不在这里重复报同一处。
            if str(trace[i].get("action") or "") == "external_lookup":
                continue
            errs.append(f"{sid}: trace[{i}] 是 agent 事件但没有 output")
    for i, ev in enumerate(trace):
        if not isinstance(ev, dict) or ev.get("role") != "agent":
            continue
        action = str(ev.get("action") or "")
        if action == "source_analysis" and output_is_violation:
            verify = str(ev.get("verify") or "").strip()
            if not verify:
                errs.append(f"{sid}: trace[{i}] source_analysis 缺 verify（hit / miss / skipped）")
                continue
            if verify not in KNOWN_VERIFY:
                errs.append(f"{sid}: trace[{i}] source_analysis 的 verify={verify!r} "
                            "不在 hit / miss / skipped 词表")
                continue
            if verify == "skipped":
                if not str(ev.get("reason") or "").strip():
                    errs.append(f"{sid}: trace[{i}] source_analysis 的 verify=skipped 但 reason 为空")
                continue
            missing = [k for k in ("repo", "ref", "fetch_exit")
                       if ev.get(k) is None or str(ev.get(k)).strip() == ""]
            if missing:
                errs.append(f"{sid}: trace[{i}] source_analysis 取过码（verify={verify}）"
                            f"但缺 {'、'.join(missing)}")
            continue
        if action != "external_lookup":
            continue
        outcome = str(ev.get("outcome") or "")
        if outcome not in KNOWN_OUTCOMES:
            errs.append(f"{sid}: trace[{i}] external_lookup 的 outcome={outcome!r} 不在三态词表")
            continue
        if outcome == "hit" and not str(ev.get("output") or "").strip():
            errs.append(f"{sid}: trace[{i}] external_lookup 的 outcome=hit 但 output 为空")
        if outcome in ("miss", "skipped") and not str(ev.get("reason") or "").strip():
            errs.append(f"{sid}: trace[{i}] external_lookup 的 outcome={outcome} 但 reason 为空")
    return errs


def check_panel_vocab(root: Path) -> list[str]:
    errs = []
    for rel in PANEL_FILES:
        path = root / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for token in FORBIDDEN_PANEL:
            if token in text:
                errs.append(f"{rel}: 仍有旧的状态常量/动作 id `{token}`（面板应只渲染投影给的 actions）")
    return errs


def check_vocab_file(root: Path, panel_gate: bool = False) -> int:
    vocab = load_vocab(root)
    errs = check_vocab(vocab) + (check_panel_vocab(root) if panel_gate else [])
    if errs:
        print("词表自洽检查失败：")
        for e in errs:
            print("  - " + e)
        return 1
    tail = "；面板源码无旧状态常量" if panel_gate else ""
    print(f"词表自洽：{len(vocab['statuses'])} 个状态、{len(vocab['endings'])} 种收尾方式、"
          f"{len(vocab['transitions'])} 个动作{tail}")
    return 0


def domain_entry_ids(root: Path) -> set[str]:
    """非默认域的条目 id：`feedback.entries` 的校验分母（ADR 0015 决定九）。

    复用 `verify_case_draft.entry_ids`（它按注册表与 `_entry.iter_case_files` 枚举，
    不在这里再写一份）。注册表缺失时返回空集，调用方按「不校验 id」处理。
    """
    from verify_case_draft import entry_ids  # 延迟导入：本脚本 --check 模式不读 knowledge/
    return entry_ids(Path(root))


def check_feedback_entries(raw, sid: str, where: str, hw_ids: set[str] | None,
                           outcomes: set[str]) -> list[str]:
    """`feedback.entries` 的形状、outcome 词表与 id 存在性；hw_ids 为空集时只查形状。"""
    errs: list[str] = []
    if not isinstance(raw, list):
        return [f"{sid}: {where} 应为列表（[{{id, outcome}}]）"]
    for j, item in enumerate(raw):
        if not isinstance(item, dict):
            errs.append(f"{sid}: {where}[{j}] 应为 {{id, outcome}} 的映射")
            continue
        cid = item.get("id")
        outcome = item.get("outcome")
        if not (isinstance(cid, str) and cid.strip()):
            errs.append(f"{sid}: {where}[{j}] 缺 id")
        elif hw_ids and cid not in hw_ids:
            errs.append(f"{sid}: {where}[{j}] 的 id {cid!r} 不在非默认域的条目里")
        if outcome not in outcomes:
            errs.append(f"{sid}: {where}[{j}] 的 outcome={outcome!r} 不在条目 outcome 词表")
    return errs


def check_trace(entry: dict, vocab: dict, strict: bool, imported: bool,
                known: set[str] | None = None, hw_ids: set[str] | None = None) -> list[str]:
    errs = []
    doc = entry["doc"]
    sid = entry["sessionId"]
    if doc is None:
        return [f"{sid}: YAML 解析失败（{entry['error']}）"]
    status = str(doc.get("status") or "unknown")
    if status not in {s["value"] for s in vocab["statuses"]}:
        errs.append(f"{sid}: status={status!r} 不在词表里")
    ending = doc.get("ending")
    events = [e for e in (doc.get("transitions") or []) if isinstance(e, dict)]
    terminal = is_terminal(vocab, status)

    if terminal and not ending:
        if strict and not imported:
            errs.append(f"{sid}: 终态 {status} 缺 ending（{len(events)} 条转移事件）")
        elif events:
            # 有事件说明是写入口写过的单：终态却不带收尾方式，一定是写坏或手改过。
            errs.append(f"{sid}: 终态 {status} 缺 ending，但有转移事件")
    if not terminal and ending:
        errs.append(f"{sid}: 非终态 {status} 却带 ending")
    if isinstance(ending, dict):
        kind = str(ending.get("kind") or "")
        kinds = {e["value"]: e for e in vocab["endings"]}
        if kind not in kinds:
            errs.append(f"{sid}: ending.kind={kind!r} 不在 ending_kinds 里")
        else:
            for req in kinds[kind]["requires"]:
                value = ending.get(req.split(".")[-1])
                if not str(value or "").strip():
                    errs.append(f"{sid}: ending.kind={kind} 缺 {req}")
            if status not in kinds[kind]["statuses"]:
                errs.append(f"{sid}: ending.kind={kind} 不能用于状态 {status}")
            if kind == "duplicate":
                dup = str(ending.get("duplicate_of") or "")
                if not (dup.startswith("case:") or dup.startswith("session:")):
                    errs.append(f"{sid}: duplicate_of 要写成 case:<id> 或 session:<id>（当前 {dup!r}）")
    if status == "resolved" and events and not str(doc.get("resolved_at") or "").strip():
        errs.append(f"{sid}: resolved 且有转移事件，但 resolved_at 为空")

    # 顶层字段封闭：只查走过状态写入口的单（有 transitions）。更早的单不回溯，避免把
    # 当时合法的旧字段判成违规。
    if events and known:
        for key in sorted(set(doc) - known - LEGACY_TOP_LEVEL):
            errs.append(f"{sid}: 顶层字段 {key!r} 未登记（清单在 diagnosis_state.yaml.example；"
                        "删掉它，或另开 PR 登记后再用）")
    errs.extend(origin_warnings(doc, sid))

    # 四层时间线 + 修订记录（contract 第 1、2 节）。旧 trace 没有这些字段时这里返回空，
    # 不报错也不要求回填；字段内口径统一由 `_trace_content` 提供，和写入口共用一份。
    for msg in validate_content(doc):
        errs.append(f"{sid}: {msg}")

    # 走过状态写入口的单（有 transitions）按新单判：缺 output 计违规；更早的单只在 --strict
    # 下判，避免把当时还没这条要求的记录判成违规。
    errs.extend(check_events(doc, sid, strict or bool(events)))

    # 现场回报：只查机械可判项（来源/结果在词表、时间是 ISO）。是否要改报告由人/agent 判断。
    sources = {x["value"] for x in vocab.get("reportSources") or []}
    results = {x["value"] for x in vocab.get("reportResults") or []}
    for i, rep2 in enumerate([r for r in (doc.get("reports") or []) if isinstance(r, dict)]):
        where = f"{sid}: reports[{i}]"
        if str(rep2.get("source") or "") not in sources:
            errs.append(f"{where}: source={rep2.get('source')!r} 不在词表里")
        if str(rep2.get("result") or "") not in results:
            errs.append(f"{where}: result={rep2.get('result')!r} 不在词表里")
        if not ISO.match(str(rep2.get("at") or "")):
            errs.append(f"{where}: at 不是 ISO 8601")

    verdicts = {x["value"] for x in vocab.get("reviewVerdicts") or []}
    for i, rev in enumerate([r for r in (doc.get("reviews") or []) if isinstance(r, dict)]):
        where = f"{sid}: reviews[{i}]"
        if str(rev.get("verdict") or "") not in verdicts:
            errs.append(f"{where}: verdict={rev.get('verdict')!r} 不在词表里")
        if not ISO.match(str(rev.get("at") or "")):
            errs.append(f"{where}: at 不是 ISO 8601")

    # 跨面条目回报（ADR 0015 决定三）：形状、词表与 id 存在性。只对写了这个字段的单判。
    # outcome 取值从 trace-status.yaml 派生（去掉 pending），不在这里再抄一份枚举。
    entry_outcomes = {o["value"] for o in vocab.get("outcomes") or []} - {"pending"}
    fb = doc.get("feedback")
    if isinstance(fb, dict) and fb.get("entries") is not None:
        errs.extend(check_feedback_entries(fb.get("entries"), sid, "feedback.entries",
                                           hw_ids, entry_outcomes))
    trace_events = doc.get("trace")
    if isinstance(trace_events, list):
        for i, ev in enumerate(trace_events):
            if isinstance(ev, dict) and ev.get("action") == "feedback" and ev.get("entries") is not None:
                errs.extend(check_feedback_entries(ev.get("entries"), sid, f"trace[{i}].entries",
                                                   hw_ids, entry_outcomes))

    prev_to = None
    for i, ev in enumerate(events):
        where = f"{sid}: transitions[{i}]"
        frm, to = str(ev.get("from") or ""), str(ev.get("to") or "")
        if frm not in {s["value"] for s in vocab["statuses"]}:
            errs.append(f"{where}: from={frm!r} 不是合法状态")
        if to not in {s["value"] for s in vocab["statuses"]}:
            errs.append(f"{where}: to={to!r} 不是合法状态")
        if prev_to is not None and frm != prev_to:
            errs.append(f"{where}: from={frm!r} 与上一条的 to={prev_to!r} 接不上")
        prev_to = to
        at = str(ev.get("at") or "")
        if not ISO.match(at):
            errs.append(f"{where}: at 不是 ISO 8601（{at!r}）")
        if ev.get("ending") is not None and not isinstance(ev.get("ending"), dict):
            errs.append(f"{where}: ending 应是映射或 null")
        if ev.get("prev_ending") is not None and not isinstance(ev.get("prev_ending"), dict):
            errs.append(f"{where}: prev_ending 应是映射或 null")
    allowed_same_status = {"correct-ending", "backfill-ending"}
    for i, ev in enumerate(events):
        if ev.get("folded"):
            continue
        if str(ev.get("from") or "") == str(ev.get("to") or ""):
            act = str(ev.get("action") or "")
            if act not in allowed_same_status:
                errs.append(f"{sid}: transitions[{i}] 状态没变但动作是 {act or '未记录'}（只允许改收尾/补记）")
    if events:
        last = events[-1]
        if str(last.get("to") or "") != status:
            errs.append(f"{sid}: 最后一条事件的 to={last.get('to')!r} 与顶层 status={status!r} 不一致")
    if strict and not imported and terminal and not events:
        errs.append(f"{sid}: 终态 {status} 没有转移事件（--strict）")
    return errs


def imported_ids(traces: Path) -> set[str]:
    """交接包落位过的单：`traces/handoff/<sid>.yaml` 存在即算。这些单的状态由导入写，
    不是本机转移，`--strict` 不要求它有 `transitions`。"""
    ids = set()
    handoff = traces / "handoff"
    if not handoff.is_dir():
        return ids
    for path in handoff.glob("*.yaml"):
        ids.add(path.stem)
    return ids


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="诊断状态一致性检查")
    ap.add_argument("--root", default=None)
    ap.add_argument("--traces", default=None)
    ap.add_argument("--check", action="store_true", help="只查词表自洽（CI 用，不需要 traces）")
    ap.add_argument("--no-panel-gate", action="store_true",
                    help="跳过面板源码检查（默认开启：面板不许再自己判可续接或生成收尾指令）")
    ap.add_argument("--all", action="store_true", help="查本机全部 trace 的字段与事件")
    ap.add_argument("--strict", action="store_true", help="要求所有非导入终态单都有事件与收尾方式")
    args = ap.parse_args(argv)

    root = Path(args.root) if args.root else Path(__file__).resolve().parents[1]
    if args.check:
        return check_vocab_file(root, panel_gate=not args.no_panel_gate)

    traces = Path(args.traces) if args.traces else resolve_traces(root)
    if not traces.is_dir():
        print(f"traces 目录不存在：{traces}", file=sys.stderr)
        return 2
    vocab = load_vocab(root)
    errs = check_vocab(vocab)
    if errs:
        for e in errs:
            print("  - " + e)
        return 2

    imported = imported_ids(traces)
    entries = load_traces(traces)
    try:
        known = known_top_level(root)
    except ValueError as exc:
        print(f"顶层字段清单解析失败（diagnosis_state.yaml.example）：{exc}", file=sys.stderr)
        return 2
    registry = _domains.load_registry(root)
    hw_ids = domain_entry_ids(root)
    if any(d.get("default") is not True for d in registry) and not hw_ids:
        print("非默认域条目 id 未读到（注册表有声明的域但没扫到条目）：feedback.entries 的 id 校验本轮跳过")
    if not known:
        print("顶层字段清单缺失（diagnosis_state.yaml.example）：跳过未登记字段检查")
    violations = []
    legacy_terminal = 0
    missing_output = 0
    for entry in entries:
        doc = entry["doc"] or {}
        events = [e for e in (doc.get("transitions") or []) if isinstance(e, dict)]
        if not events and is_terminal(vocab, str(doc.get("status") or "")):
            legacy_terminal += 1
        violations.extend(check_trace(entry, vocab, args.strict, entry["sessionId"] in imported,
                                      known, hw_ids))
        if not args.strict and not events:
            missing_output += len(missing_output_events(doc))

    print(f"检查 {len(entries)} 份 trace：{len(violations)} 条违规；"
          f"老终态单缺收尾方式 {legacy_terminal} 份（grandfather，不计违规）")
    if not args.strict:
        print(f"无 transitions 的单缺 output {missing_output} 处（不回填；--strict 下计违规）")
    for v in violations:
        print("  - " + v)
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
