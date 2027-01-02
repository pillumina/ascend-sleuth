#!/usr/bin/env python3
# settle_trace_feedback.py —— 现场回报结算的**兼容 CLI 壳**：把 traces 的 feedback 事件折进条目使用快照。
#
# 结算规则（2026-08-31 设计确认——owner 决策，口径不变）：
#   - **只有 feedback.resolved 才 resolved += 1**——命中（hit 事件）是系统检索行为，
#     不代表 case 有效；可信反馈（用户确认「这个诊断解决了我问题」）才是置信度信号。
#   - feedback.not_resolved / partial → misdiagnosed += 1（负信号，计入误诊）
#   - 来源 session 自己的 resolve（自证）→ self_resolved += 1，**不计入 resolved**
#     （自证是「来源会话自己回报的那个判断」，与外部独立确认不是同一种证据）
#   - 每个 `(session, case)` 与 `(session, 条目)` 只看**最后一条有效** feedback 事件；面板撤销
#     （`pending` + `source: panel-retract`）与 `not_applied` 不计数。`last_hit` 不在这里写：
#     它由快照里最近一次 resolved / misdiagnosed 所在的周推出。
#
# 2027-01 起无游标：不再读写 `.settle-state.json`。每次运行从本地全部 trace 重算、整体覆盖
# `metrics/entry-activity.d/deploy-<部署>.yaml`——与 `trace_entry_activity.py --apply` 写的是同一份
# 快照（触达 + 回报一次算齐），所以两条命令按任意顺序跑、跑几次，结果都一样。
# 结算实现与 trace 读取都在 `scripts/metrics/trace.py`；本文件只做参数与人读视图。
#
# 用法（知识整理例行维护，串行）：
#   python3 scripts/settle_trace_feedback.py [--dry-run] [--apply]
#   --dry-run（默认）：逐条打印每个 (session, case) 的最终结论落在哪个周、哪个桶，不写任何文件
#   --apply：写本机明细 + 整体覆盖本部署快照（同 trace_entry_activity.py --apply）
#
# 退出码：0 = 成功；2 = 参数或环境不可用（快照为空、有会话日志降级）。
#
# 下面三个名字（SETTLE_STATE_REL / load_cursors / resolve_default_state）仍被 settle_s2_feedback.py
# （issue 回放的外部验证结算）import：那条通道保留逐次结算的游标，不在本次改动面内。

from __future__ import annotations

import argparse
import json
from pathlib import Path

from _cli import main_entry
from exec_log_path import resolve_rel, resolve_traces
from metrics.activity import build_snapshot

# S2 结算游标：登记的共享运行时件（锚主检出、跨 worktree 共读共写、gitignored）。
# 为什么不写 ingest-state.json：那份是摄取记录（要跨机同步故 tracked、走 PR）；
# 游标只是本地幂等状态，进 git 会让每次结算都变成一次 PR（见 EV-2026-096）。
SETTLE_STATE_REL = Path(".settle-state.json")
LEGACY_CURSOR_KEYS = ("_trace_feedback", "_s2_feedback")


def resolve_default_state(root: Path):
    """S2 默认游标路径 → (path, where)。显式 --state 由调用方覆盖。"""
    return resolve_rel(root, SETTLE_STATE_REL)


def load_cursors(state_path: Path, migrate_from=None):
    """读 S2 游标。新文件不存在时，从 legacy tracked 文件（ingest-state.json）迁移既有游标。"""
    if state_path.exists():
        try:
            return json.loads(state_path.read_text(encoding="utf-8")), None
        except Exception as exc:
            print(f"[warn] 游标文件解析失败（{exc}）——按空游标处理（幂等靠 events hash，不重复计数）")
            return {}, None
    migrated = {}
    if migrate_from and Path(migrate_from).exists():
        try:
            old = json.loads(Path(migrate_from).read_text(encoding="utf-8"))
            for key in LEGACY_CURSOR_KEYS:
                for k, v in (old.get("sources", {}).get(key) or {}).items():
                    migrated.setdefault(key, {})[k] = v
        except Exception:
            pass
    return migrated, (Path(migrate_from) if migrated else None)


def legacy_cursor_hint(root: Path):
    """本地残留的 `.settle-state.json` 里若还有 S1 结算 / 汇总游标，给一行迁移提示；**不删文件**。

    同一份文件还被 settle_s2_feedback.py 与 verify_upstream_outcomes.py 用作各自的游标，
    所以只能提示、不能动。
    """
    path, _where = resolve_default_state(root)
    try:
        doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        return None
    stale = [k for k in ("_trace_feedback", "_entry_activity") if isinstance(doc, dict) and doc.get(k)]
    if not stale:
        return None
    return (f"[migrate] {path.name} 里仍有 {'、'.join(stale)} 段：现场回报结算与汇总已改为无游标全量重算，"
            "这两段不再读写；文件留给其它结算用，未删除。")


def main():
    ap = argparse.ArgumentParser(
        description="把 traces 的 feedback 事件结算进条目使用快照（无游标，整体覆盖）")
    ap.add_argument("--apply", action="store_true", help="写本机明细与快照（默认 dry-run）")
    ap.add_argument("--root", default=None, help="检出根（默认：脚本上两级）")
    ap.add_argument("--traces-dir", default=None, help="显式指定 traces/（默认解析到主检出）")
    ap.add_argument("--sessions-root", default=None,
                    help="harness 会话日志根（默认按 DSH_HOME / ~/.dsh / 桌面版数据目录逐个找；测试用）")
    ap.add_argument("--local-dir", default=None, help="本机明细目录（默认解析到主检出共享侧；测试用）")
    ap.add_argument("--no-session-log", action="store_true",
                    help="不读 harness 会话日志（工具分布与成本缺席；离线/无 node 时用）")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    hint = legacy_cursor_hint(root)
    if hint:
        print(hint)
    traces = Path(args.traces_dir).resolve() if args.traces_dir else resolve_traces(root)
    return build_snapshot(root, traces, Path(args.sessions_root) if args.sessions_root else None,
                          apply=args.apply, use_log=not args.no_session_log,
                          local_dir=Path(args.local_dir).resolve() if args.local_dir else None,
                          view="feedback")


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
