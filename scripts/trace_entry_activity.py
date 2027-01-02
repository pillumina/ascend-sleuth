#!/usr/bin/env python3
"""trace_entry_activity.py —— 把本机诊断记录整体重算成**条目使用快照**（一次知识整理的第 3 步）。

它回答的问题是「本地全部 trace 里，哪些条目被选中/被加载/被排除，哪些先验被查了、查的结果是
什么，哪几个工具花了多少时间，现场回报的最终结论是什么」。这些量在轨迹与会话日志里都有，
由 `scripts/metrics/activity.py` 的 `compute_snapshot` 一次算齐，本文件只是 CLI 壳。

**无游标、全量覆盖**：每次 `--apply` 从本地全部 trace 重算，整体覆盖
`metrics/entry-activity.d/deploy-<部署>.yaml`。同一份 trace 跑两次逐字节一致；删掉任何本地临时
状态再跑，计数零翻倍；结论跨周改判或撤销时旧周归零、新周生效，不写 `-1` 冲销行。口径与取舍见
`docs/adr/0013` 的 2027-01 修订。

产出两样：

  ① 本机明细 `metrics/entry-activity.local/<session_id>.yaml`（gitignored、锚主检出）——
     一次诊断一份，含逐次工具调用明细（命令摘要与文件路径含现场信息，不上仓）。面板读它。
  ② 快照 `metrics/entry-activity.d/deploy-<部署>.yaml`：`kind: case` / `ref` / `tool` 行，
     同一个 case 在同一周只有一行、六个计数写全（触达 + 现场回报）。随知识整理 PR 提交。

用法（知识整理例行维护，串行）：

  python3 scripts/trace_entry_activity.py                 # dry-run：只打印快照有多少行、落在哪几周
  python3 scripts/trace_entry_activity.py --apply         # 写本机明细 + 整体覆盖快照
  python3 scripts/trace_entry_activity.py --session <id>  # 只看某个会话（dry-run / --local-only 调试用）
  python3 scripts/trace_entry_activity.py --local-only     # 只重建本机明细（面板可自动调用）

退出码：0 = 成功（含 dry-run）；2 = 参数或环境不可用（快照为空、有会话日志降级、--session 配 --apply）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from metrics import entries as ea  # noqa: E402
from metrics.activity import build_snapshot  # noqa: E402
from _cli import main_entry  # noqa: E402
from exec_log_path import resolve_traces  # noqa: E402
# 旧调用方（link_harness_sessions.py、evolve/knowledge_usage.py）与测试仍按本模块名访问这些函数：
# 实现已搬到 metrics/activity.py 与 _dsh_paths.py，这里 re-export 原名字，不改它们的 import。
from _dsh_paths import HARNESS_LOG_PATTERNS, app_harness_roots, find_session_log, harness_homes  # noqa: E402,F401
from metrics.activity import (  # noqa: E402,F401
    LONG_CALL_MS, STRENGTHS, compute_snapshot, index_read_account, is_self_resolve, percentile,
    read_log_text, read_session_log, session_doc, step_cost, strength_of, trace_facts, window_cost,
    _epoch_ms,
)
from metrics.trace import case_index, ref_index  # noqa: E402,F401


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="写本机明细与快照（默认 dry-run）")
    mode.add_argument("--local-only", action="store_true",
                       help="只重建本机明细（gitignored），不写快照——面板可安全自动调用")
    ap.add_argument("--root", default=None, help="检出根（默认：脚本上两级）")
    ap.add_argument("--traces-dir", default=None,
                    help="显式指定 traces/（默认解析到主检出共享侧）")
    ap.add_argument("--sessions-root", default=None,
                    help="harness 会话日志根（默认按 DSH_HOME / ~/.dsh / 桌面版数据目录逐个找；测试用）")
    ap.add_argument("--session", action="append", default=None,
                    help="只看指定会话（可多次；只能配合 dry-run 或 --local-only，快照必须覆盖全部 trace）")
    ap.add_argument("--local-dir", default=None,
                    help="本机明细目录（默认解析到主检出共享侧；测试用）")
    ap.add_argument("--no-session-log", action="store_true",
                    help="不读 harness 会话日志（工具分布与成本缺席；离线/无 node 时用）")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    traces = Path(args.traces_dir).resolve() if args.traces_dir else resolve_traces(root)
    if args.local_only and not args.apply:
        # `--local-only` 本身就是"要写"的声明；不必再加 --apply，少记一个组合
        args.apply = True
    return build_snapshot(root, traces, Path(args.sessions_root) if args.sessions_root else None,
                          session_ids=args.session, apply=args.apply,
                          use_log=not args.no_session_log,
                          local_dir=Path(args.local_dir).resolve() if args.local_dir else None,
                          local_only=args.local_only, view="activity")


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
