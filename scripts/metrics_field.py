#!/usr/bin/env python3
# metrics_field.py —— 现场读数：把本机 traces/ 折成一份**部署上报**（全量累计快照）
#
# 为什么需要这条通道（2026-12 定位）：诊断只写本机 traces/（gitignored），条目使用记录又说
# "本机运行行不进 PR"。于是中心仓看不到任何现场命中率/误诊率/路由准确率——不是没人诊断，
# 是数据没有一条路能出去。本命令产出**只带比率与分母**的一份报告，随知识整理的 PR 提交；
# 明细（session id、客户原文）仍留本机。
#
# 用法：
#   python3 scripts/metrics_field.py            # dry-run：算一遍，打印将写入什么
#   python3 scripts/metrics_field.py --apply    # 写 metrics/field.d/<部署>-<时间>.yaml，并更新本机状态
#   python3 scripts/metrics_field.py --force    # 没有变化也写一份（默认跳过，避免重复报告）
#   python3 scripts/metrics_field.py --json     # 机器读（测试/体检）
#
# 口径三件事（细节见 field_report.py 头注）：
#   ① 每份报告是**截至此刻的全量累计**，不是增量——晚到的现场回报改同一 session 的结论，
#      下一份报告覆盖它，中心侧只需"每台部署取最新一份"。
#   ② 本机状态 `.local/field-state.json` 按 session 保存指标；trace 被清理不丢历史。
#   ③ 只交白名单字段；带 id 的（reference_detail / triage_miss_sessions）不进报告。

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import entry_activity as ea  # noqa: E402
import field_report as fr  # noqa: E402
import trace_metrics as tm  # noqa: E402
from _cli import main_entry  # noqa: E402
from _fs import atomic_write_text  # noqa: E402
from exec_log_path import main_checkout  # noqa: E402

REPORT_HEADER = (
    "# 现场读数（部署上报）：一台部署一次上报一份**全量累计**快照。\n"
    "#\n"
    "# 谁写：scripts/metrics_field.py --apply（知识整理收尾跑一次；数据源是本机 traces/）。\n"
    "# 谁读：scripts/build_field.py 聚合成 metrics/field.yaml；脚本与面板不读本文件。\n"
    "#\n"
    "# 只带比率与分母，不带 session id、不带客户原文；`entries` / `references` 只收**有坏结局**\n"
    "# 的条目（case misdiagnosed>0 / reference fix_basis>0），带分母与归因拆分；全量条目不进报告。\n"
    "# 每份是截至 generated_at 的全量累计，不是增量——晚到的现场回报会改变同一 session 的结论，\n"
    "# 下一份报告覆盖它。追加是唯一写动作，不要改已写下的文件。\n"
)


def _owner(root: Path) -> str:
    """自动登记用的负责人：环境变量 → git user.name → user.email → unknown。"""
    env = (os.environ.get("ASCEND_SLEUTH_OWNER") or "").strip()
    if env:
        return env
    for key in ("user.name", "user.email"):
        try:
            r = subprocess.run(["git", "-C", str(root), "config", "--get", key],
                               capture_output=True, text=True, encoding="utf-8", timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return "unknown"


def _resolve_now(text):
    if not text:
        return datetime.now().astimezone()
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise SystemExit(f"--now 应为 ISO 8601 时间：{text!r}")


def _where(root: Path) -> str:
    main = main_checkout(Path(root))
    if main and (Path(main) / "traces").is_dir():
        return "主检出（同一克隆共享侧）"
    return "当前检出"


def _latest_report(root: Path, dep: str):
    """本部署最近一份报告：读文件里的 `deployment` 字段比对，不从文件名猜。

    文件名是 `<部署>-<时间>`，而部署 id 是自由文本、可能以 `-YYYYMMDD-HHMM` 结尾；
    从文件名反解会把另一台或同一部署的旧报告认错。直接看内容里的 `deployment` 与
    `generated_at`，与 builder 的口径一致。
    """
    best = None
    for f in fr.source_dir(root).glob("*.yaml"):
        try:
            doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        if str(doc.get("deployment") or "") != dep:
            continue
        stamp = fr.parse_stamp(doc)
        if stamp is not None and (best is None or stamp > best[0]):
            best = (stamp, f)
    return best[1] if best else None


def _entries_changed(root: Path, dep: str, entries: dict, references: dict) -> bool:
    """条目段变了也要写新报告：对话轨迹没变、但归因或条目计数变了时，会话指标检测不到。"""
    path = _latest_report(root, dep)
    if path is None:
        return bool(entries or references)
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return True
    return (doc.get("entries") or {}) != entries or (doc.get("references") or {}) != references


def _next_report_path(root: Path, dep: str, now: datetime) -> Path:
    base = fr.source_dir(root) / f"{dep}-{now.strftime('%Y%m%d-%H%M')}"
    path = base.with_suffix(".yaml")
    n = 2
    while path.exists():
        path = base.with_name(base.name + f"-{n}").with_suffix(".yaml")
        n += 1
    return path


def update_state(state: dict, dep: str, rows, attribution: dict, now: datetime):
    """把当前 session 的指标合并进状态。返回 (state, 新增数, 变化数)。"""
    if state is None:
        state = {"schema": fr.SCHEMA, "deployment": dep, "updated_at": None, "sessions": {}}
    sessions = state.setdefault("sessions", {})
    new = changed = 0
    for stem, metrics in rows:
        normalized = fr.normalize_metrics(metrics)
        attr = attribution.get(stem) or {}
        old = sessions.get(stem)
        same = old is not None and (
            json.dumps(old.get("metrics"), sort_keys=True, ensure_ascii=False)
            == json.dumps(normalized, sort_keys=True, ensure_ascii=False)
            and json.dumps(old.get("attribution") or {}, sort_keys=True, ensure_ascii=False)
            == json.dumps(attr, sort_keys=True, ensure_ascii=False))
        if same:
            continue                     # 没变化的 session 不刷新 seen_at：状态文件保持字节稳定
        if old is None:
            new += 1
        else:
            changed += 1
        sessions[stem] = {"metrics": normalized, "attribution": attr,
                          "seen_at": now.isoformat(timespec="seconds")}
    if dep:
        state["deployment"] = dep
    if new or changed:
        state["updated_at"] = now.isoformat(timespec="seconds")
    return state, new, changed


def cumulative(state: dict) -> dict:
    return fr.sum_metrics((entry.get("metrics") or {}) for entry in state.get("sessions", {}).values())


def cumulative_attribution(state: dict) -> dict:
    """本机状态的逐 session 归因 → 按 case / reference 聚合。

    归因从 trace 现算（`trace_metrics.session_attribution`），不写进条目行：归因可能晚于
    feedback 到达，行是追加式的、无法回写；放进状态后，晚到的结论下一轮覆盖。
    """
    cases, refs = {}, {}
    for entry in (state.get("sessions") or {}).values():
        attr = entry.get("attribution") or {}
        week = str(attr.get("week") or "")
        cid, verdict = attr.get("case"), attr.get("verdict")
        if cid and verdict in ("case_error", "execution_error"):
            slot = cases.setdefault(cid, {"case_error": 0, "execution_error": 0,
                                          "attribution_conflict": 0, "last_week": ""})
            slot[verdict] += 1
            slot["attribution_conflict"] += int(attr.get("conflict") or 0)
            slot["last_week"] = max(slot["last_week"], week)
        for rid in (attr.get("fix_refs") or []):
            slot = refs.setdefault(rid, {"fix_basis": 0, "last_week": ""})
            slot["fix_basis"] += 1
            slot["last_week"] = max(slot["last_week"], week)
    return {"cases": cases, "refs": refs}


def main():
    ap = argparse.ArgumentParser(description="现场读数：把本机诊断折成一份部署上报")
    ap.add_argument("--apply", action="store_true", help="写源文件与本机状态（默认只 dry-run）")
    ap.add_argument("--force", action="store_true", help="没有变化也写一份报告")
    ap.add_argument("--json", action="store_true", help="机器读（不写盘，除非同时给 --apply）")
    ap.add_argument("--now", default=None, help="覆盖当前时间（ISO 8601，测试用）")
    ap.add_argument("--traces", type=Path, default=None, help="显式指定 traces/ 目录")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = ap.parse_args()
    root = args.root.resolve()
    now = _resolve_now(args.now)
    if not args.apply:
        return _run(root, args, now)
    # 本机状态是**同一克隆共享**的运行时件：读-改-写必须持锁，否则两个 worktree 并发上报时
    # 后写覆盖先写（实测同类共享件无锁 16 次并发只剩 3 条）。
    from exec_log_path import log_lock
    with log_lock(fr.state_path(root)):
        return _run(root, args, now)


def _run(root: Path, args, now: datetime):

    if args.apply:
        dep = ea.deployment(root)          # 首次上报时生成 .local/deployment-id
    else:
        dep = ea.deployment(root, create=False)

    state, state_error = fr.load_state(root)
    if state_error:
        print(f"✗ {state_error}", file=sys.stderr)
        print("  → 修好或移走 .local/field-state.json 后重跑；不要用空状态覆盖它（会丢历史）。",
              file=sys.stderr)
        return 1
    if state and state.get("deployment") and dep and state["deployment"] != dep:
        print(f"✗ 本机状态属于部署 {state['deployment']}，当前解析出的部署是 {dep}", file=sys.stderr)
        print("  → 两台的计数不能相加：改回原来的 ASCEND_SLEUTH_DEPLOYMENT / deployment.name，"
              "或把 .local/field-state.json 移走后重跑。", file=sys.stderr)
        return 1
    rows, errors = tm.session_metrics(root, args.traces)
    attribution = tm.session_attribution(root, args.traces)
    for err in errors:
        print(f"  ! 跳过无法解析的 trace：{err}", file=sys.stderr)

    if not dep and args.apply:
        print("✗ 还解析不出部署标识。", file=sys.stderr)
        print("  → 检查 .local/ 是否可写，或显式设 ASCEND_SLEUTH_DEPLOYMENT。", file=sys.stderr)
        return 1
    dep_label = dep or "（未生成）"

    state, new, changed = update_state(state, dep, rows, attribution, now)
    metrics = cumulative(state)
    attr_totals = cumulative_attribution(state)
    total_sessions = len(state.get("sessions") or {})
    entry_dep = dep or (state.get("deployment") if state else "") or ""
    entry_problems = []
    entries, references = (fr.entry_sections(root, entry_dep, attr_totals, entry_problems)
                           if entry_dep else ({}, {}))
    for err in entry_problems:
        print(f"  ! 条目记录有问题：{err}", file=sys.stderr)
    inconsistent = [cid for cid, e in entries.items()
                    if int(e.get("case_error", 0)) + int(e.get("execution_error", 0))
                    > int(e.get("misdiagnosed", 0))]
    if inconsistent:
        print(f"✗ 条目归因数大于误诊数（{', '.join(sorted(inconsistent)[:5])}）——"
              f"源行未结算或落后于 trace。", file=sys.stderr)
        print("  → 先跑 settle_trace_feedback.py --apply 与 trace_entry_activity.py --apply，再重跑本命令。",
              file=sys.stderr)
        return 1
    changed_any = bool(new or changed)
    entries_changed = bool(dep) and _entries_changed(root, dep, entries, references)
    write_report = bool(dep) and (changed_any or args.force or entries_changed)
    report_path = _next_report_path(root, dep, now) if write_report else None

    doc = {
        "deployment": dep_label,
        "generated_at": now.isoformat(timespec="seconds"),
        "metrics": metrics,
        "skipped_traces": len(errors),
        "skipped_entry_rows": len(entry_problems),
        "sources": {
            "traces": f"traces/*.yaml ← {_where(root)}（本机共 {total_sessions} 个 session）",
            "state": f"{fr.STATE_REL.as_posix()}（按 session 累积；updated_at 是最近一次更新）",
            "entries": "metrics/entry-activity.d/（源行；只收有坏结局的条目）",
        },
    }
    if entries:
        doc["entries"] = entries
    if references:
        doc["references"] = references
    registered = False
    payload = {
        "deployment": dep_label,
        "sessions": total_sessions,
        "new_sessions": new,
        "changed_sessions": changed,
        "metrics": metrics,
        "file": report_path.relative_to(root).as_posix() if report_path else None,
        "would_write": bool(report_path),
        "applied": False,
        "skipped_traces": len(errors),
        "skipped_entry_rows": len(entry_problems),
        "entries": len(entries),
        "references": len(references),
        "registered": registered,
        "attribution_cases": len(attr_totals["cases"]),
        "attribution_refs": len(attr_totals["refs"]),
        "warnings": errors + entry_problems,
    }

    if args.apply:
        if report_path is not None:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(report_path, REPORT_HEADER + yaml.safe_dump(
                doc, allow_unicode=True, sort_keys=False, default_flow_style=False))
            payload["applied"] = True
            # 报告落盘之后再登记：反过来会留下「登记了但没报告」的状态。
            owner = _owner(root)
            try:
                registered = fr.register_deployment(root, dep, owner)
            except (OSError, ValueError) as e:
                print(f"  ! 自动登记没有完成：{e}", file=sys.stderr)
                print("  → 手工加一行（id / owner / cadence_days），否则 build_field.py --check 会红",
                      file=sys.stderr)
            if registered:
                print(f"  已自动登记部署 {dep}（owner: {owner}）",
                      file=sys.stderr if args.json else sys.stdout)
        if changed_any or report_path is not None:
            fr.save_state(root, state)
    payload["registered"] = registered

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, default=str))
        return 0

    print(f"现场读数 · 部署 {dep_label}")
    print(f"  本机 traces：{len(rows)} 个 session（{_where(root)}），状态里累计 {total_sessions} 个")
    print(f"  本轮：新增 {new}，结论有更新 {changed}")
    print(f"  累计：sessions_total={metrics['sessions_total']} · tier2_hit={metrics['tier2_hit']}"
          f" · routed_accuracy={_ratio_text(metrics['routed_accuracy'])}"
          f" · misdiagnosis_rate={_ratio_text(metrics['misdiagnosis_rate'])}"
          f" · feedback_capture={_fb_text(metrics['feedback_capture'])}")
    print(f"  条目段：case {len(entries)} 条 / reference {len(references)} 条（只收有坏结局的）")
    if metrics["tier2_hit"] and not entries:
        print("  提示：有命中但没有条目记录。先跑 settle_trace_feedback.py --apply 与 "
              "trace_entry_activity.py --apply，再重跑本命令。")
    if report_path is None:
        print("  没有新诊断或结论变化，不写新报告（--force 强制写一份）")
    elif payload["applied"]:
        print(f"  已写入 {payload['file']}")
    else:
        print(f"  将写入 {payload['file']}（加 --apply 落盘）")
    if not total_sessions:
        print("  提示：还没有任何 session。先跑诊断，再跑这条命令。")
    return 0


def _ratio_text(val) -> str:
    if not val:
        return "无分母"
    return f"{val['ok']}/{val['total']}"


def _fb_text(val) -> str:
    if not val:
        return "无"
    return f"resolved={val.get('resolved', 0)} not_resolved={val.get('not_resolved', 0)}"


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
